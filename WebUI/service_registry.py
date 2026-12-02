"""本机自建界面"现在到底监听在哪"的唯一记录点。

端口是运行时事实，不是约定：默认端口空着就用默认的（书签、旧脚本都还能用），
被占了就换一个系统分配的空闲端口，并由启动它的那一方登记在这里。页面之间互相
跳转读这里，而不是把 6789/8000/8002/8104 写死在 HTML 里。

读取永远不抛异常：文件缺失/损坏/条目过期都只是"没有记录"，调用方退回默认端口。
"""
from __future__ import annotations

import contextlib
import errno
import json
import os
import socket
import threading
import time

from pathlib import Path

from WebUI import lan_access

ROOT = Path(__file__).resolve().parents[1]

# 稳定默认端口：能占住就用它（书签/旧命令/老文档不用改）
DEFAULT_PORTS = {
    'gateway': 8080,
    'center': 6780,
    'trainer': 6789,
    'monitor': 6791,
    'merge': 8002,
    'mask': 8000,
    'gallery': 8104,
}

SERVICE_PATHS = {
    'gateway': '/',
    'center': '/',
    'trainer': '/Trainer',
    'monitor': '/Trainer',
    'merge': '/',
    'mask': '/',
    'gallery': '/',
}

# 单端口入口用主机名分流；这些键在网关开着时对外用 <key>.localhost:<网关端口>
GATEWAY_HOSTS = ('center', 'trainer', 'monitor', 'merge', 'mask', 'gallery')

_LOCK = threading.RLock()
_FILE = 'registry.json'


def registry_path() -> Path:
    return ROOT / 'logs' / 'ui-services' / _FILE


def _path(path) -> Path:
    return Path(path) if path else registry_path()


def url_for(key: str, port: int) -> str:
    return f'http://127.0.0.1:{int(port)}{SERVICE_PATHS.get(key, "/")}'


def port_open(port, timeout=0.15) -> bool:
    try:
        with socket.create_connection(('127.0.0.1', int(port)), timeout=timeout):
            return True
    except (OSError, ValueError, TypeError):
        return False


def free_port() -> int:
    """拿一个当前空闲的 loopback 端口（绑 0 让系统挑，再立刻释放）。

    释放到子进程真正 bind 之间有极小的竞争窗口，实际影响仅限于"再挑一次"。
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(('127.0.0.1', 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def _pid_alive(pid) -> bool:
    if not pid:
        return True                     # 没登记 pid 的条目只按端口判断
    try:
        import psutil
        return psutil.pid_exists(int(pid))
    except Exception:
        return True                     # 判断不了就不要误删


def _read_raw(path=None) -> dict:
    try:
        data = json.loads(_path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _clean(entry) -> dict | None:
    if not isinstance(entry, dict):
        return None
    try:
        port = int(entry.get('port', 0))
    except (TypeError, ValueError):
        return None
    if not 0 < port < 65536:
        return None
    if not _pid_alive(entry.get('pid')):
        return None
    return {
        'port': port,
        'url': entry.get('url') or '',
        'pid': entry.get('pid'),
        'source': entry.get('source', ''),
        'started_at': entry.get('started_at', 0),
        # 端口是否应答。进程活着但端口死了是真实状态（看板监听被 GC 就会这样），
        # 把整条登记抹掉只会让界面说“没有在运行”，与事实相反。
        'port_ok': port_open(port),
    }


def read(path=None, require_port: bool = True) -> dict:
    """返回“现在还活着”的条目。

    require_port=True（默认）：端口不应答就不返回 —— 调用方要发请求，
    不能拿一个死端口去连。
    require_port=False：只要 pid 还在就返回，并带 `port_ok` 标记 —— 用于界面/网关
    描述“进程在跑、但看板端口没响应”这种真实状态。
    """
    out = {}
    for key, entry in _read_raw(path).items():
        cleaned = _clean(entry)
        if not cleaned:
            continue
        if require_port and not cleaned.get('port_ok'):
            continue
        out[str(key)] = cleaned
    return out


@contextlib.contextmanager
def exclusive_file_lock(path, deadline):
    """Lock a stable file while one process updates shared service state."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        if os.name == 'nt':
            import msvcrt
            def lock():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            def unlock():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            def lock():
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            def unlock():
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

        while True:
            try:
                lock()
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError from error
                time.sleep(0.1)
        try:
            yield
        finally:
            unlock()


