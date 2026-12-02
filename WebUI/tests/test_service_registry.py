"""端口登记表：默认端口优先、被占就让系统分配；过期条目自动失效。

只起一个空的 ThreadingHTTPServer 当"活着服务"，不启训练、不碰模型。
"""
import json
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from WebUI import service_registry as registry


class Silent(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{}')

    def log_message(self, *args):
        pass


def serve():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Silent)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / 'registry.json'

    def tearDown(self):
        self.dir.cleanup()

    def test_choose_port_keeps_the_default_when_it_is_free(self):
        self.assertEqual(registry.choose_port('mask', probe=lambda port: False), registry.DEFAULT_PORTS['mask'])

    def test_choose_port_moves_away_when_the_default_is_taken(self):
        port = registry.choose_port('mask', probe=lambda port: True)
        self.assertNotEqual(port, registry.DEFAULT_PORTS['mask'])
        self.assertGreater(port, 1024)

    def test_recorded_port_is_what_pages_navigate_to(self):
        server = serve()
        try:
            registry.record('gallery', server.server_port, path=self.path)
            self.assertEqual(registry.lookup('gallery', self.path),
                             f'http://127.0.0.1:{server.server_port}/')
            self.assertEqual(registry.read(self.path)['gallery']['port'], server.server_port)
        finally:
            server.shutdown()
            server.server_close()
        # 进程没了 → 条目自动失效，不会把页面带到死端口（把真端口探活关掉，本机可能在跑 8104）
        with patch.object(registry, 'port_open', return_value=False):
            self.assertEqual(registry.lookup('gallery', self.path), '')

    def test_dead_pid_is_treated_as_stale(self):
        server = serve()
        try:
            registry.record('merge', server.server_port, pid=999999, path=self.path)
            self.assertEqual(registry.read(self.path), {})
        finally:
            server.shutdown()
            server.server_close()

    def test_processes_preserve_other_service_registrations(self):
        child = """
import sys
import time
from pathlib import Path
from WebUI import service_registry as registry

base = Path(sys.argv[1])
key = sys.argv[2]
original = registry._read_raw

def slow_read(path):
    entries = original(path)
    time.sleep(.20)
    return entries

registry._read_raw = slow_read
(base / (key + '.ready')).touch()
deadline = time.monotonic() + 10
while not (base / 'start').exists():
    if time.monotonic() >= deadline:
        raise TimeoutError('start barrier')
    time.sleep(.015)
registry.record(key, int(sys.argv[3]), path=base / 'registry.json')
"""
        root = self.path.parent
        procs = [subprocess.Popen([sys.executable, '-B', '-c', child, str(root), key, str(port)])
                 for key, port in [('merge', 8002), ('gateway', 8080)]]
        try:
            deadline = time.monotonic() + 10
            while len(list(root.glob('*.ready'))) < 2 and time.monotonic() < deadline:
                time.sleep(.015)
            self.assertEqual(len(list(root.glob('*.ready'))), 2)
            (root / 'start').touch()
            for proc in procs:
                self.assertEqual(proc.wait(timeout=10), 0)
        finally:
            for proc in procs:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
        raw = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual({key: row['port'] for key, row in raw.items()},
                         {'merge': 8002, 'gateway': 8080})

    def test_corrupt_registry_is_not_fatal(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text('{ not json', encoding='utf-8')
        self.assertEqual(registry.read(self.path), {})
        # 本机可能真跑着 merge（8002）：把探活关掉，这条测的是"坏文件不致命"，不是运行环境
        with patch.object(registry, 'port_open', return_value=False):
            self.assertEqual(registry.links(self.path)['merge'], '')

    def test_forget_removes_only_that_service(self):
        first, second = serve(), serve()
        try:
            registry.record('merge', first.server_port, path=self.path)
            registry.record('mask', second.server_port, path=self.path)
            registry.forget('merge', self.path)
            data = json.loads(self.path.read_text(encoding='utf-8'))
            self.assertEqual(list(data), ['mask'])
        finally:
            for server in (first, second):
                server.shutdown()
                server.server_close()

    def test_links_lists_every_known_service(self):
        server = serve()
        try:
            registry.record('monitor', server.server_port, path=self.path)
            links = registry.links(self.path)
            self.assertIn('http://127.0.0.1:%d/Trainer' % server.server_port, links.values())
            self.assertEqual(set(links), set(registry.DEFAULT_PORTS))
        finally:
            server.shutdown()
            server.server_close()

    def test_gateway_makes_every_link_use_one_port(self):
        gateway = serve()
        try:
            registry.record('gateway', gateway.server_port, path=self.path)
            links = registry.links(self.path)
            port = gateway.server_port
            for key in ('trainer', 'monitor', 'gallery', 'merge', 'mask', 'center'):
                self.assertEqual(links[key], f'http://{key}.localhost:{port}/', key)
            self.assertEqual(registry.public_url('gallery', self.path),
                             f'http://gallery.localhost:{port}/')
        finally:
            gateway.shutdown()
            gateway.server_close()
        # 网关关掉之后自动退回直连端口，不需要任何开关（这里把真端口探活关掉，免得本机在跑的网关干扰）
        with patch.object(registry, 'port_open', return_value=False):
            self.assertEqual(registry.links(self.path)['gateway'], '')


if __name__ == '__main__':
    unittest.main(verbosity=2)
