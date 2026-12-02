#!/usr/bin/env python3
import argparse
import base64
import json
import os
import time
import threading
import webbrowser
from pathlib import Path

if __name__ == '__main__':
    from WebUI.monitor_server import main
    main()
    raise SystemExit

import ipaddress
import urllib.request
import urllib.error
import json as _json

_geo_cache = {}

def _get_ip_location(ip_str):
    if ip_str in _geo_cache:
        return _geo_cache[ip_str]
    try:
        ip_obj = ipaddress.ip_address(ip_str)
        if ip_obj.is_private or ip_obj.is_loopback:
            _geo_cache[ip_str] = 'local'
            return 'local'
    except Exception:
        pass
    try:
        req = urllib.request.Request(
            f'http://ip-api.com/json/{ip_str}?lang=zh-CN',
            headers={'User-Agent': 'DFL-WebUI/1.0'},
        )
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = _json.loads(resp.read())
            if data.get('status') == 'success':
                loc = f"{data.get('city', '')} {data.get('regionName', '')}".strip() or '未知'
                _geo_cache[ip_str] = loc
                return loc
    except Exception:
        pass
    _geo_cache[ip_str] = '未知'
    return '未知'

# numpy-aware JSON encoder for model options with numpy types
class _NumpyEncoder(json.JSONEncoder):
    def default(self, o):
        import numpy as np
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, (np.floating,)):
            return float(o)
        if isinstance(o, (np.ndarray,)):
            return o.tolist()
        if isinstance(o, (np.bool_,)):
            return bool(o)
        return super().default(o)
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import urlparse, parse_qs

try:
    from WebUI import page_flit_game as _flit
except ImportError:
    try:
        import page_flit_game as _flit
    except ImportError:
        _flit = None

try:
    from WebUI import page_settings as _settings_mod
except ImportError:
    try:
        import page_settings as _settings_mod
    except ImportError:
        _settings_mod = None

try:
    from samplelib import page_sample_viz as _viz_mod
except ImportError:
    try:
        import page_sample_viz as _viz_mod
    except ImportError:
        _viz_mod = None

try:
    from WebUI import page_merger_studio as _merger_mod
except ImportError:
    try:
        import page_merger_studio as _merger_mod
    except ImportError:
        _merger_mod = None

# 训练阶段账本：每个阶段练了多少 iter、相对上一阶段动了哪些参数
try:
    from WebUI import training_stages as _stages
except ImportError:
    import training_stages as _stages

# 各界面现在监听在哪（端口不写死，见 service_registry）
try:
    from WebUI import service_registry as _services
except ImportError:
    import service_registry as _services

# 侧边栏自己拉起别的界面（不需要先开控制中心）
try:
    from WebUI import service_launcher as _launcher
except ImportError:
    import service_launcher as _launcher

try:
    from core.leras import nn
    nn.initialize_main_env()
except Exception:
    pass

try:
    from WebUI.studio_backend import StudioBackend
    _studio_be = StudioBackend()
    from WebUI import studio_settings as _studio_settings
    _ws_dir = os.getcwd()
    _studio_settings.init(_ws_dir)
    if _studio_be is not None:
        _studio_be.set_workspace(_ws_dir)
    # [MergerStudio] logs suppressed
    # print(f"[MergerStudio] Workspace: {_ws_dir}")
    # print(f"[MergerStudio] Cache: {os.path.join(_ws_dir, "studio_cache")}")
except ImportError:
    _studio_be = None
    _ws_dir = os.getcwd()

def _monitor_identity(base):
    """确认 base 上真是独立看板（而不是端口被别的服务占了）。"""
    from urllib.request import urlopen
    with urlopen(base + '/api/ui-service', timeout=4) as response:
        if json.load(response).get('service_id') != 'monitor-ui':
            raise ValueError('独立看板身份不符')


def monitor_base():
    """独立看板的地址：登记表里活着的记录优先，其次登记表的默认端口。

    端口不写死在页面里——写死的那个一旦和登记表不一致，代理就会打到别的服务头上。
    """
    try:
        from WebUI import service_registry
        entry = (service_registry.read() or {}).get('monitor') or {}
        port = int(entry.get('port') or 0) or int((service_registry.DEFAULT_PORTS or {}).get('monitor') or 0)
        return 'http://127.0.0.1:%d' % port if port else ''
    except Exception:
        return ''


def start_monitor():
    """独立看板没在跑就按需拉起（和侧边栏「启动」同一条路）；失败返回空串。

    删除/撤销预览样图只是"顺带"用独立看板的撤销日志，不该因为仪表盘没开就失败。
    """
    try:
        from WebUI import service_launcher
        info = service_launcher.ensure('monitor') or {}
        port = int(info.get('port') or 0)
        return 'http://127.0.0.1:%d' % port if port else ''
    except Exception:
        return ''


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True

_mem_cache = {}
_mem_cache_lock = threading.Lock()
_loss_chart_anchor = None
# 最近一次预览里的样本文件完整路径（/reveal-path 白名单用）
_preview_paths = set()
_preview_paths_lock = threading.Lock()
_preview_requested = threading.Event()
_preview_request = None
_preview_request_lock = threading.Lock()
_preview_batches_cache = []
_save_requested = threading.Event()
_close_requested = threading.Event()

# 预览标记点兜底缓存：图里没有内嵌标记点时才会走 FAN 推理，结果进程内复用
_lm_result_cache = {}
_lm_result_lock = threading.Lock()
_lm_result_missing = object()

def _push_preview():
    """把内存里攒好的预览图通过 SSE 推出去，前端不再轮询 /preview。

    /preview 的 pop 语义天然有竞态：前端问的时候图可能还没渲染完，只能反复问。
    推模型则相反——训练侧画完一批推一批，前端收一条画一条，问的次数 = 0。
    """
    with _mem_cache_lock:
        raw = _mem_cache.pop('previews', {})
        lbl = _mem_cache.pop('preview_labels', {})
        meta = _mem_cache.pop('preview_meta', {})
        if not raw:
            return
        # 帧清空请求标记：这一批已经交付（推给 SSE），不能再被 /preview pop 出来
    try:
        payload = {
            'type': 'preview',
            'previews': [{'name': n, 'data': base64.b64encode(d).decode()} for n, d in raw.items()],
            'labels': lbl,
            **meta,
        }
        with _mem_cache_lock:
            _preview_batches_cache.append(payload)
            del _preview_batches_cache[:-4]
        _broadcast(json.dumps(payload))
    except Exception:
        pass


_shell_dirs_cache = {'ts': 0.0, 'data': None}


def _shell_dirs():
    """侧边栏「相册」子项要用的 src/dst 目录信息。

    只暴露 workspace 下的 aligned 目录，带上人脸数；结果缓存 60 秒，
    避免每次刷新都去 listdir 四万多个文件。
    """
    import time as _t
    now = _t.time()
    if _shell_dirs_cache['data'] is not None and now - _shell_dirs_cache['ts'] < 60:
        return _shell_dirs_cache['data']

    # workspace 必须用字面父目录：MODEL_DIR 被 .resolve() 跟穿了 junction（会跑到 D 盘），
    # MARKED_DIR 是按 os.path.abspath 算的，取它的父目录才是真的 workspace。
    if MARKED_DIR is not None:
        ws = Path(MARKED_DIR).parent
    else:
        ws = Path(os.path.abspath(MODEL_DIR)).parent
    out = {}
    for key, sub in (('src', ('data_src', 'aligned')), ('dst', ('data_dst', 'aligned'))):
        d = ws / sub[0] / sub[1]
        if not d.is_dir():
            continue
        try:
            n = sum(1 for f in os.listdir(d)
                    if f.lower().endswith(('.png', '.jpg', '.jpeg')))
        except OSError:
            n = 0
        out[key] = {
            'path': str(d),
            'label': sub[0] + '/' + sub[1],
            'count': n,
        }
    _shell_dirs_cache['data'] = out
    _shell_dirs_cache['ts'] = now
    return out


