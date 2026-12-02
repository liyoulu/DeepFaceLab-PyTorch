"""侧边栏自己就能把别的界面拉起来——不需要先有控制中心。

每个界面后端都挂两个同源接口：

    GET  /api/ui-status          谁在跑、在哪（registry + 端口探活）
    POST /api/ui-launch/<key>    没在跑就起一个，等到就绪再回 URL

调用的页面只跟**自己的**后端说话，跨端口、跨进程的事都留在 Python 这边，
所以浏览器侧既不用 iframe 桥、也不用先打开 6780。

闲置自停也在这里：谁被拉起来谁自己数时间（`idle_reaper`），
不再依赖某个常驻进程盯着——控制中心是可选的查看/管理页，不是前置条件。
"""
from __future__ import annotations

import contextlib
import json
import os
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from WebUI import service_registry as registry
from WebUI.monitor_protocol import VERSION

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / 'logs' / 'ui-services'

# 每个界面的启动命令（端口由 choose_port 决定；gallery 还要一个根目录）
SPEC = {
    'monitor': {'module': ['-m', 'WebUI.monitor_server'], 'ready': 45},
    'gallery': {'module': ['-m', 'WebUI.service_host', 'gallery'], 'ready': 45},
    'merge': {'module': ['-m', 'WebUI.service_host', 'merge'], 'ready': 120},
    'mask': {'module': ['-m', 'WebUI.service_host', 'mask'], 'ready': 90},
    # 可选页：集中启停/看日志。之前漏在这里，入口页点「服务管理」只会报"启动失败"。
    'center': {'module': ['-m', 'WebUI.control_center'], 'ready': 20},
}

_start_lock = threading.RLock()
_LOCK_TIMEOUT = max(spec['ready'] for spec in SPEC.values()) + 10
_SERVICE_IDS = {'monitor': 'monitor-ui', 'center': 'dfl-control-center'}


@contextlib.contextmanager
def _startup_lock():
    deadline = time.monotonic() + _LOCK_TIMEOUT
    if not _start_lock.acquire(timeout=_LOCK_TIMEOUT):
        raise ValueError('启动器正忙，请稍后重试')
    try:
        with registry.exclusive_file_lock(LOG_DIR / 'launcher.lock', deadline):
            yield
    except TimeoutError as error:
        raise ValueError('启动器正忙，请稍后重试') from error
    finally:
        _start_lock.release()


def _service_ready(key, port):
    from WebUI.monitor_server import fetch_json

    endpoint = '/api/health' if key == 'center' else '/api/ui-service'
    try:
        payload = fetch_json(f'http://127.0.0.1:{port}', endpoint, timeout=0.5)
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and payload.get('service_id') == _SERVICE_IDS.get(key, key)


def idle_seconds() -> int:
    """闲置多久自己退出（秒）。0 = 不自停。"""
    try:
        return int(os.environ.get('DFL_UI_IDLE_SECONDS', '1800') or 0)
    except ValueError:
        return 1800


def gallery_root() -> str:
    """相册没给根目录时的默认值：dst 优先，其次 src。"""
    for side in ('data_dst', 'data_src'):
        path = ROOT / 'workspace' / side / 'aligned'
        if path.is_dir():
            return str(path)
    return ''


def status() -> dict:
    """{key: {running, url}}；只探活，不请求业务接口。
    单端口入口开着时 url 用 <key>.localhost:<网关端口>，页面上的跳转因此不会甩出网关。
    """
    current = registry.read()
    gateway = current.get('gateway')
    out = {}
    for key in registry.DEFAULT_PORTS:
        if key == 'gateway':
            out[key] = {'running': bool(gateway),
                        'url': registry.url_for(key, gateway['port']) if gateway else ''}
            continue
        entry = current.get(key)
        running = bool(entry) or registry.port_open(registry.DEFAULT_PORTS[key])
        if not running:
            out[key] = {'running': False, 'url': ''}
        else:
            out[key] = {'running': True, 'url': registry.public_url(key) or registry.url_for(
                key, entry['port'] if entry else registry.DEFAULT_PORTS[key])}
    return out


