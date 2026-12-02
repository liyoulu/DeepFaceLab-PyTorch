"""Standalone UI host with explicit, verified local training controls.

Serving the UI never starts training or imports Torch. Chart history can read
statistics from the existing local checkpoint without loading model weights.

python -m WebUI.monitor_server --port 6791 --upstream http://127.0.0.1:6789
python -m WebUI.monitor_server --port 6792 --demo
"""
import argparse
import base64
import io
import json
import os
from pathlib import Path
import secrets
import socket
import threading
import time
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from WebUI import lan_access
from WebUI.monitor_protocol import VERSION, public_command
from WebUI.training_output import training_output, find_training_process, TerminalFeed
from WebUI.preview_store import PreviewTrash
from WebUI import training_stages as stages
from WebUI import training_launcher

ROOT = Path(__file__).resolve().parents[1]
# 训练进程内嵌看板的固定端口：看板可以先于训练启动，训练一起来就自动接上这里
TRAINER_URL = 'http://127.0.0.1:6789'
READ_ROUTES = {'/loss-history', '/current-model-options', '/current-settings',
               '/api/models', '/app-shell.json', '/api/preview-landmarks', '/marks', '/api/preview-cache'}
WRITE_ROUTES = {'/request-save', '/request-quit', '/update-model-options',
                '/update-settings', '/FlitGame/api/trash', '/reveal-path'}


def loopback_url(value):
    p = urlsplit(value)
    if (p.scheme != 'http' or p.hostname not in ('127.0.0.1', 'localhost', '::1')
            or p.username or p.password or p.path not in ('', '/') or p.query or p.fragment):
        raise ValueError('上游必须是本机 HTTP 服务地址')
    if not p.port:
        raise ValueError('上游地址需要端口')
    return value.rstrip('/')


def fetch_json(base, path, timeout=2):
    with urlopen(base + path, timeout=timeout) as r:
        if 'application/json' not in r.headers.get('Content-Type', ''):
            raise ValueError('服务没有返回 JSON')
        return json.load(r)