def update_cache(data: dict):
    global _loss_chart_anchor
    with _mem_cache_lock:
        _mem_cache.update(data)
        history = data.get('loss_history')
        if isinstance(history, list) and history and isinstance(data.get('iter'), int):
            _loss_chart_anchor = (history, data['iter'], history[-1])
    lbl = data.get('preview_labels')
    if isinstance(lbl, dict):
        paths = set()
        for key in ('src_fnames', 'dst_fnames'):
            for f in (lbl.get(key) or []):
                if isinstance(f, str) and f:
                    try:
                        paths.add(os.path.normcase(os.path.normpath(f)))
                    except Exception:
                        pass
        with _preview_paths_lock:
            _preview_paths.update(paths)
            if len(_preview_paths) > 2048:
                _preview_paths.intersection_update(paths)
    # 新预览到齐 -> 主动推给前端，前端不要再问
    if data.get('previews'):
        _push_preview()

def queue_preview_request(request_id, batches):
    global _preview_request
    with _preview_request_lock:
        if _preview_request is not None:
            return False
        _preview_request = {'request_id': request_id, 'batches': batches}
        _preview_requested.set()
        return True


def take_preview_request():
    global _preview_request
    with _preview_request_lock:
        request = _preview_request
        _preview_request = None
        _preview_requested.clear()
        return request


def publish_preview_complete(message):
    _broadcast(json.dumps({'type': 'preview_complete', **{key: message.get(key) for key in
                            ('request_id', 'received', 'total', 'error')}}))


def is_preview_requested() -> bool:
    return _preview_requested.is_set()

def clear_preview_request():
    _preview_requested.clear()

# 一次刷新要生成几批预览（前一次请求的值，供训练线程读取）
_preview_batches = 4
_preview_batches_lock = threading.Lock()

def set_preview_batches(n: int):
    global _preview_batches
    with _preview_batches_lock:
        _preview_batches = n

def get_preview_batches() -> int:
    with _preview_batches_lock:
        return _preview_batches

def is_save_requested() -> bool:
    return _save_requested.is_set()

def clear_save_request():
    _save_requested.clear()

def is_close_requested() -> bool:
    return _close_requested.is_set()

def clear_close_request():
    _close_requested.clear()

_settings_pending = None
_settings_lock = threading.Lock()

_model_pending = None
_model_lock = threading.Lock()

WEBUI_AUTH = os.environ.get('DFL_WEBUI_PASSWORD', '')

# 密码保护暂时关闭（2026-10-18）：本机单人使用，登录/保存/退出不再要求密码。
# 设 DEEPFACE_NO_PASSWORD=0 即可恢复原来的校验行为，无需改代码。
AUTH_DISABLED = os.environ.get('DEEPFACE_NO_PASSWORD', '1') != '0'


def get_settings_update():
    global _settings_pending
    with _settings_lock:
        val = _settings_pending
        _settings_pending = None
    return val

def get_model_options_update():
    global _model_pending
    with _model_lock:
        val = _model_pending
        _model_pending = None
    if val is not None:
        print(f'[WebUI-Trace] get_model_options_update 收到: {val}')
    return val

def _read_cache():
    with _mem_cache_lock:
        return dict(_mem_cache)

# ---- 预览标记（marked）----
def _marks_dir():
    # 注意：workspace\model 是 junction，resolve() 会跟到 D 盘模型库；
    # 这里用启动参数的字面路径（abspath 不解析链接）
    if MARKED_DIR is not None:
        return Path(MARKED_DIR)
    return Path(os.getcwd()) / 'marked'


def _marks_file():
    return _marks_dir() / 'marks.json'


def load_marks():
    try:
        p = _marks_file()
        if p.exists():
            data = json.loads(p.read_text(encoding='utf-8'))
            items = data.get('items') if isinstance(data, dict) else data
            if isinstance(items, list):
                return [i for i in items if isinstance(i, dict) and i.get('path')]
    except Exception:
        pass
    return []


def save_marks(items):
    p = _marks_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {'updated': time.strftime('%Y-%m-%d %H:%M:%S'), 'items': items}
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf-8')
    return p

# ── DFM 导出（看板工具栏按钮）2026-10-22 ──────────────────────────────────
_export_dfm_state = {'running': False, 'ok': None, 'name': None, 'log': None,
                     'dfm': None, 'error': None, 'pid': None}
_export_dfm_proc = [None]
_export_dfm_lock = threading.Lock()


def _export_dfm_model_name():
    """模型目录里最新的 *_data.dat 主干（如 身份C_SAEHD）。"""
    try:
        cands = [f for f in Path(MODEL_DIR).glob('*_data.dat')
                 if f.is_file() and not f.name.startswith('.')]
        if not cands:
            return None
        return max(cands, key=lambda f: f.stat().st_mtime).name[:-len('_data.dat')]
    except OSError:
        return None


def _export_dfm_find(final_name):
    """优先同名 .dfm，其次目录里最新的 .dfm。"""
    try:
        exact = Path(MODEL_DIR) / (final_name + '.dfm')
        if exact.is_file():
            return {'path': str(exact), 'name': exact.name,
                    'mb': round(exact.stat().st_size / 1048576, 1),
                    'mtime': exact.stat().st_mtime}
        dfs = sorted(Path(MODEL_DIR).glob('*.dfm'), key=lambda f: f.stat().st_mtime)
        if dfs:
            d = dfs[-1]
            return {'path': str(d), 'name': d.name,
                    'mb': round(d.stat().st_size / 1048576, 1), 'mtime': d.stat().st_mtime}
    except OSError:
        pass
    return None


def _export_dfm_status():
    with _export_dfm_lock:
        st = dict(_export_dfm_state)
        proc = _export_dfm_proc[0]
    if st.get('running') and proc is not None:
        code = proc.poll()
        if code is not None:
            ok = (code == 0)
            dfm = _export_dfm_find(st.get('name') or '') if ok else None
            with _export_dfm_lock:
                _export_dfm_state.update(
                    running=False, ok=ok, dfm=dfm,
                    error=None if ok else 'export_dfm.py 退出码 %s' % code)
                _export_dfm_proc[0] = None
            st = dict(_export_dfm_state)
    tail = ''
    try:
        if st.get('log') and Path(st['log']).is_file():
            lines = Path(st['log']).read_text(encoding='utf-8', errors='replace').splitlines()
            tail = '\n'.join(lines[-12:])
    except OSError:
        pass
    st['log_tail'] = tail
    return st


