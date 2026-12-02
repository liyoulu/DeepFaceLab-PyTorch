"""Detach the local UI center from the launching terminal and check readiness."""
import argparse
import os
from pathlib import Path
import subprocess
import time
import webbrowser

from WebUI.monitor_server import fetch_json

ROOT = Path(__file__).resolve().parents[1]


def launch(open_browser=False):
    address = 'http://127.0.0.1:6780'

    def ready():
        try:
            return fetch_json(address, '/api/health', timeout=.5).get('service_id') == 'dfl-control-center'
        except (OSError, ValueError):
            return False

    if not ready():
        log_dir = ROOT / 'logs/ui-services'
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / 'center.log').open('ab') as stream:
            flags = (getattr(subprocess, 'DETACHED_PROCESS', 0) |
                     getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0))
            process = subprocess.Popen([str(ROOT/'python/pythonw.exe'), '-B', '-m', 'WebUI.control_center'],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
                close_fds=True, creationflags=flags, start_new_session=os.name != 'nt')
        deadline = time.monotonic() + 12
        while not ready():
            if process.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError('控制中心启动失败，详情见 logs/ui-services/center.log；没有结束端口占位进程')
            time.sleep(.2)
    if open_browser:
        webbrowser.open(address)
    return address


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--open', action='store_true')
    try:
        print(launch(parser.parse_args().open))
    except (OSError, RuntimeError) as error:
        print(error)
        raise SystemExit(1)