def _wait_ready(key, port, timeout, process=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            return False
        if _service_ready(key, port):
            return True
        time.sleep(0.4)
    return False


def _monitor_upstream() -> str:
    """独立看板要的 --upstream：只接受 loopback，且不带路径。

    `registry.lookup('trainer')` 回的是给人看的地址（`http://127.0.0.1:6789/Trainer`），
    直接传进去会被 monitor 的 loopback_url() 拒掉 —— 独立看板就永远起不来，
    看板上删除/撤销预样图也就一直报 503（用户 2026-10-21 撞到的那个）。
    """
    try:
        trainer = registry.lookup('trainer')
    except Exception:
        trainer = ''
    parsed = urlsplit(trainer or '')
    if parsed.port:
        return 'http://127.0.0.1:%d' % parsed.port
    # 训练还没起也别把上游留空：留空的话 6791 永远 archive，
    # 「看板」卡片在训练起来之后也连不上（要等看板重启）。
    default = int((registry.DEFAULT_PORTS or {}).get('trainer') or 0)
    return 'http://127.0.0.1:%d' % default if default else ''


def ensure(key: str, root: str = '') -> dict:
    """确保某个界面在跑，返回它的地址。已经在跑就直接给（不重启）。"""
    if key not in SPEC:
        raise ValueError(f'不认识这个界面：{key}')
    with _startup_lock():
        current = status()[key]
        if current['running']:
            entry = registry.read().get(key) or {}
            port = entry.get('port') or registry.DEFAULT_PORTS.get(key)
            if _service_ready(key, port):
                return {'url': current['url'], 'started': False, 'port': port}

        pending = registry.read(require_port=False).get(key)
        if pending and pending.get('pid') and not pending.get('port_ok'):
            port = pending['port']
            timeout = SPEC[key]['ready']
            if key == 'merge':
                # A draining process can keep its PID after closing the listener.
                # Only a recent registration has any startup time left.
                try:
                    age = max(0, time.time() - float(pending.get('started_at') or 0))
                except (TypeError, ValueError):
                    age = timeout
                timeout = max(0, timeout - age)
            ready = _wait_ready(key, port, timeout) if timeout else _service_ready(key, port)
            if ready:
                return {'url': registry.public_url(key) or registry.url_for(key, port),
                        'started': False, 'pid': pending['pid'], 'port': port}
            if key == 'merge':
                registry.forget(key, owner_pid=pending['pid'])
            elif registry._pid_alive(pending['pid']):
                raise ValueError(f'{key} 仍在启动，请稍后重试；详情看 {LOG_DIR / (key + ".log")}')

        port = registry.choose_port(key)
        argv = [str(ROOT / 'python' / 'python.exe'), *SPEC[key]['module'], '--port', str(port)]
        if key == 'gallery':
            target = root or gallery_root()
            if not target or not Path(target).is_dir():
                raise ValueError('相册需要一个存在的目录')
            argv += ['--root', str(Path(target).absolute())]
        if key == 'monitor':
            upstream = _monitor_upstream()
            if upstream:
                argv += ['--upstream', upstream]

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = LOG_DIR / f'{key}.log'
        env = dict(os.environ, PYTHONUNBUFFERED='1')
        env.pop('DFL_UI_CONTROL_TOKEN', None)      # 不是控制中心拉起的，没有停止令牌
        with log.open('ab') as stream:
            process = subprocess.Popen(argv, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=stream,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        registry.record(key, port, process.pid, source='sidebar-launcher')
        if not _wait_ready(key, port, SPEC[key]['ready'], process):
            if process.poll() is not None:
                registry.forget(key, owner_pid=process.pid)
                if _service_ready(key, port):
                    return {'url': registry.public_url(key) or registry.url_for(key, port),
                            'started': False, 'reused': True, 'port': port}
                raise ValueError(f'{key} 启动进程已退出（代码 {process.returncode}），看 {log}')
            raise ValueError(f'{key} 没能在 {SPEC[key]["ready"]} 秒内就绪，进程可能仍在启动，看 {log}')
        # 网关开着就回"人该看到的地址"（<key>.localhost:8080），别把人甩出单端口
        public = registry.public_url(key) or registry.url_for(key, port)
        return {'url': public, 'started': True, 'pid': process.pid, 'port': port}


def idle_reaper(seen: dict, busy, stop, key: str = '', logger=None) -> threading.Thread | None:
    """服务自己数闲置时间，够了就优雅退出（busy 时有任务在跑，绝不停）。

    seen 是 {"t": 最近一次真实请求时间}，由各后端的请求处理更新。
    """
    ttl = idle_seconds()
    if ttl <= 0:
        return None

    def loop():
        while True:
            time.sleep(30)
            try:
                if busy():
                    continue
                if time.time() - float(seen.get('t', time.time())) < ttl:
                    continue
                if logger:
                    logger(f'闲置 {ttl // 60} 分钟无访问，自动退出（再点开即重新启动）')
                stop()
                return
            except Exception:
                continue

    thread = threading.Thread(target=loop, daemon=True, name=f'idle-{key or "ui"}')
    thread.start()
    return thread


def _trusted(headers) -> bool:
    """只接受本机同源请求：Host 必须是 loopback，Origin 给了就必须一致。"""
    host = (headers.get('Host') or '').strip()
    if not host:
        return False
    name, _, port = host.rpartition(':')
    if name not in ('127.0.0.1', 'localhost') or not port.isdigit():
        return False
    if (headers.get('Sec-Fetch-Site') or '') == 'cross-site':
        return False
    origin = headers.get('Origin')
    if origin and urlsplit(origin).netloc != host:
        return False
    return True


def http_route(path: str, method: str, headers, body: bytes = b''):
    """给各后端复用：返回 (status, payload) 表示"我处理了"，None 表示不是我的路由。"""
    if path == '/api/ui-status' and method == 'GET':
        if not _trusted(headers):
            return 403, {'error': '仅允许本机同源请求'}
        return 200, {'version': VERSION, 'services': status()}
    prefix = '/api/ui-launch/'
    if path.startswith(prefix) and method == 'POST':
        if not _trusted(headers):
            return 403, {'error': '仅允许本机同源请求'}
        key = path[len(prefix):].strip('/')
        try:
            root = ''
            if body:
                try:
                    root = str((json.loads(body) or {}).get('root') or '')
                except (ValueError, AttributeError, TypeError):
                    root = ''
            return 200, ensure(key, root)
        except ValueError as error:
            return 409, {'error': str(error)}
        except OSError as error:
            return 500, {'error': f'启动失败：{error}'}
    return None
