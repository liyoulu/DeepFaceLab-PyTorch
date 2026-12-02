"""Local, single-instance process launcher. Never starts or kills training."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlsplit

from WebUI.monitor_protocol import VERSION
from WebUI.monitor_server import fetch_json
from WebUI import service_registry as registry

ROOT = Path(__file__).resolve().parents[1]
SERVICES = {
    'monitor': {'name': '训练监控', 'port': 6791, 'path': '/Trainer', 'detail': '独立界面，可连接已有训练；停止界面不会结束训练'},
    'merge': {'name': '换脸', 'port': 8002, 'path': '/', 'detail': '合成与导出；按需载入工作区和模型'},
    'gallery': {'name': '相册', 'port': 8104, 'path': '/', 'detail': '按工作集浏览、筛选和整理人脸'},
    'mask': {'name': '遮罩', 'port': 8000, 'path': '/', 'detail': '遮罩标注；本轮只接启动和打开'},
}

# 控制中心是可选的查看/管理页：日常切换用侧边栏——各页后端会按需把别的界面拉起来。
# 闲置自停也由服务自己数时间（WebUI/service_launcher.idle_reaper），中心不再是前置条件。
# 这里仍保留"启动即登记端口、停止走协议"的行为，方便想集中看一眼的时候用。


def port_open(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=.2):
            return True
    except OSError:
        return False


def known_external(key, base):
    """Recognize old versions by a specific protocol/asset, not an arbitrary 200."""
    try:
        if key == 'merge':
            d = fetch_json(base, '/api/status')
            return 'workspace' in d and 'model' in d
        if key == 'monitor':
            return isinstance(fetch_json(base, '/loss-history'), list)
        if key in ('gallery', 'mask'):
            with urlopen(base + '/', timeout=1) as r:
                page = r.read(65536)
                marker = b'FaceID Group Browser' if key == 'gallery' else b'Mask'
                return 'text/html' in r.headers.get('Content-Type', '') and marker in page
    except (OSError, ValueError):
        pass
    return False


def io_log(logs_dir, key, message):
    """中心自己的动作也写进对应服务的日志，事后能对上时间线。"""
    try:
        path = Path(logs_dir) / f'{key}.log'
        with path.open('a', encoding='utf-8') as stream:
            stream.write(f'[center {time.strftime("%Y-%m-%d %H:%M:%S")}] {message}\n')
    except OSError:
        pass


class Manager:
    def __init__(self, log_dir=None):
        self.lock = threading.RLock()
        self.token = secrets.token_urlsafe(32)
        self.logs = Path(log_dir or ROOT / 'logs' / 'ui-services')
        self.registry_file = self.logs / 'registry.json'
        self.owned = {}

    def port_of(self, key):
        """这个界面当前的实际端口：本次启动的 > 登记表里活着的 > 默认值。"""
        with self.lock:
            owned = self.owned.get(key)
        if owned and owned.get('port'):
            return int(owned['port'])
        entry = registry.read(self.registry_file).get(key)
        if entry:
            return int(entry['port'])
        return int(SERVICES[key]['port'])

    def status(self, key):
        spec = SERVICES[key]
        port = self.port_of(key)
        base = f"http://127.0.0.1:{port}"
        row = dict(id=key, name=spec['name'], detail=spec['detail'], url=base+spec['path'],
                   lifecycle='stopped', activity='unknown', ownership='external', can_stop=False,
                   message='', pid=None)
        with self.lock:
            owned = self.owned.get(key)
        if owned:
            row.update(ownership='managed', pid=owned['process'].pid)
            code = owned['process'].poll()
            if code is not None:
                registry.forget(key, self.registry_file)
                row.update(lifecycle='stopped' if code == 0 else 'failed', message='' if code == 0 else f'进程退出，代码 {code}，可查看日志')
                return row
            row['lifecycle'] = 'stopping' if owned.get('stopping') else 'starting'
        if not port_open(port):
            if owned and not owned.get('stopping') and time.monotonic() - owned.setdefault('started_at', time.monotonic()) > 30:
                row.update(lifecycle='unresponsive', message='界面进程未监听端口，启动超时；请重新启动该界面服务')
            return row
        try:
            data = fetch_json(base, '/api/ui-service', timeout=1)
            expected = 'monitor-ui' if key == 'monitor' else key
            if data.get('service_id') != expected:
                raise ValueError('服务身份不符')
            row.update(lifecycle='ready', activity=data.get('activity', 'unknown'),
                       can_stop=bool(owned and data.get('stop_supported', key == 'monitor')),
                       message=data.get('stop_reason') or data.get('label', ''))
            if owned and owned.get('stopping'):
                row.update(lifecycle='stopping', can_stop=False)
        except (OSError, ValueError):
            if not owned and known_external(key, base):
                row.update(lifecycle='ready', message='外部启动，直接打开；中心不会终止此进程')
            else:
                row.update(lifecycle='unresponsive' if owned else 'conflict', message='端口已占用，未能验证服务身份；不会结束占位进程')
        return row

    def start(self, key, root=''):
        # Serialize check+spawn so double-clicks never create competing instances.
        with self.lock:
            current = self.status(key)
            if current['lifecycle'] in ('ready', 'starting', 'stopping'):
                return current
            # 默认端口空着就沿用（书签/旧命令不用改），被别的程序占着就换一个系统
            # 分配的空闲端口——不抢、也不结束占位进程。
            port = registry.choose_port(key, probe=port_open)
            argv_port = str(port)
            if key == 'monitor':
                argv = ['-m', 'WebUI.monitor_server', '--port', argv_port, '--upstream', 'http://127.0.0.1:6789']
            else:
                argv = ['-m', 'WebUI.service_host', key, '--port', argv_port]
                if key == 'gallery':
                    if not root or not Path(root).is_dir():
                        raise ValueError('请先填写一个存在的相册目录')
                    argv += ['--root', str(Path(root).absolute())]
            self.logs.mkdir(parents=True, exist_ok=True)
            token = secrets.token_urlsafe(32)
            env = dict(os.environ, DFL_UI_CONTROL_TOKEN=token, PYTHONUNBUFFERED='1')
            log = self.logs / f'{key}.log'
            with log.open('ab') as stream:
                process = subprocess.Popen([str(ROOT/'python/python.exe'), *argv], cwd=ROOT,
                    env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.owned[key] = {'process': process, 'token': token, 'log': log, 'port': port,
                               'started_at': time.monotonic()}
            registry.record(key, port, process.pid, source='center', path=self.registry_file)
            if port != SERVICES[key]['port']:
                io_log(self.logs, key, f'默认端口 {SERVICES[key]["port"]} 被占用，改用 {port}')
            return self.status(key)

    def stop(self, key, reason=''):
        with self.lock:
            owned = self.owned.get(key)
            if not owned or owned['process'].poll() is not None:
                raise ValueError('此服务不是本次中心创建的运行进程，不能代为停止')
            if owned.get('stopping'):
                return {'accepted': True}
            state = self.status(key)
            if not state['can_stop']:
                raise ValueError(state['message'] or '服务尚未就绪或不支持安全停止')
            base = f"http://127.0.0.1:{self.port_of(key)}"
            request = Request(base+'/api/ui-shutdown', data=b'{}',
                              headers={'Content-Type': 'application/json', 'X-Control-Token': owned['token']})
            try:
                with urlopen(request, timeout=4) as response:
                    result = json.load(response)
            except HTTPError as e:
                raise ValueError('服务拒绝停止，可能正在处理任务：' + e.read().decode(errors='replace')) from e
            owned['stopping'] = True
            if reason:
                io_log(self.logs, key, reason)
            return result

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, value, kind='application/json', code=200):
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False).encode()
        elif isinstance(value, str):
            value = value.encode()
        self.send_response(code)
        self.send_header('Content-Type', kind+'; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(value)))
        self.end_headers()
        self.wfile.write(value)

    def valid_host(self):
        return self.headers.get('Host') in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')

    def do_GET(self):
        if not self.valid_host():
            return self.send({'error': '非法主机'}, code=403)
        path = urlsplit(self.path).path
        if path == '/':
            page = (ROOT/'WebUI/control_center.html').read_text(encoding='utf-8')
            return self.send(page.replace('__SESSION_TOKEN__', self.server.manager.token), 'text/html')
        if path == '/ui-kit.css':
            return self.send((ROOT/'assets/ui-kit.css').read_bytes(), 'text/css')
        if path == '/api/health':
            return self.send({'service_id':'dfl-control-center', 'version':VERSION})
        if path == '/api/services':
            with ThreadPoolExecutor(max_workers=4) as pool:
                rows = list(pool.map(self.server.manager.status, SERVICES))
            return self.send(rows)
        if path.startswith('/api/log/') and path.rsplit('/', 1)[-1] in SERVICES:
            key = path.rsplit('/', 1)[-1]
            file = self.server.manager.logs / f'{key}.log'
            if file.exists():
                with file.open('rb') as stream:
                    stream.seek(max(0, file.stat().st_size - 12000))
                    return self.send({'text':stream.read().decode('utf-8', errors='replace')})
            return self.send({'text':'暂无本次中心启动的日志'})
        return self.send({'error':'没有此接口'}, code=404)

    def do_POST(self):
        host = self.headers.get('Host', '')
        token = self.headers.get('X-Control-Token', '')
        if (not self.valid_host() or self.headers.get('Sec-Fetch-Site') == 'cross-site'
                or self.headers.get('Origin', 'http://'+host) != 'http://'+host
                or not secrets.compare_digest(token, self.server.manager.token)):
            return self.send({'error':'仅允许本机会话操作'}, code=403)
        parts = urlsplit(self.path).path.strip('/').split('/')
        if len(parts) != 4 or parts[:2] != ['api','service'] or parts[2] not in SERVICES or parts[3] not in ('start','stop'):
            return self.send({'error':'没有此操作'}, code=404)
        try:
            length = int(self.headers.get('Content-Length', 0))
            if not 0 <= length <= 8192:
                raise ValueError('请求过大')
            data = json.loads(self.rfile.read(length) or b'{}')
            key, action = parts[2:]
            value = self.server.manager.start(key, data.get('root','')) if action == 'start' else self.server.manager.stop(key)
            return self.send(value)
        except (ValueError, OSError) as e:
            return self.send({'error':str(e)}, code=409)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=6780)
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    address = f'http://127.0.0.1:{args.port}'
    try:
        server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    except OSError:
        try:
            if fetch_json(address, '/api/health').get('service_id') == 'dfl-control-center':
                if args.open:
                    webbrowser.open(address)
                return
        except (OSError, ValueError):
            pass
        raise SystemExit('控制中心端口被其他程序占用；没有结束占位进程')
    server.daemon_threads = True
    server.manager = Manager()
    # 登记自己：侧边栏只在中心开着时才显示"服务管理"入口
    try:
        registry.record('center', args.port, os.getpid(), source='control_center')
    except Exception:
        pass
    if args.open:
        threading.Timer(.3, lambda: webbrowser.open(address)).start()
    print(address, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        # Intentionally leave business services and training alive.
        server.server_close()
        try:
            registry.forget('center')
        except Exception:
            pass


if __name__ == '__main__':
    main()