class MonitorState:
    def __init__(self, upstream=None, demo=False, model_dir=None):
        self.upstream = loopback_url(upstream) if upstream else None
        self.demo = demo
        self.model_dir = str(model_dir or ROOT / 'workspace' / 'model')
        try:
            # 默认指向 workspace/model，但真正在训的可能是 workspace/model_身份C：
            # 按 _data.dat 的最新修改时间挑，否则「启动训练」会去恢复另一个模型。
            from core import checkpoint_stats
            self.model_dir = str(checkpoint_stats.pick_active_model_dir(self.model_dir))
        except Exception:
            pass
        self.instance_id = secrets.token_hex(12)
        self.stop = threading.Event()
        self.started = time.time()
        self._adopt_probe = 0.0
        self.demo_options = {'model_name': 'UI 测试', 'resolution': 256, 'face_type': 'wf', 'archi': 'liae', 'lr': 0.00005}
        self.history = [[round(.32 - i * .0003 + (i % 11) * .002, 4),
                         round(.38 - i * .00025 + (i % 7) * .002, 4)] for i in range(180)]
        self.demo_image = None
        self.demo_cache = []
        self.runtime_cache = (0, None)
        self.terminal_feed = TerminalFeed()
        self.trash_store = None
        self.trash_init_lock = threading.Lock()
        self._loss_api_probe = 0
        self._loss_api_supported = None
        # 阶段账本与训练进程共用 workspace/train_stages.json；只读，写账本的是训练侧的 poller。
        try:
            stages.configure(str(Path(os.path.abspath(self.model_dir)).parent))
        except Exception:
            pass

    def loss_series(self):
        from WebUI.loss_chart_data import history_payload, checkpoint_payload
        if self.demo:
            payload = history_payload(self.history, 12000, model_key='demo', source='demo')
            for i, row in enumerate(payload['records']):
                row['ts'] = self.started - (len(self.history) - 1 - i) * 2
            return payload
        # Legacy trainers do not know this API. Back off rather than repeatedly
        # hitting their catch-all HTML route; saved checkpoints remain available.
        if self.upstream and (self._loss_api_supported is not False or time.time() - self._loss_api_probe > 30):
            self._loss_api_probe = time.time()
            try:
                payload = fetch_json(self.upstream, '/api/loss-series')
                if isinstance(payload, dict) and isinstance(payload.get('records'), list):
                    self._loss_api_supported = True
                    return payload
            except (OSError, ValueError):
                pass
            self._loss_api_supported = False
        from core import checkpoint_stats
        from WebUI.training_output import model_dir_from_args
        port = urlsplit(self.upstream).port if self.upstream else 6789
        process = find_training_process(port)
        try:
            active_dir = model_dir_from_args(process.cmdline()) if process else None
        except Exception:
            active_dir = None
        directory = checkpoint_stats.resolve_model_dir(active_dir, self.model_dir)
        return checkpoint_payload(directory) if directory else history_payload([], None, source='unavailable')

    def sample_trash(self):
        if not self.upstream or self.demo:
            raise ValueError('未连接可验证的训练')
        process = find_training_process(urlsplit(self.upstream).port)
        if process is None:
            if self.trash_store is not None:
                return self.trash_store
            roots = [(ROOT/'workspace'/side/'aligned').resolve() for side in ('data_src', 'data_dst')]
            identity = hashlib.sha256('\n'.join(map(str, roots)).encode()).hexdigest()[:24]
            journal = ROOT/'logs'/'preview-trash'/(identity+'.json')
            if not journal.is_file():
                raise ValueError('训练进程身份尚未验证，且没有当前工作区的恢复记录')
            with self.trash_init_lock:
                if self.trash_store is None:
                    self.trash_store = PreviewTrash(roots, journal)
                return self.trash_store
        args = process.cmdline()
        roots = []
        for flag in ('--training-data-src-dir', '--training-data-dst-dir'):
            value = next((arg.split('=', 1)[1] for arg in args if arg.startswith(flag + '=')), None)
            if value is None and flag in args:
                value = args[args.index(flag) + 1]
            if not value:
                raise ValueError('训练没有提供完整样本目录')
            root = Path(value)
            roots.append((Path(process.cwd()) / root).resolve())
        with self.trash_init_lock:
            if self.trash_store is None or self.trash_store.roots != tuple(roots):
                identity = hashlib.sha256('\n'.join(map(str, roots)).encode()).hexdigest()[:24]
                self.trash_store = PreviewTrash(roots, ROOT/'logs'/'preview-trash'/(identity+'.json'))
            return self.trash_store

    def adopt_running_training(self):
        """看板先开、训练后起：训练一旦在 6789 应答，就自动接上去。

        只认身份（`/api/runtime` 的 service_id），绝不因为"某个端口有 200"就当成训练。
        探测节流 3 秒，失败就继续当"独立查看"。
        """
        if self.upstream or self.demo:
            return
        now = time.time()
        if now - self._adopt_probe < 3:
            return
        self._adopt_probe = now
        try:
            upstream = fetch_json(TRAINER_URL, '/api/runtime', timeout=1)
        except (OSError, ValueError):
            return
        if upstream.get('service_id') == 'dfl-monitor':
            self.upstream = TRAINER_URL
            self.runtime_cache = (0, None)

    def runtime(self):
        info = {'service_id': 'dfl-monitor', 'version': VERSION,
                'instance_id': self.instance_id, 'mode': 'demo' if self.demo else 'archive',
                'label': '演示数据 · 不连接训练' if self.demo else '独立查看 · 未连接训练',
                'command': '', 'command_source': '', 'cwd': str(ROOT),
                'capabilities': {'preview': self.demo, 'save': False, 'quit': False,
                                 'edit': self.demo, 'trash': False}}
        self.adopt_running_training()
        if self.upstream:
            now, cached = self.runtime_cache
            if cached is not None and time.time() - now < 5:
                return cached
            try:
                upstream = fetch_json(self.upstream, '/api/runtime')
                if upstream.get('service_id') != 'dfl-monitor':
                    raise ValueError('服务身份不符')
                info.update(upstream)
                info['mode'] = 'proxy'
                info['label'] = '独立界面 · 已连接训练' if upstream['capabilities']['save'] else '独立界面 · 上游只读'
            except (OSError, ValueError, KeyError):
                # Older trainers have no runtime route. Probe a specific JSON API,
                # never claim readiness because the catch-all homepage returns 200.
                try:
                    fetch_json(self.upstream, '/loss-history')
                    info.update(mode='proxy', label='独立界面 · 已连接旧版训练服务')
                    info['command'] = self._legacy_command()
                    verified = bool(info['command'])
                    info['capabilities'] = dict(preview=verified, save=verified, quit=verified, edit=verified, trash=verified)
                    info['command_source'] = '本机训练进程（已隐藏密码）' if info['command'] else ''
                except (OSError, ValueError):
                    info.update(mode='offline', label='独立界面 · 训练服务离线')
            info['upstream'] = self.upstream
            self.runtime_cache = (time.time(), info)
        return info

    def _legacy_command(self):
        try:
            import psutil
            port = urlsplit(self.upstream).port
            expected = (ROOT / 'python/python.exe').resolve()
            def verified(process):
                try:
                    if Path(process.exe()).resolve() != expected:
                        return ''
                    args = process.cmdline()
                    if not any('main.py' in x for x in args) or 'train' not in args:
                        return ''
                    for index, arg in enumerate(args):
                        if arg == '--webui-port' and index + 1 < len(args) and args[index+1] == str(port):
                            return public_command(args)
                        if arg == '--webui-port=' + str(port):
                            return public_command(args)
                except (psutil.Error, OSError, ValueError):
                    pass
                return ''
            # Windows can report listener PID 0 while accepted sockets have the
            # correct owner. Validate executable AND explicit trainer port too.
            owners = {c.pid for c in psutil.net_connections(kind='tcp')
                      if c.laddr and c.laddr.port == port and c.pid
                      and c.status in (psutil.CONN_LISTEN, psutil.CONN_ESTABLISHED)}
            commands = []
            for pid in owners:
                try:
                    command = verified(psutil.Process(pid))
                    if command:
                        commands.append(command)
                except psutil.Error:
                    pass
            if not commands:
                for process in psutil.process_iter(['name']):
                    if (process.info.get('name') or '').lower() == 'python.exe':
                        command = verified(process)
                        if command:
                            commands.append(command)
            unique = set(commands)
            return unique.pop() if len(unique) == 1 else ''
        except (ImportError, OSError):
            return ''


    def preview(self, batch=0):
        if self.demo_image is None:
            self.demo_image = {}
        if batch not in self.demo_image:
            # Explicit diagnostic fixture, never presented as a real trained face.
            from PIL import Image, ImageDraw
            image = Image.new('RGB', (1000, 800))
            draw = ImageDraw.Draw(image)
            for row in range(4):
                for col in range(5):
                    x, y = col * 200, row * 200
                    v = 35 + row * 18 + col * 14 + batch * 6
                    draw.rectangle((x, y, x+198, y+198), fill=(v, v, v))
                    draw.text((x+16, y+18), f'B{batch+1} SAMPLE {row+1}.{col+1}', fill='white')
                    draw.rectangle((x+32, y+48, x+168, y+168), outline='white', width=2)
            buf = io.BytesIO()
            image.save(buf, 'PNG')
            self.demo_image[batch] = base64.b64encode(buf.getvalue()).decode()
        return {'type': 'preview', 'previews': [{'name': n, 'data': self.demo_image[batch]}
                for n in ('测试样本', '遮罩测试', '输入测试', '合成测试')],
                'labels': {'n_cols': 5, 'n_samples': 4,
                           'src_fnames': [f'UI-DEMO-SRC-{i+1}.jpg' for i in range(4)],
                           'dst_fnames': [f'UI-DEMO-DST-{i+1}.jpg' for i in range(4)]}}


class MonitorHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def touch(self):
        """最近一次真实请求时间：控制中心的闲置自停据此判断有没有人在看。"""
        self.server.last_request = time.time()

    @property
    def state(self):
        return self.server.state

    def send(self, data, kind='application/json', status=200):
        if isinstance(data, (dict, list)):
            data = json.dumps(data, ensure_ascii=False).encode()
        elif isinstance(data, str):
            data = data.encode()
        self.send_response(status)
        self.send_header('Content-Type', kind + '; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionError):
            pass

    def trusted(self):
        host = self.headers.get('Host', '')
        port = self.server.server_port
        # 局域网白名单：本机永远可以；开了局域网就把"本机 IP:<port>"也当成合法 Host
        if not lan_access.allowed(self.client_address[0]):
            return False
        allowed = {f'127.0.0.1:{port}', f'localhost:{port}'}
        if lan_access.enabled():
            allowed.add(f'{lan_access.lan_ip()}:{port}')
        if host not in allowed:
            return False
        # 从别的界面（另一个端口）点侧边栏跳进来 = 一次文档导航：
        # Chrome 会带 Sec-Fetch-Site: cross-site，但它不是跨站脚本请求，必须放行，
        # 否则"四端互跳"根本走不通。只对 GET + navigate 放行，POST 仍按同源校验。
        if self.command == 'GET' and (self.headers.get('Sec-Fetch-Mode') or '').lower() == 'navigate':
            return True
        return (self.headers.get('Sec-Fetch-Site') != 'cross-site'
                and self.headers.get('Origin', 'http://' + host) == 'http://' + host)

    def proxy(self):
        try:
            body = self.rfile.read(int(self.headers.get('Content-Length', 0))) if self.command == 'POST' else None
            req = Request(self.state.upstream + self.path, data=body, method=self.command,
                          headers={'Content-Type': 'application/json'})
            with urlopen(req, timeout=8) as r:
                self.send(r.read(), r.headers.get('Content-Type', 'application/json').split(';')[0], r.status)
        except HTTPError as e:
            self.send(e.read(), 'application/json', e.code)
        except (OSError, ValueError):
            self.send({'error': '训练服务未响应，保留当前画面，可稍后重试'}, status=503)

    def do_GET(self):
        if not self.trusted():
            return self.send({'error': '仅允许本机同源请求'}, status=403)
        path = urlsplit(self.path).path
        if path == '/api/ui-status':
            from WebUI import service_launcher
            return self.send(service_launcher.http_route(path, 'GET', self.headers)[1])
        if path != '/api/ui-service':
            self.touch()
        files = {'/': ROOT/'WebUI/trainer.html', '/Trainer': ROOT/'WebUI/trainer.html',
                 '/ui-kit.css': ROOT/'assets/ui-kit.css', '/monitor.css': ROOT/'assets/monitor.css',
                 '/app-shell.js': ROOT/'assets/app-shell.js'}
        if path in files:
            kind = 'text/css' if path.endswith('.css') else 'application/javascript' if path.endswith('.js') else 'text/html'
            return self.send(files[path].read_bytes(), kind)
        if path == '/api/runtime':
            return self.send(self.state.runtime())
        if path == '/api/loss-series':
            return self.send(self.state.loss_series())
        if path == '/api/sidebar-context':
            if self.state.demo:
                return self.send({'title':'演示模型'})
            port = urlsplit(self.state.upstream).port if self.state.upstream else 6789
            info = training_launcher.resume_info(self.state.model_dir, port)[0]
            return self.send({'title':info.get('model') or '未选择模型'})
        if path == '/api/training/resume':
            if self.state.demo:
                return self.send({'running':False,'available':False,'model':'','demo':True})
            try:
                port = urlsplit(self.state.upstream).port if self.state.upstream else 6789
                return self.send(training_launcher.resume_info(self.state.model_dir, port)[0])
            except (OSError, ValueError) as error:
                return self.send({'error':str(error)}, status=400)
        if path == '/api/terminal':
            if self.state.demo:
                return self.send({'status': 'demo', 'message': '演示输出，不连接真实训练',
                                  'summary': {'status': 'ready', 'iter': 12000, 'start_iter': 11501,
                                              'count': 500, 'time': '演示', 'src': .31, 'dst': .36},
                                  'streams': [{'name': 'UI fixture', 'text': '[demo] terminal output fixture\n[demo] waiting for next event'}]})
            # 哪怕 6789 还没起来，只要训练进程已经把 stdout 写进 logs/ 里的日志，
            # 终端就能显示"正在装载/正在启动"的进度（training_output 只读句柄，不碰进程）。
            port = urlsplit(self.state.upstream).port if self.state.upstream else 6789
            data = training_output(port)
            if data.get('status') == 'ready':
                data['text'] = self.state.terminal_feed.update(data)
                try:
                    data['stage'] = stages.summary()
                except Exception:
                    data['stage'] = {'status': 'pending'}
                return self.send(data)
            # 没有训练进程 = 没有 stdout 可读，但检查点里有 iter + loss_history，
            # 至少把 SRC/DST MEAN 显示出来（Δ/H 需要保存时刻的真实时间戳，这里给不了）。
            try:
                from core import checkpoint_stats
                from WebUI import training_output as _output
                # 正在训练的那个模型优先（psutil 读 cmdline 的 --model-dir）：
                # 默认目录里可能躺着别的模型几天前的 dat，捡错了就是显示另一个模型的数字。
                running = _output.find_training_process(port)
                running_dir = _output.model_dir_from_args(running.cmdline()) if running else None
                model_dir = checkpoint_stats.resolve_model_dir(running_dir, self.state.model_dir)
                fallback = checkpoint_stats.summary(model_dir) if model_dir else \
                    {'status': 'pending', 'message': '没有可用检查点（`<模型>_data.dat`）'}
            except Exception:
                fallback = {'status': 'pending', 'message': '检查点暂不可读'}
            return self.send({'status': 'unavailable', 'message': '尚未连接训练终端', 'streams': [],
                              'summary': fallback,
                              'loss_rate': {'status': 'pending',
                                            'message': 'Δ/H 需要保存时刻的真实时间（检查点里只有迭代号）'}})
        if path == '/api/stages':
            from urllib.parse import parse_qs
            query = parse_qs(urlsplit(self.path).query)
            name = query.get('model', [None])[0]
            return self.send({'model': name, 'stages': stages.stages(name)})
        if path == '/SampleViz' or path.startswith('/SampleViz/'):
            return self.sample_viz(path)
        if path == '/api/preview/undo':
            try:
                return self.send(self.state.sample_trash().status())
            except (OSError, ValueError) as error:
                return self.send({'undo_id': None, 'error': str(error)})
        if path == '/api/preview-cache' and self.state.demo:
            return self.send({'batches': self.state.demo_cache})
        if path == '/api/ui-service':
            # Readiness describes this UI, and must not wait for training discovery
            # or an unavailable upstream. The page reports training connectivity.
            runtime = self.state.runtime_cache[1] or {}
            return self.send({'service_id': 'monitor-ui', 'instance_id': self.state.instance_id,
                              'version': VERSION, 'last_request': getattr(self.server, 'last_request', 0),
                              'activity': 'connected' if runtime.get('mode') == 'proxy' else 'idle', 'label': runtime.get('label', '看板已启动')})
        if path == '/events':
            return self.events()
        if path == '/request-preview':
            if self.state.demo:
                from urllib.parse import parse_qs
                query = parse_qs(urlsplit(self.path).query)
                request_id = query.get('request_id', [secrets.token_hex(8)])[0][:96]
                try:
                    count = max(1, min(4, int(query.get('batches', ['4'])[0])))
                except ValueError:
                    count = 4
                self.state.demo_cache = [{**self.state.preview(index), 'request_id': request_id,
                                          'batch_id': request_id+':'+str(index), 'batch_index': index,
                                          'batch_total': count} for index in range(count)]
                return self.send({**self.state.demo_cache[0], 'batches': self.state.demo_cache})
            if self.state.upstream:
                return self.proxy()
            return self.send({'error': '未连接训练，没有可刷新的实时预览'}, status=409)
        if self.state.upstream and path in READ_ROUTES:
            return self.proxy()
        if path == '/loss-history':
            return self.send(self.state.history if self.state.demo else [])
        if path == '/current-model-options':
            return self.send(self.state.demo_options if self.state.demo else {})
        if path in ('/api/models',):
            return self.send([])
        if path == '/app-shell.json':
            # 端口不写死：侧边栏从登记表拿各界面现在的真实地址
            try:
                from WebUI import service_registry as _services
                return self.send({'links': _services.links()})
            except Exception:
                return self.send({})
        if path == '/FaceID':
            # 侧边栏「相册」入口：转到相册进程（可能被分到空闲端口）
            try:
                from WebUI import service_registry as _services
                target = _services.public_url('gallery')
            except Exception:
                target = ''
            if not target:
                return self.send({'error': '相册没有在运行'}, status=404)
            self.send_response(302)
            self.send_header('Location', target.rstrip('/') + '/')
            self.end_headers()
            return
        if path in ('/current-settings',):
            return self.send({})
        return self.send({'error': '没有此接口'}, status=404)

    def sample_viz(self, path):
        """角度分布页：读 aligned 的 metadata 现算，和训练在不在跑无关。

        原先只挂在训练进程的 6789 上，看板（6791）没有，所以训练没起来就看不到；
        这里按需 import（numpy/DFLIMG 不便宜，不让它在启动时就付），并把 workspace
        指到模型目录的父目录（abspath，不跟穿 junction）。
        """
        try:
            from samplelib import page_sample_viz as viz
        except ImportError:
            return self.send({'error': '角度分布模块不可用（samplelib.page_sample_viz 缺失）'}, status=404)
        model_dir = getattr(self.state, 'model_dir', '') or ''
        if model_dir:
            viz.WORKSPACE = str(Path(os.path.abspath(model_dir)).parent)
        else:
            # 没选模型时回退到 workspace，否则目录列表是空的。
            viz.WORKSPACE = str(Path(os.path.abspath(__file__)).parent.parent / 'workspace')
        if path == '/SampleViz':
            return self.send(viz.HTML.encode(), 'text/html; charset=utf-8')
        from urllib.parse import parse_qs
        if path == '/SampleViz/api/dirs':
            return self.send(viz.scan_aligned_dirs())
        if path == '/SampleViz/api/progress':
            return self.send(viz.get_progress())
        if path == '/SampleViz/api/data':
            directory = parse_qs(urlsplit(self.path).query).get('dir', [None])[0]
            if not directory:
                return self.send({'error': 'missing dir'}, status=400)
            return self.send(viz.get_angle_data(directory))
        return self.send({'error': '没有此接口'}, status=404)

    def events(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            if self.state.upstream:
                with urlopen(self.state.upstream + '/events', timeout=25) as r:
                    if 'text/event-stream' not in r.headers.get('Content-Type', ''):
                        raise ValueError('事件流类型错误')
                    while not self.state.stop.is_set():
                        line = r.readline()
                        if not line:
                            break
                        self.wfile.write(line)
                        self.wfile.flush()
            else:
                def emit(payload):
                    self.wfile.write(('data: '+json.dumps(payload)+'\n\n').encode())
                    self.wfile.flush()
                if self.state.demo:
                    emit({'iter': 12000, 'speed': .75, 'loss': self.state.history[-1], 'demo': True})
                    for batch in self.state.demo_cache or [self.state.preview()]:
                        emit(batch)
                while not self.state.stop.wait(3):
                    self.wfile.write(b': ping\n\n')
                    self.wfile.flush()
        except (OSError, ValueError):
            pass

    def do_POST(self):
        if not self.trusted():
            return self.send({'error': '仅允许本机同源请求'}, status=403)
        path = urlsplit(self.path).path
        if path.startswith('/api/ui-launch/'):
            from WebUI import service_launcher
            try:
                length = int(self.headers.get('Content-Length', 0))
                body = self.rfile.read(length) if 0 <= length <= 65536 else b''
            except (TypeError, ValueError, OSError):
                body = b''
            code, payload = service_launcher.http_route(path, 'POST', self.headers, body)
            return self.send(payload, status=code)
        if not path.startswith('/api/ui-'):
            self.touch()
        if path == '/api/training/force-stop':
            if self.state.demo:
                return self.send({'error':'演示模式不能中止训练'}, status=409)
            try:
                length = int(self.headers.get('Content-Length', 0))
                if not 0 < length <= 1024:
                    raise ValueError('请求大小无效')
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError('需要 JSON 对象')
                port = urlsplit(self.state.upstream).port if self.state.upstream else 6789
                result = training_launcher.force_stop(data.get('pid'), data.get('started_at'), port)
                self.state.runtime_cache = (0, None)
                return self.send(result)
            except (OSError, ValueError) as error:
                return self.send({'error':str(error)}, status=409)
        if path == '/api/training/resume':
            if self.state.demo:
                return self.send({'error':'演示模式不启动训练'}, status=409)
            try:
                port = urlsplit(self.state.upstream).port if self.state.upstream else 6789
                result = training_launcher.resume(self.state.model_dir, port)
                self.state.runtime_cache = (0, None)
                return self.send(result)
            except (OSError, ValueError) as error:
                return self.send({'error':str(error)}, status=400)
        if path in ('/api/preview/trash', '/api/preview/undo'):
            try:
                length = int(self.headers.get('Content-Length', 0))
                if not 0 < length <= 65536:
                    raise ValueError('请求大小无效')
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError('需要 JSON 对象')
                store = self.state.sample_trash()
                if path.endswith('/undo'):
                    result = store.undo(data.get('undo_id'))
                else:
                    paths = data.get('paths')
                    if not isinstance(paths, list) or not paths or len(paths) > 64 or not all(isinstance(p, str) for p in paths):
                        raise ValueError('需要 1–64 个样本文件')
                    batches = fetch_json(self.state.upstream, '/api/preview-cache')['batches']
                    batch = next((b for b in batches if b.get('batch_id') == data.get('batch_id')), None)
                    if not batch:
                        raise ValueError('该批预览已过期，请刷新并重新选择')
                    labels = batch.get('labels') or {}
                    result = store.trash(paths, (labels.get('src_fnames') or []) + (labels.get('dst_fnames') or []))
                return self.send(result)
            except (OSError, ValueError, KeyError, TypeError) as error:
                return self.send({'error': str(error)}, status=400)
        if path == '/api/ui-shutdown':
            token = os.environ.get('DFL_UI_CONTROL_TOKEN', '')
            if not token or not secrets.compare_digest(token, self.headers.get('X-Control-Token', '')):
                return self.send({'error': '不是此管理器创建的服务'}, status=403)
            self.send({'accepted': True})
            self.state.stop.set()
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if path not in WRITE_ROUTES:
            return self.send({'error': '没有此接口'}, status=404)
        if self.state.upstream:
            capability = {'/request-save':'save','/request-quit':'quit','/FlitGame/api/trash':'trash','/reveal-path':'preview'}.get(path,'edit')
            if not self.state.runtime()['capabilities'].get(capability):
                return self.send({'error': '尚未验证训练控制能力'}, status=409)
            return self.proxy()
        if self.state.demo and path in ('/update-settings', '/update-model-options'):
            try:
                length = int(self.headers.get('Content-Length', 0))
                if not 0 <= length <= 8192:
                    raise ValueError('请求过大')
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError('需要对象')
            except ValueError:
                return self.send({'error': '参数需要有效 JSON 对象'}, status=400)
            self.state.demo_options.update(data)
            return self.send({'ok': True, 'demo': True})
        return self.send({'error': '独立查看/演示模式不能保存、退出训练或删除样本'}, status=409)


def make_server(port=6791, upstream=None, demo=False, model_dir=None):
    state = MonitorState(upstream=upstream, demo=demo, model_dir=model_dir)
    server = ThreadingHTTPServer((lan_access.listen_host(), port), MonitorHandler)
    server.daemon_threads = True
    server.state = state
    server.last_request = time.time()
    if upstream and urlsplit(upstream).port == server.server_port:
        server.server_close()
        raise ValueError('看板不能代理自身端口')
    return server


def main():
    parser = argparse.ArgumentParser(description='独立训练看板，不启动训练或加载模型')
    parser.add_argument('--port', type=int, default=6791)
    parser.add_argument('--upstream', help='可选：已运行训练的本机 HTTP 地址')
    parser.add_argument('--demo', action='store_true', help='隔离演示数据，可测试界面与模拟改参')
    parser.add_argument('--model-dir', default=str(ROOT/'workspace/model'))
    parser.add_argument('--interval', type=int, default=2, help=argparse.SUPPRESS)
    parser.add_argument('--host', help='监听地址；默认按 DFL_UI_LAN 决定（本机/所有网卡）')
    args = parser.parse_args()
    if args.host and args.host not in ('127.0.0.1', 'localhost'):
        os.environ['DFL_UI_LAN'] = '1'
    if args.demo and args.upstream:
        parser.error('--demo 不能连接真实训练')
    server = make_server(args.port, args.upstream, args.demo, args.model_dir)
    try:
        from WebUI import service_registry as _services
        _services.record('monitor', server.server_port, os.getpid(), source='monitor_server')
    except Exception:
        pass
    try:
        # 独立看板只是"看"：没人看了就自己退出，不靠常驻进程盯
        from WebUI import service_launcher as _launcher

        class _Seen:
            def get(self, key, default=0):
                return getattr(server, 'last_request', default)

        def _stop():
            server.state.stop.set()
            server.shutdown()
        _launcher.idle_reaper(_Seen(), lambda: False, _stop, 'monitor',
                              logger=lambda message: print(f'[monitor] {message}', flush=True))
    except Exception:
        pass
    print(f'[Monitor UI] http://127.0.0.1:{server.server_port}/Trainer', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.state.stop.set()
        server.server_close()
        try:
            from WebUI import service_registry as _services
            _services.forget('monitor')
        except Exception:
            pass


if __name__ == '__main__':
    main()
