"""把单端口入口从当前终端脱离出去：双击后无窗口常驻，重复双击只打开已有页面。

和 WebUI/launch_center.py 一个套路：pythonw + DETACHED_PROCESS，就绪判定看
/api/health 的身份（不是随便一个 200），失败指到 logs/ui-services/gateway.log。
"""
import argparse
import os
import subprocess
import time
import webbrowser

from pathlib import Path

from WebUI.monitor_server import fetch_json

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 8080


def running(address):
    try:
        return fetch_json(address, '/api/health', timeout=.5).get('service_id') == 'dfl-gateway'
    except (OSError, ValueError):
        return False


def note(message):
    """pythonw 没有控制台：出错必须落到日志，否则就是"点了没反应"。"""
    try:
        log_dir = ROOT / 'logs' / 'ui-services'
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / 'gateway.log').open('a', encoding='utf-8') as stream:
            stream.write(f'[launch {time.strftime("%Y-%m-%d %H:%M:%S")}] {message}\n')
    except OSError:
        pass


def launch(port=DEFAULT_PORT, open_browser=False):
    address = f'http://127.0.0.1:{port}'
    if not running(address):
        log_dir = ROOT / 'logs' / 'ui-services'
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / 'gateway.log').open('ab') as stream:
            flags = (getattr(subprocess, 'DETACHED_PROCESS', 0) |
                     getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0))
            process = subprocess.Popen(
                [str(ROOT / 'python' / 'pythonw.exe'), '-B', '-m', 'WebUI.gateway', '--port', str(port)],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
                close_fds=True, creationflags=flags, start_new_session=os.name != 'nt')
        deadline = time.monotonic() + 15
        while not running(address):
            if process.poll() is not None or time.monotonic() >= deadline:
                note(f'启动失败（端口 {port} 可能被占用）；详见 logs/ui-services/gateway.log')
                raise RuntimeError('单端口入口没起来，详情见 logs/ui-services/gateway.log')
            time.sleep(.2)
    if open_browser:
        webbrowser.open(address)
    return address


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    try:
        print(launch(args.port, args.open))
    except (OSError, RuntimeError) as error:
        print(error)
        raise SystemExit(1)