def _export_dfm_start():
    import subprocess
    import sys as _sys
    with _export_dfm_lock:
        if _export_dfm_state.get('running'):
            return {'ok': False, 'error': '导出已在进行中'}
        name = _export_dfm_model_name()
        if not name:
            return {'ok': False, 'error': '模型目录里没有 *_data.dat：' + str(MODEL_DIR)}
        root = Path(__file__).resolve().parent.parent
        script = root / 'tools' / 'export_dfm.py'
        if not script.is_file():
            return {'ok': False, 'error': '找不到 ' + str(script)}
        log = root / 'logs' / 'export_dfm.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        stream = open(log, 'wb')
        try:
            proc = subprocess.Popen(
                [_sys.executable, str(script), '--model', 'SAEHD',
                 '--model-dir', str(Path(MODEL_DIR)), '--force-name', name],
                cwd=str(root), stdin=subprocess.DEVNULL, stdout=stream,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        finally:
            stream.close()
        _export_dfm_proc[0] = proc
        _export_dfm_state.update(running=True, ok=None, name=name, log=str(log),
                                 dfm=None, error=None, pid=proc.pid)
        return {'ok': True, 'name': name, 'log': str(log), 'pid': proc.pid}


def _scan_models(model_dir=None):
    """扫描模型目录中的已保存模型实例，从 _data.dat 读取真实配置"""
    from datetime import datetime
    import io
    import os
    import pickle

    class _TorchStub:
        """替换 torch 类型的占位符，接受任意 pickle 操作。"""
        def __new__(cls, *args, **kwargs):
            return super().__new__(cls)
        def __init__(self, *args, **kwargs):
            pass
        def __setstate__(self, state):
            pass

    class _ModelDataUnpickler(pickle.Unpickler):
        def find_class(self, module, name):
            if module == 'torch' or module.startswith('torch.'):
                return _TorchStub
            return super().find_class(module, name)

    results = []
    base = Path(model_dir or MODEL_DIR)
    if not base.exists():
        return results
    seen = set()
    for f in base.iterdir():
        if not f.is_file() or not f.name.endswith('_data.dat'):
            continue
        name = f.name[:-len('_data.dat')]
        parts = name.rsplit('_', 1)
        if len(parts) != 2:
            continue
        base_name, class_name = parts
        if base_name in seen:
            continue
        seen.add(base_name)

        options = {}
        training_iter = 0
        try:
            model_data = _ModelDataUnpickler(io.BytesIO(f.read_bytes())).load()
            options = model_data.get('options', {})
            # 只移除可能泄漏的 _TorchStub 占位符，保留 numpy 等合法类型
            options = {k: v for k, v in options.items() if type(v).__name__ != '_TorchStub'}
            training_iter = model_data.get('iter', 0)
        except Exception as e:
            import traceback
            print(f'[ERROR] WebUI _scan_models failed: {e}')
            traceback.print_exc()

        archi_val = options.get('archi', '')
        archi_type = archi_val.split('-')[0] if archi_val else ''

        stat = f.stat()
        results.append({
            'name': base_name,
            'class_name': class_name,
            'type': archi_type.upper() if archi_type else class_name,
            'full_name': name,
            'resolution': options.get('resolution', '?'),
            'archi': archi_val or '?',
            'face_type': options.get('face_type', '?'),
            'ae_dims': options.get('ae_dims', '?'),
            'e_dims': options.get('e_dims', '?'),
            'd_dims': options.get('d_dims', '?'),
            'd_mask_dims': options.get('d_mask_dims', '?'),
            'use_bf16': options.get('use_bf16', False),
            'iter': training_iter,
            'mtime': datetime.fromtimestamp(stat.st_mtime).isoformat(),
            'size': stat.st_size,
        })
    results.sort(key=lambda x: x['mtime'], reverse=True)
    return results

# SSE broadcast
_lock = threading.Lock()
_clients = []
_last_payload = None

def _broadcast(data: str):
    """广播 SSE 数据。

    写 socket 必须放在锁外：浏览器断线重连时，旧连接的 socket 可能阻塞或
    残留半死状态，若在持锁期间写它，会把整个 _poller 线程一起卡住，
    进而拖慢训练主线程（实测表现为重连后那次迭代从 1.1s 涨到 2-6s）。
    """
    global _last_payload
    msg = ('data: ' + data + '\n\n').encode()
    with _lock:
        _last_payload = msg
        clients = list(_clients)        # 先在锁内取快照
    dead = []
    for wfile in clients:               # 锁外逐个写，任何一个卡住都不影响别人
        try:
            wfile.write(msg)
            wfile.flush()
        except Exception:
            dead.append(wfile)
    if dead:
        with _lock:
            for d in dead:
                if d in _clients:
                    _clients.remove(d)

# Poller: only broadcasts iter/speed/last-loss — no images, no full history
MODEL_DIR = '.'
MARKED_DIR = None
POLL_INTERVAL = 2
_iter_times = []

def _poller():
    global _iter_times
    prev_iter = -1
    while True:
        try:
            cache = _read_cache()
            cur_iter = cache.get('iter', 0)
            loss_history = cache.get('loss_history', [])
            anchor = _loss_chart_anchor
            if anchor and anchor[0] is loss_history:
                cur_iter, last_loss = anchor[1], anchor[2]
            else:
                last_loss = loss_history[-1] if loss_history else []
            now = time.time()

            # 阶段账本：看"生效参数"而不是"谁改了它"，所以哪个入口改的都能记准。
            # 参数没变时这里只更新 last_iter，不会切阶段。
            try:
                _stages.observe(cur_iter, cache.get('model_options') or {}, cache)
            except Exception:
                pass

            _iter_times.append((now, cur_iter))
            _iter_times = [(t, i) for t, i in _iter_times if now - t <= 60]
            speed = 0.0
            if len(_iter_times) >= 2:
                dt = _iter_times[-1][0] - _iter_times[0][0]
                di = _iter_times[-1][1] - _iter_times[0][1]
                if dt > 0 and di > 0:
                    speed = di / dt

            if cur_iter != prev_iter:
                prev_iter = cur_iter
                payload = json.dumps({
                    'iter': cur_iter,
                    'loss': last_loss,
                    'speed': round(speed, 3),
                    'ts': int(now),
                })
                _broadcast(payload)
        except Exception:
            pass
        time.sleep(POLL_INTERVAL)

# ── HTML：外置到 WebUI/trainer.html，运行时现读 ────────────────────────────
# 与 /ui-kit.css 同样的做法：改 HTML 后刷新浏览器即生效，不必重启训练进程。
_TRAINER_HTML = Path(__file__).resolve().parent / "trainer.html"
_HTML_CACHE = {"mtime": None, "text": ""}


def render_html() -> str:
    """读取 trainer.html；文件改动后自动重读（按 mtime 判断）。"""
    try:
        mtime = _TRAINER_HTML.stat().st_mtime
    except OSError as e:
        raise RuntimeError("trainer.html 缺失：" + str(_TRAINER_HTML)) from e
    if _HTML_CACHE["mtime"] != mtime:
        _HTML_CACHE["text"] = _TRAINER_HTML.read_text(encoding="utf-8")
        _HTML_CACHE["mtime"] = mtime
    return _HTML_CACHE["text"]


# ── 设计基座：运行时路由，不内联 ─────────────────────────────────────────────
# assets/ui-kit.css 是深变三端唯一的 token 与基元文件。
# 这里用 <link> + 运行时路由取代「import 时把 CSS 内联进 HTML」：
#   · 改 assets/ui-kit.css 只需刷新浏览器，不必重启训练进程
#   · 与 MergeStudio 的 GET /ui-kit.css 同一种做法
def _ui_kit_path():
    from pathlib import Path as _Path
    return _Path(__file__).resolve().parent.parent / "assets" / "ui-kit.css"


class Handler(BaseHTTPRequestHandler):

    def _read_raw_body(self, limit=65536):
        """读原始 body（交给 service_launcher 解析，避免二次消费 rfile）。"""
        try:
            length = int(self.headers.get('Content-Length', 0))
        except (TypeError, ValueError):
            return b''
        if not 0 <= length <= limit:
            return b''
        try:
            return self.rfile.read(length)
        except OSError:
            return b''

    def _read_json_body(self):
        """读取并解析 JSON body，返回 dict 或 None。"""
        try:
            content_len = int(self.headers.get('Content-Length', 0))
            raw = self.rfile.read(content_len)
            return json.loads(raw)
        except Exception:
            return None

    def _require_pwd(self, data):
        """检查 data['auth'] 是否匹配，不匹配时发 401。密码关闭时恒通过。"""
        if AUTH_DISABLED:
            return True
        if data and ((data.get('auth') or data.get('password') or '') == WEBUI_AUTH):
            return True
        self._send_json({'ok': False, 'error': '密码错误'}, 401)
        return False

    def _real_client_ip(self):
        # Check X-Forwarded-For first (reverse proxy / tunnel)
        forwarded = self.headers.get('X-Forwarded-For', '')
        if forwarded:
            ip = forwarded.split(',')[0].strip()
            if ip:
                return ip
        return self.client_address[0]

    def log_message(self, fmt, *args):
        try:
            # 只打印 4xx/5xx 错误请求，正常 2xx 静默
            is_error = args[1] if len(args) > 1 else None
            if is_error is not None and str(is_error)[0] in ('4', '5'):
                ip = self._real_client_ip()
                port = self.client_address[1]
                loc = _get_ip_location(ip)
                print(f'[WebUI] {ip}({port})({loc}){args[0] if args else fmt} [HTTP {is_error}]')
        except Exception:
            pass

    def _ok(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain')
        self.end_headers()
        self.wfile.write(b'ok')

    def _send_html(self, html_bytes):
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate')
        self.send_header('Content-Length', str(len(html_bytes)))
        self.end_headers()
        try:
            self.wfile.write(html_bytes)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, OSError):
            pass

    def _send_json(self, data, status=200):
        if status >= 400 and isinstance(data, dict) and 'error' in data:
            import traceback
            print(f'[Studio Error] status={status} {data["error"]}')
            traceback.print_exc()
        body = json.dumps(data, ensure_ascii=False, cls=_NumpyEncoder).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, OSError):
            pass

    # 预览右键“定位文件”：只允许当前预览里出现过的样本路径 + 素材白名单根
    _REVEAL_ROOTS = ('d:\\deepfake', 'f:\\dfl-pytorch', 'f:\\dfl', 'c:\\tools', 'c:\\src')

    def _reveal_allowed(self, path):
        lp = os.path.normcase(os.path.normpath(path))
        with _preview_paths_lock:
            if lp in _preview_paths:
                return True
        return any(lp.startswith(r) for r in self._REVEAL_ROOTS)

    def _handle_preview_landmarks(self, parsed):
        """预览图标记点：仅在预览路径白名单内可读，避免任意文件探测。

        标记点是**已经存在图片里**的，不重新推理：
          · PNG —— 私有块 dFLd
          · JPG —— APP15 段（0xEF）
        两者同一份 pickle 结构，纯字节解析，单张亚毫秒级。
        极少数历史图没有该段时才退到 FAN 现场检测，并缓存结果。
        """
        from urllib.parse import parse_qs as _pq
        qs = _pq(parsed.query or '')
        raw = (qs.get('f', [''])[0] or '').strip()
        if not raw:
            self._send_json({'ok': False, 'error': '缺少路径'}, 400)
            return
        lp = os.path.normcase(os.path.normpath(raw))
        with _preview_paths_lock:
            allowed = lp in _preview_paths
        if not allowed:
            self._send_json({'ok': False, 'error': '不在当前预览集合内'}, 403)
            return
        if not os.path.isfile(raw):
            self._send_json({'ok': False, 'error': '文件不存在'}, 404)
            return
        try:
            from tools import faceid_browser as _fb
        except Exception as e:
            self._send_json({'ok': False, 'error': 'landmark 模块不可用: ' + str(e)}, 500)
            return
        res = None
        source = 'embedded'
        try:
            res = _fb._read_dfld_landmarks(raw)
        except Exception:
            res = None
        if res is None:
            # 兜底：没有内嵌数据时才做 FAN 推理，结果进程内缓存
            source = 'fan'
            lk = lp
            with _lm_result_lock:
                cached = _lm_result_cache.get(lk, _lm_result_missing)
            if cached is _lm_result_missing:
                try:
                    res = _fb._fan_landmarks(raw)
                except Exception:
                    res = None
                with _lm_result_lock:
                    if len(_lm_result_cache) > 4096:
                        _lm_result_cache.clear()
                    _lm_result_cache[lk] = res
            else:
                res = cached
        if res is None:
            self._send_json({'ok': True, 'landmarks': [], 'w': 0, 'h': 0, 'source': 'none'})
            return
        pts, w, h = res[0], res[1], res[2]
        self._send_json({'ok': True, 'landmarks': pts, 'w': w, 'h': h, 'source': source})

    def _handle_reveal(self):
        """预览右键 → 在资源管理器里定位样本文件。"""
        data = self._read_json_body() or {}
        raw = str(data.get('path', '') or '').strip().strip('"')
        if not raw:
            self._send_json({'ok': False, 'error': '缺少路径'}, 400)
            return
        import subprocess
        p = os.path.normpath(raw)
        if not os.path.exists(p):
            self._send_json({'ok': False, 'error': '文件不存在（可能已移动或删除）', 'path': p}, 404)
            return
        if not self._reveal_allowed(p):
            self._send_json({'ok': False, 'error': '路径不在允许范围内', 'path': p}, 403)
            return
        try:
            if os.path.isfile(p):
                # /select 与路径必须在同一个参数里；含空格的整串 subprocess 会自动加引号
                subprocess.Popen(['explorer', '/select,' + p])
            else:
                subprocess.Popen(['explorer', p])
            self._send_json({'ok': True, 'path': p})
        except Exception as e:
            self._send_json({'ok': False, 'error': str(e)}, 500)

    def _preview_proxy(self):
        """预览样图的删除/撤销日志只有独立看板那边有一份（含 undo 栈），所以这里转发过去。

        独立看板没在跑就自己拉起一个（见 start_monitor），不要把这个内部依赖甩给用户。
        """
        host = self.headers.get('Host', '')
        if (host not in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')
                or self.headers.get('Origin', 'http://'+host) != 'http://'+host
                or self.headers.get('Sec-Fetch-Site') == 'cross-site'):
            self._send_json({'error': '仅允许本机同源请求'}, 403)
            return
        try:
            from urllib.request import Request, urlopen
            base = monitor_base()
            try:
                if not base:
                    raise OSError('登记表里没有独立看板')
                _monitor_identity(base)
            except (OSError, ValueError):
                # 独立看板没起来（或那个端口被别的服务占了）：自动拉起一次再试。
                # 删除样图只是顺带用独立看板的撤销日志，不该因为仪表盘没开就失败。
                started = start_monitor()
                if not started:
                    raise
                base = started
                _monitor_identity(base)
            body = None
            if self.command == 'POST':
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 65536:
                    raise ValueError('请求大小无效')
                body = self.rfile.read(size)
            request = Request(base+self.path, data=body, method=self.command,
                              headers={'Content-Type': 'application/json'})
            with urlopen(request, timeout=12) as response:
                self._send_json(json.load(response), response.status)
        except urllib.error.HTTPError as error:
            try:
                detail = json.loads(error.read())
            except ValueError:
                detail = {'error': '独立看板拒绝该操作'}
            self._send_json(detail, error.code)
        except (OSError, ValueError) as error:
            self._send_json({'error': '独立看板（预览撤销日志）没起来，自动启动也没成功：'+str(error)}, 503)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        routed = _launcher.http_route(path, 'GET', self.headers)
        if routed:
            return self._send_json(routed[1], routed[0])
        if path == '/api/preview/undo':
            self._preview_proxy()
            return

        # --- 训练监控器 API ---
        if path == '/export-dfm':
            self._send_json(_export_dfm_status())
            return
        if path == '/api/terminal':
            from WebUI.training_output import training_output
            data = training_output(self.server.server_port)
            # 本阶段练了多少 iter：跟终端摘要一起下发，前端不用另外再问一次
            try:
                data['stage'] = _stages.summary()
            except Exception:
                data['stage'] = {'status': 'pending'}
            self._send_json(data)
            return
        if path == '/api/stages':
            # 阶段账本全量（复盘/报告脚本用）；?model= 可选
            query = parse_qs(urlparse(self.path).query or '')
            self._send_json({'model': query.get('model', [None])[0],
                             'stages': _stages.stages(query.get('model', [None])[0])})
            return
        if path == '/api/runtime':
            from WebUI.monitor_protocol import embedded_runtime
            self._send_json(embedded_runtime())
            return
        if path in ('/monitor.css', '/monitor-ui.js'):
            fp = Path(__file__).resolve().parent.parent / 'assets' / path.lstrip('/')
            body = fp.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'text/css' if path.endswith('.css') else 'application/javascript')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)
            return
        if path == '/ui-kit.css':
            # 每次请求现读，改 CSS 后刷新即生效，不必重启训练进程
            try:
                body = _ui_kit_path().read_bytes()
            except OSError as e:
                self.send_response(500)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.end_headers()
                self.wfile.write(f'ui-kit.css 读取失败: {e}'.encode())
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/css; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-cache, must-revalidate')
            self.end_headers()
            self.wfile.write(body)
        elif path == '/app-shell.js':
            # 三端共用的侧边栏，只有一份源码（assets/app-shell.js）
            try:
                body = (Path(__file__).resolve().parent.parent / 'assets' / 'app-shell.js').read_bytes()
            except OSError as e:
                self.send_response(500)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.end_headers()
                self.wfile.write(f'app-shell.js 读取失败: {e}'.encode())
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/javascript; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-cache, must-revalidate')
            self.end_headers()
            self.wfile.write(body)
        elif path == '/app-shell.json':
            # 目录清单 + 各界面实际地址（侧边栏从这里拿 URL，不再写死端口）
            payload = dict(_shell_dirs())
            payload['links'] = _services.links()
            self._send_json(payload)
        elif path == '/events':
            self._sse()
        elif path == '/reveal-path':
            self._handle_reveal()
        elif path == '/api/preview-cache':
            with _mem_cache_lock:
                batches = list(_preview_batches_cache)
            self._send_json({'batches': batches})
        elif path == '/request-preview':
            query = parse_qs(parsed.query or '')
            try:
                count = max(1, min(8, int(query.get('batches', ['4'])[0])))
            except (ValueError, TypeError):
                count = 4
            request_id = query.get('request_id', [''])[0]
            if not request_id or len(request_id) > 96 or not all(c.isalnum() or c in '-_.' for c in request_id):
                import uuid
                request_id = uuid.uuid4().hex
            if not queue_preview_request(request_id, count):
                self._send_json({'error': '预览请求正在排队，请稍后重试'}, 409)
            else:
                self._send_json({'ok': True, 'request_id': request_id, 'batches': count})
        elif path == '/preview':
            # 保留一次性接口（兼容旧页面/脚本），但主通路已改成 SSE 推送，见 _push_preview()
            with _mem_cache_lock:
                raw = _mem_cache.pop('previews', {})
                lbl = _mem_cache.pop('preview_labels', {})
            if raw:
                _preview_requested.clear()
            previews = [{'name': n, 'data': base64.b64encode(d).decode()} for n, d in raw.items()]
            self._send_json({'previews': previews, 'labels': lbl})
        elif path == '/FaceID':
            # 人脸浏览器是独立进程（tools/faceid_browser.py），
            # monitor 只负责把侧边栏的入口转过去，不在本进程里内嵌。
            # 端口优先取登记表（相册可能被分到空闲端口），其次环境变量/默认值。
            target = _services.public_url('gallery') or (
                'http://127.0.0.1:' + os.environ.get('FACEID_PORT', '8104') + '/')
            self.send_response(302)
            self.send_header('Location', target.rstrip('/') + '/')
            self.end_headers()
        elif path == '/marks':
            items = load_marks()
            self._send_json({'items': items, 'count': len(items), 'file': str(_marks_file())})
        # --- FlitGame API ---
        elif _flit is not None and path == '/FlitGame/api/dirs':
            self._send_json(_flit.scan_aligned_dirs())
        elif _flit is not None and path == '/FlitGame/api/samples':
            params = parse_qs(parsed.query)
            dir_path = params.get('dir', [None])[0]
            if not dir_path:
                self._send_json({'samples': [], 'total': 0})
                return
            offset = int(params.get('offset', ['0'])[0])
            count = int(params.get('count', ['4'])[0])
            samples, total = _flit.list_samples(dir_path, offset, count)
            self._send_json({'samples': samples, 'total': total})
        elif _flit is not None and path == '/FlitGame/api/stats':
            params = parse_qs(parsed.query)
            dir_path = params.get('dir', [None])[0]
            if not dir_path:
                self._send_json({'total': 0})
                return
            total = _flit.count_files(dir_path)
            trash_dir = Path(dir_path).parent / (Path(dir_path).name + '_trash')
            trashed = _flit.count_files(str(trash_dir)) if trash_dir.exists() else 0
            self._send_json({'total': total, 'trashed': trashed})
        # --- Settings API ---
        elif path == '/current-model-options':
            with _mem_cache_lock:
                opts = _mem_cache.get('model_options', {})
            self._send_json(opts)
        elif path == '/current-settings':
            with _mem_cache_lock:
                src = _mem_cache.get('settings_src', {})
            # Return flat settings (same for both src/dst)
            self._send_json(src)
        # --- 模型发现 API ---
        elif path == '/api/models':
            self._send_json(_scan_models())
        elif path == '/api/preview-landmarks':
            self._handle_preview_landmarks(parsed)
        # --- 页面路由 ---
        elif path in ('/', '/Trainer'):
            self._send_html(render_html().encode())
        elif _flit is not None and path == '/FlitGame':
            self._send_html(_flit.HTML.encode())
        elif path == '/api/loss-series':
            from WebUI.loss_chart_data import history_payload, anchored_payload, save_events
            with _mem_cache_lock:
                history = _mem_cache.get('loss_history')
                anchor = _loss_chart_anchor
                key = str(Path(MODEL_DIR).absolute())
                payload = anchored_payload(*anchor, model_key=key) if anchor and anchor[0] is history \
                    else history_payload([], None, model_key=key, source='pending')
            payload['events'] = save_events(MODEL_DIR)
            self._send_json(payload)
        elif path == '/loss-history':
            with _mem_cache_lock:
                history = _mem_cache.get('loss_history')
            # 缓存里可能是 None（旧预览接口在缺字段时会写进去）：别让切片把请求打成 500
            self._send_json(history[-1000:] if isinstance(history, list) else [])
        elif _settings_mod is not None and path == '/Settings':
            self._send_html(_settings_mod.HTML.encode())
        # --- SampleViz API ---
        elif _viz_mod is not None and path == '/SampleViz/api/dirs':
            self._send_json(_viz_mod.scan_aligned_dirs())
        elif _viz_mod is not None and path == '/SampleViz/api/data':
            params = parse_qs(parsed.query)
            dir_path = params.get('dir', [None])[0]
            if not dir_path:
                self._send_json({'error': 'missing dir'})
                return
            data = _viz_mod.get_angle_data(dir_path)
            self._send_json(data)
        elif _viz_mod is not None and path == '/SampleViz/api/progress':
            self._send_json(_viz_mod.get_progress())
        elif _viz_mod is not None and path == '/SampleViz':
            self._send_html(_viz_mod.HTML.encode())
        elif _merger_mod is not None and path in ('/MergerStudio', '/merger-studio'):
            self._send_html(_merger_mod.HTML.encode())
        elif _studio_be is not None and path == '/studio/models':
            import os as _os2
            model_dir = _os2.path.join(MODEL_DIR) if MODEL_DIR else '.'
            dfm_files = []
            if _os2.path.isdir(model_dir):
                for f in sorted(_os2.listdir(model_dir)):
                    if f.endswith('.dfm'):
                        fp = _os2.path.join(model_dir, f)
                        dfm_files.append({'name': f, 'size': _os2.path.getsize(fp)})
            self._send_json(dfm_files)
        elif _studio_be is not None and path == '/studio/frame':
            params = parse_qs(parsed.query)
            sid = params.get('sid', [None])[0]
            t = params.get('t', [None])[0]
            if not sid or t is None:
                self._send_json({'error': 'missing sid or t'}, 400)
                return
            try:
                jpg = _studio_be.extract_frame(sid, float(t))
                if jpg:
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/jpeg')
                    self.send_header('Content-Length', str(len(jpg)))
                    self.send_header('Cache-Control', 'public, max-age=3600')
                    self.end_headers()
                    self.wfile.write(jpg)
                else:
                    self._send_json({'error': 'extraction failed'}, 500)
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)
        elif _studio_be is not None and path == '/studio/stream':
            params = parse_qs(parsed.query)
            sid = params.get('sid', [None])[0]
            t = params.get('t', ['0'])[0]
            if not sid:
                self._send_json({'error': 'missing sid'}, 400)
                return
            proc = _studio_be.start_stream(sid, float(t))
            if not proc:
                self._send_json({'error': 'stream start failed'}, 500)
                return
            try:
                self.send_response(200)
                self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=ffmpeg')
                self.send_header('Cache-Control', 'no-cache')
                self.end_headers()
                while True:
                    chunk = proc.stdout.read(4096)
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except Exception:
                        break
            except Exception:
                pass
            finally:
                _studio_be.stop_stream(sid)
        elif _studio_be is not None and path == '/studio/duration':
            params = parse_qs(parsed.query)
            sid = params.get('sid', [None])[0]
            if not sid:
                self._send_json({'error': 'missing sid'}, 400)
                return
            dur = _studio_be.probe_duration(sid)
            self._send_json({'duration': dur})
        elif _studio_be is not None and path == '/studio/thumbs':
            params = parse_qs(parsed.query)
            sid = params.get('sid', [None])[0]
            n_str = params.get('n', [None])[0]
            w_str = params.get('w', [None])[0]
            h_str = params.get('h', [None])[0]
            if not sid or n_str is None or w_str is None or h_str is None:
                self._send_json({'error': 'missing sid, n, w, or h'}, 400)
                return
            try:
                n, w, h = int(n_str), int(w_str), int(h_str)
                if n < 1 or n > 200:
                    self._send_json({'error': 'n out of range (1-200)'}, 400)
                    return
                jpg = _studio_be.extract_thumbstrip(sid, n, w, h)
                if jpg:
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/jpeg')
                    self.send_header('Content-Length', str(len(jpg)))
                    self.send_header('Cache-Control', 'public, max-age=3600')
                    self.end_headers()
                    self.wfile.write(jpg)
                else:
                    self._send_json({'error': 'strip extraction failed'}, 500)
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)
        elif _studio_be is not None and path == '/studio/thumbs-pregen':
            params = parse_qs(parsed.query)
            sid = params.get('sid', [None])[0]
            w_str = params.get('w', [None])[0]
            h_str = params.get('h', [None])[0]
            if not sid or w_str is None or h_str is None:
                self._send_json({'error': 'missing sid, w, or h'}, 400)
                return
            try:
                w, h = int(w_str), int(h_str)
                jpg = _studio_be.get_pregen_strip(sid, w, h)
                if jpg:
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/jpeg')
                    self.send_header('Content-Length', str(len(jpg)))
                    self.send_header('Cache-Control', 'public, max-age=3600')
                    self.end_headers()
                    self.wfile.write(jpg)
                else:
                    self._send_json({'error': 'pregen strip failed'}, 500)
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)
        elif _studio_be is not None and path == '/studio/settings':
            self._send_json(_studio_be.get_settings())
        elif _merger_mod is not None and path == '/merger-studio/logo':
            import os as _os
            logo_path = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), 'ui', 'img', 'logo_new.png')
            try:
                with open(logo_path, 'rb') as _f:
                    data = _f.read()
                self.send_response(200)
                self.send_header('Content-Type', 'image/png')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception:
                self.send_response(404)
                self.end_headers()
        elif _studio_be is not None and path == '/studio/cache-list':
            self._send_json(_studio_be.list_cache())

        elif _studio_be is not None and path == '/studio/batch-export-status-v2':
            params = parse_qs(parsed.query)
            task_id = params.get('task_id', [None])[0]
            if not task_id:
                self._send_json({'error': 'missing task_id'}, 400)
                return
            self._send_json(_studio_be.get_batch_status(task_id))

        elif _studio_be is not None and path == '/studio/frames-strip':
            params = parse_qs(parsed.query)
            ck = params.get('cache_key', [None])[0]
            st = params.get('start', ['0'])[0]
            ct = params.get('count', ['10'])[0]
            w = params.get('w', ['160'])[0]
            h = params.get('h', ['90'])[0]
            if not ck:
                self._send_json({'error': 'missing cache_key'}, 400)
                return
            try:
                data = _studio_be.get_frames_strip(ck, int(st), int(ct), int(w), int(h))
                if data:
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/jpeg')
                    self.send_header('Content-Length', str(len(data)))
                    self.send_header('Cache-Control', 'public, max-age=3600')
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self._send_json({'error': 'no frames found'}, 404)
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)
        else:
            self._send_html(render_html().encode())

    def do_POST(self):
        path = urlparse(self.path).path
        if path.startswith('/api/ui-'):
            routed = _launcher.http_route(path, 'POST', self.headers, self._read_raw_body())
            if routed:
                return self._send_json(routed[1], routed[0])
        if path in ('/api/preview/trash', '/api/preview/undo'):
            self._preview_proxy()
            return
        if path == '/reveal-path':
            self._handle_reveal()
            return
        if _flit is not None and path == '/FlitGame/api/trash':
            try:
                data = self._read_json_body()
                if not self._require_pwd(data):
                    return
                moved = _flit.move_to_trash(data.get('paths', []))
                self._send_json({'moved': moved})
            except Exception as e:
                self._send_json({'error': str(e)}, 400)
        elif path == '/check-auth':
            try:
                data = self._read_json_body() or {}
                if AUTH_DISABLED:
                    ok = True
                else:
                    ok = (data.get('auth') or data.get('password') or '') == WEBUI_AUTH
                self._send_json({'ok': ok})
            except Exception as e:
                self._send_json({'ok': False, 'error': str(e)}, 400)
        elif path == '/unmark-samples':
            try:
                data = self._read_json_body() or {}
                drop = set()
                for raw in (data.get('paths') or []):
                    try:
                        drop.add(os.path.normcase(os.path.normpath(str(raw))))
                    except Exception:
                        pass
                items = load_marks()
                keep = [i for i in items
                        if os.path.normcase(os.path.normpath(str(i.get('path')))) not in drop]
                removed = len(items) - len(keep)
                save_marks(keep)
                self._send_json({'ok': True, 'removed': removed, 'total': len(keep)})
            except Exception as ex:
                self._send_json({'ok': False, 'error': str(ex)}, 500)
        elif path == '/mark-samples':
            try:
                data = self._read_json_body() or {}
                paths = data.get('paths') or []
                it = int(data.get('iter') or 0)
                items = load_marks()
                known = set()
                for i in items:
                    try:
                        known.add(os.path.normcase(os.path.normpath(str(i.get('path')))))
                    except Exception:
                        pass
                added = 0
                now = time.strftime('%Y-%m-%d %H:%M:%S')
                for raw in paths:
                    pth = str(raw or '')
                    if not pth:
                        continue
                    try:
                        key = os.path.normcase(os.path.normpath(pth))
                    except Exception:
                        continue
                    if key in known:
                        continue
                    known.add(key)
                    items.append({'path': pth, 'iter': it, 'at': now})
                    added += 1
                out = save_marks(items)
                self._send_json({'ok': True, 'added': added, 'total': len(items), 'file': str(out)})
            except Exception as ex:
                self._send_json({'ok': False, 'error': str(ex)}, 500)
        elif _studio_be is not None and path == '/studio/upload':
            try:
                content_len = int(self.headers.get('Content-Length', 0))
                raw = self.rfile.read(content_len)
                from urllib.parse import unquote
                filename = unquote(self.headers.get('X-Filename', 'video.mp4'))
                sid = _studio_be.upload_video(raw, filename)
                dur = _studio_be.probe_duration(sid)
                self._send_json({'sid': sid, 'filename': filename, 'duration': dur})
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)
        elif _studio_be is not None and path == '/studio/load-model':
            try:
                data = self._read_json_body() or {}
                model_dir = MODEL_DIR or '.'
                dfm_name = data.get('name', '')
                if not dfm_name:
                    self._send_json({'error': 'missing model name'}, 400)
                    return
                dfm_path = os.path.join(model_dir, dfm_name)
                if not os.path.exists(dfm_path):
                    self._send_json({'error': 'model file not found'}, 400)
                    return
                info = _studio_be.load_model(dfm_path)
                self._send_json(info)
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)
        elif _studio_be is not None and path == '/studio/settings':
            try:
                data = self._read_json_body() or {}
                result = _studio_be.update_settings(data)
                self._send_json(result)
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif _studio_be is not None and path == '/studio/batch-export':
            try:
                data = self._read_json_body() or {}
                sid = data.get('sid', '')
                if not sid:
                    self._send_json({'error': 'missing sid'}, 400)
                    return
                model_info = _studio_be.get_loaded_model()
                if not model_info.get('loaded'):
                    self._send_json({'error': 'no model loaded'}, 400)
                    return
                settings = _studio_be.get_settings()
                task_id = _studio_be.start_batch_export(
                    sid, model_info['path'],
                    data.get('output_dir', ''),
                    float(data.get('start_sec', 0)),
                    float(data.get('end_sec', 0)),
                    settings
                )
                self._send_json({'task_id': task_id})
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif _studio_be is not None and path == '/studio/batch-export-status':
            params = parse_qs(urlparse(self.path).query)
            task_id = params.get('task_id', [None])[0]
            if not task_id:
                self._send_json({'error': 'missing task_id'}, 400)
                return
            self._send_json(_studio_be.get_batch_status(task_id))

        elif _studio_be is not None and path == '/studio/cancel-batch-export':
            try:
                data = self._read_json_body() or {}
                task_id = data.get('task_id', '')
                if not task_id:
                    self._send_json({'error': 'missing task_id'}, 400)
                    return
                _studio_be.cancel_batch_export(task_id)
                self._send_json({'status': 'cancelled'})
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif _studio_be is not None and path == '/studio/batch-export-v2':
            try:
                data = self._read_json_body() or {}
                sid = data.get('sid', '')
                if not sid:
                    self._send_json({'error': 'missing sid'}, 400)
                    return
                start_sec = float(data.get('start_sec', 0))
                end_sec = float(data.get('end_sec', 0))
                settings = data.get('settings', None)
                need_pause = data.get('need_pause_for_filter', False)
                options = {
                    'start_sec': start_sec,
                    'end_sec': end_sec,
                    'output_dir': data.get('output_dir', ''),
                    'format': data.get('output_format', 'jpg'),
                    'jpeg_quality': int(data.get('jpeg_quality', 95)),
                    'settings': settings,
                    'need_pause_for_filter': need_pause,
                }
                task_id = _studio_be.start_export_v2(sid, options)
                self._send_json({'task_id': task_id})
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif _studio_be is not None and path == '/studio/cancel-batch-export-v2':
            try:
                data = self._read_json_body() or {}
                task_id = data.get('task_id', '')
                if not task_id:
                    self._send_json({'error': 'missing task_id'}, 400)
                    return
                _studio_be.cancel_batch_export(task_id)
                self._send_json({'status': 'cancelled'})
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif path == '/studio/cluster-faces':
            try:
                data = self._read_json_body() or {}
                aligned_dir = data.get('aligned_dir', '')
                if not aligned_dir:
                    self._send_json({'error': 'missing aligned_dir'}, 400)
                    return
                eps = float(data.get('eps', 0.5))
                min_samples = int(data.get('min_samples', 3))
                from FacesetProcessor.Filter import FaceIDFilter
                f = FaceIDFilter(Path(aligned_dir))
                result = f.filter_by_face_id(eps, min_samples)
                if isinstance(result, dict):
                    self._send_json({'clustered': result.get('clustered', True), 'groups': result.get('groups', 0)})
                elif isinstance(result, bool):
                    self._send_json({'clustered': result, 'groups': 0})
                else:
                    self._send_json({'clustered': True, 'groups': int(result)})
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif path == '/studio/merge-aligned':
            try:
                data = self._read_json_body() or {}
                aligned_dir = data.get('aligned_dir', '')
                if not aligned_dir:
                    self._send_json({'error': 'missing aligned_dir'}, 400)
                    return
                from FacesetProcessor.Filter import FaceIDFilter
                f = FaceIDFilter(Path(aligned_dir))
                f.merge_subfolders_to_aligned()
                self._send_json({'merged': True})
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif _studio_be is not None and path == '/studio/open-directory':
            try:
                data = self._read_json_body() or {}
                dir_path = data.get('path', '')
                if not dir_path:
                    self._send_json({'error': 'missing path'}, 400)
                    return
                _studio_be.open_directory(dir_path)
                self._send_json({'opened': True})
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif _studio_be is not None and path == '/studio/continue-batch-export':
            try:
                data = self._read_json_body() or {}
                task_id = data.get('task_id', '')
                if not task_id:
                    self._send_json({'error': 'missing task_id'}, 400)
                    return
                from WebUI.studio_backend import _batch_tasks, _batch_lock
                with _batch_lock:
                    task = _batch_tasks.get(task_id)
                if not task:
                    self._send_json({'error': 'task not found'}, 404)
                    return
                task._resume_event.set()
                self._send_json({'continued': True, 'task_id': task_id})
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif _studio_be is not None and path == '/studio/extract-cache':
            try:
                data = self._read_json_body() or {}
                sid = data.get('sid', '')
                if not sid:
                    self._send_json({'error': 'missing sid'}, 400)
                    return
                cache_info = _studio_be.check_cache(sid)
                if cache_info['hit']:
                    self._send_json({'status': 'cached', 'cache_dir': cache_info['cache_dir']})
                    return
                video_path = _studio_be.get_video_path(sid)
                if not video_path:
                    self._send_json({'error': 'no video loaded'}, 400)
                    return
                cache_key = _studio_be.get_cache_key_for_sid(sid)
                if not cache_key:
                    self._send_json({'error': 'cache key generation failed'}, 400)
                    return
                cache_dir = os.path.join(_ws_dir, 'studio_cache', cache_key)
                _studio_be.extract_thumb_cache(sid, cache_dir)
                self._send_json({'status': 'done', 'cache_dir': cache_dir})
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)
        elif _studio_be is not None and path == '/studio/export-frame':
            try:
                data = self._read_json_body() or {}
                sid = data.get('sid', '')
                time_sec = float(data.get('time_sec', 0))
                if not sid:
                    self._send_json({'error': 'missing sid'}, 400)
                    return
                jpg_bytes = _studio_be.export_frame(sid, time_sec)
                self.send_response(200)
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('Content-Length', str(len(jpg_bytes)))
                self.send_header('Content-Disposition', 'attachment; filename="frame.jpg"')
                self.end_headers()
                self.wfile.write(jpg_bytes)
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif _studio_be is not None and path == '/studio/analyze-frame':
            try:
                data = self._read_json_body() or {}
                sid = data.get('sid', '')
                if not sid:
                    self._send_json({'error': 'missing sid'}, 400)
                    return
                model_info = _studio_be.get_loaded_model()
                if not model_info.get('loaded'):
                    self._send_json({'error': 'no model loaded'}, 400)
                    return
                settings = _studio_be.get_settings()
                settings['time_sec'] = data.get('time_sec', 0)
                result = _studio_be.analyze_frame(sid, model_info['path'], settings)
                self._send_json(result)
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif _studio_be is not None and path == '/studio/recomposite':
            try:
                data = self._read_json_body() or {}
                sid = data.get('sid', '')
                if not sid:
                    self._send_json({'error': 'missing sid'}, 400)
                    return
                model_info = _studio_be.get_loaded_model()
                if not model_info.get('loaded'):
                    self._send_json({'error': 'no model loaded'}, 400)
                    return
                settings = data.get('settings', None)
                if not settings:
                    settings = _studio_be.get_settings()
                settings['time_sec'] = data.get('time_sec', 0)
                result = _studio_be.recomposite(sid, model_info['path'], settings)
                self._send_json(result)
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)

        elif path == '/request-save':
            data = self._read_json_body()
            if not self._require_pwd(data):
                return
            _save_requested.set()
            self._ok()
        elif path == '/export-dfm':
            try:
                self._read_json_body()
                self._send_json(_export_dfm_start())
            except Exception as e:
                self._send_json({'ok': False, 'error': str(e)}, 400)
        elif path == '/request-quit':
            data = self._read_json_body()
            if not self._require_pwd(data):
                return
            _save_requested.set()
            _close_requested.set()
            self._ok()
        elif path == '/update-model-options':
            try:
                data = self._read_json_body()
                if not self._require_pwd(data):
                    return
                data.pop('auth', None)
                print(f'[WebUI-Trace] /update-model-options 收到: {data}')
                global _model_pending
                with _model_lock:
                    _model_pending = data
                self._send_json({'ok': True})
            except Exception as e:
                print(f'[WebUI-Trace] /update-model-options 错误: {e}')
                self._send_json({'ok': False, 'error': str(e)}, 400)
        elif path == '/update-settings':
            try:
                data = self._read_json_body()
                if not self._require_pwd(data):
                    return
                data.pop('auth', None)
                # Apply same settings to both SRC and DST generators
                payload = {'src': data, 'dst': data}
                global _settings_pending
                with _settings_lock:
                    _settings_pending = payload
                self._send_json({'ok': True})
            except Exception as e:
                self._send_json({'ok': False, 'error': str(e)}, 400)
        elif _studio_be is not None and path == '/studio/cache-delete':
            try:
                data = self._read_json_body() or {}
                key = data.get('key', '')
                if not key:
                    self._send_json({'error': 'missing key'}, 400)
                    return
                ok = _studio_be.delete_cache(key)
                self._send_json({'deleted': ok})
            except Exception as ex:
                self._send_json({'error': str(ex)}, 500)
        else:
            self._send_json({'error': 'not found'}, 404)

    def _sse(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        ip = self._real_client_ip()
        port = self.client_address[1]
        loc = _get_ip_location(ip)
        print(f'[WebUI]{ip}({port})({loc})connected')
        with _lock:
            if _last_payload:
                try:
                    self.wfile.write(_last_payload)
                    self.wfile.flush()
                except Exception:
                    return
            _clients.append(self.wfile)
        try:
            while True:
                time.sleep(15)
                self.wfile.write(b': ping\n\n')
                self.wfile.flush()
        except Exception:
            pass
        finally:
            with _lock:
                if self.wfile in _clients:
                    _clients.remove(self.wfile)
            print(f'[WebUI]{ip}({port})({loc})disconnected')


# 常驻引用：防止 ThreadingHTTPServer 被 GC（3被回收就意味着 6789 不再监听）
_WEBUI_SERVER = None


def start_webui_server(port=8080, model_dir='.', poll_interval=2, auth=None, host='127.0.0.1'):
    """在后台线程中启动 WebUI HTTP 服务器并立即返回。

    Args:
        port: HTTP 监听端口 (默认 8080)。
        model_dir: 模型保存目录路径（saved_models_path），用于扫描已有模型实例。
        poll_interval: SSE 轮询间隔秒数 (默认 2)。
        auth: WebUI 访问和保存/退出密码。None 时使用环境变量 DFL_WEBUI_PASSWORD（未设置则为空）。
        host: 监听地址 (默认 127.0.0.1，仅本地访问)。
    Returns:
        ThreadingHTTPServer 实例 (调用方可在退出时 shutdown())。
    """
    global MODEL_DIR, POLL_INTERVAL, WEBUI_AUTH, MARKED_DIR
    if auth is not None:
        WEBUI_AUTH = auth
    # Normalize to absolute path
    MODEL_DIR = str(Path(model_dir).resolve())
    try:
        MARKED_DIR = Path(os.path.abspath(model_dir)).parent / 'marked'
    except Exception:
        MARKED_DIR = Path(os.getcwd()) / 'marked'
    POLL_INTERVAL = poll_interval

    # 自动推导 workspace：model_dir 的父目录即 workspace。
    # 注意必须用 abspath 而不是 resolve()：workspace/model 常常是指向别处的
    # 目录联接（junction），resolve() 会把它跟到真实位置，导致 workspace 变成
    # 模型库的父目录（那里没有 data_src/aligned），FlitGame 就扫不到样本目录。
    _workspace = str(Path(os.path.abspath(model_dir)).parent)
    if _flit is not None:
        _flit.WORKSPACE = _workspace
    if _viz_mod is not None:
        _viz_mod.WORKSPACE = _workspace
    # 阶段账本写在 workspace 根（和 train_log.jsonl 并排），不写进模型目录
    try:
        _stages.configure(_workspace)
    except Exception:
        pass

    threading.Thread(target=_poller, daemon=True).start()

    print(f'\n[WebUI] http://127.0.0.1:{port}')

    global _WEBUI_SERVER
    server = ThreadingHTTPServer((host, port), Handler)
    # 训练进程内嵌的看板也登记：侧边栏「看板」才知道当前训练在哪个端口
    try:
        _services.record('trainer', server.server_port, os.getpid(), source='trainer')
    except Exception:
        pass
    # 必须留一个模块级引用：Thread.run() 结束时会 del self._target，
    # 若 server 只被线程目标引用，就会被 GC 回收 → 监听套接字被关掉，
    # 而训练还在跑（实测遇到过：6789 没了 LISTENING，看板永远连不上）。
    _WEBUI_SERVER = server

    def _serve_forever():
        global _WEBUI_SERVER
        current = server
        while True:
            try:
                current.serve_forever(poll_interval=1.0)
                reason = 'serve_forever 返回'
            except Exception as exc:      # 监听套接字异常：不能让看板静默失联
                reason = f'serve_forever 异常 {type(exc).__name__}: {exc}'
            # 走到这里说明**这个** server 的监听套接字已经不能用了（被 shutdown / 关闭 /
            # 被 GC 关掉 / 异常打断）。以前这里只是再调一次同一个 current.serve_forever()：
            # 那个对象的 socket 已经关了，等于什么都没重建 —— 现象就是 2026-10-26 实测到的
            # "训练进程还活着、netstat 里 6789 没有 LISTEN、看板永久连不上"。
            # 现在真的重新 bind 一个 ThreadingHTTPServer 顶上，并换掉模块级引用。
            print(f'[WebUI] {reason}，重建监听…', flush=True)
            try:
                current.server_close()
            except Exception:
                pass
            current = None
            for attempt in range(120):        # 端口要被旧 socket 释放：最多重试 2 分钟
                time.sleep(1.0)
                try:
                    current = ThreadingHTTPServer((host, port), Handler)
                    break
                except OSError as exc:
                    if attempt % 10 == 0:
                        print(f'[WebUI] 重建监听失败（第 {attempt+1} 次）: {exc}', flush=True)
            if current is None:
                print('[WebUI] 放弃重建监听：端口一直被占用', flush=True)
                return
            _WEBUI_SERVER = current
            try:
                _services.record('trainer', current.server_port, os.getpid(), source='trainer')
            except Exception:
                pass
            print(f'[WebUI] 监听已重建：http://{host}:{current.server_port}', flush=True)

    threading.Thread(target=_serve_forever, daemon=True).start()
    return server


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--model-dir', default='.')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--interval', type=int, default=2)
    parser.add_argument('--host', default='127.0.0.1', help='监听地址 (默认 127.0.0.1)')
    args = parser.parse_args()

    server = start_webui_server(host=args.host, port=args.port, model_dir=args.model_dir, poll_interval=args.interval)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()