def record(key: str, port, pid=None, source: str = '', path=None) -> None:
    port = int(port)
    path = _path(path)
    try:
        with _LOCK, exclusive_file_lock(path.with_suffix('.lock'), time.monotonic() + 5):
            data = _read_raw(path)
            data[str(key)] = {
                'port': port,
                'url': url_for(key, port),
                'pid': int(pid) if pid else None,
                'source': source,
                'started_at': time.time(),
            }
            _write(data, path)
    except OSError:
        pass


def forget(key: str, path=None, *, owner_pid=None) -> None:
    path = _path(path)
    try:
        with _LOCK, exclusive_file_lock(path.with_suffix('.lock'), time.monotonic() + 5):
            data = _read_raw(path)
            if owner_pid is not None and (data.get(str(key)) or {}).get('pid') != owner_pid:
                return
            if data.pop(str(key), None) is not None:
                _write(data, path)
    except OSError:
        pass


def _write(data: dict, path=None) -> None:
    path = _path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f'.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
        os.replace(tmp, path)
    except OSError:
        pass                            # 登记表写不进去就不能启动服务？不值得，静默降级


def lookup(key: str, path=None) -> str:
    """某个界面当前的地址；没有活着的记录就退回默认端口（且默认端口确实开着）。"""
    entry = read(path).get(str(key))
    if entry:
        return entry['url'] or url_for(key, entry['port'])
    port = DEFAULT_PORTS.get(key)
    if port and port_open(port):
        return url_for(key, port)
    return ''


def links(path=None) -> dict:
    """给页面侧边栏用：key -> 地址（没在跑的就是空串）。

    单端口入口（WebUI/gateway.py）开着时，对外一律给 `<key>.localhost:<网关端口>/`：
    用户只需要记住一个地址，端口细节完全藏起来。

    开了局域网（`DFL_UI_LAN=1`）就不一样了：别的设备解析不了 `*.localhost`，
    所以这里改成 `http://<本机IP>:<各自端口>/`——各界面直连端口，网关只当入口页。
    """
    current = read(path)
    gateway = current.get('gateway')
    if lan_access.enabled():
        out = {}
        for key in DEFAULT_PORTS:
            if key == 'gateway':
                entry = current.get('gateway') or {}
                out[key] = f'http://{lan_access.lan_ip()}:{entry["port"]}/' if entry.get('port') else ''
                continue
            entry = current.get(key) or {}
            port = entry.get('port') or DEFAULT_PORTS.get(key)
            alive = bool(entry) or bool(port and port_open(port))
            out[key] = (f'http://{lan_access.lan_ip()}:{port}{SERVICE_PATHS.get(key, "/")}'
                        if alive else '')
        return out
    if gateway:
        port = gateway['port']
        return {key: (f'http://{key}.localhost:{port}/' if key in GATEWAY_HOSTS else '')
                for key in DEFAULT_PORTS}
    return {key: lookup(key, path) for key in DEFAULT_PORTS}


def public_url(key: str, path=None) -> str:
    """某个界面"人应该看到的地址"：局域网直连端口；网关开着走主机名；否则退回直连。"""
    if lan_access.enabled():
        entry = read(path).get(str(key)) or {}
        port = entry.get('port') or DEFAULT_PORTS.get(key)
        return f'http://{lan_access.lan_ip()}:{port}{SERVICE_PATHS.get(key, "/")}' if port else ''
    current = read(path)
    gateway = current.get('gateway')
    if gateway and key in GATEWAY_HOSTS:
        return f'http://{key}.localhost:{gateway["port"]}/'
    return lookup(key, path)


def choose_port(key: str, probe=None) -> int:
    """启动前的端口决策：默认端口空着就沿用，否则换系统分配的空闲端口。

    probe 可注入（控制中心用它自己的 port_open，便于测试替换）。
    """
    probe = probe or port_open
    preferred = DEFAULT_PORTS.get(key)
    if preferred and not probe(preferred):
        return preferred
    return free_port()
