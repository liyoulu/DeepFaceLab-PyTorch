"""单端口入口：主机名分流、Host/Origin 改写、跳转改写、SSE 直通、按需拉起失败提示。

用两个临时后端，不启训练、不碰模型。
"""
import http.client
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from WebUI import gateway
from WebUI import service_registry as registry


class Backend(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == '/events':
            self.close_connection = True
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.end_headers()
            for index in range(3):
                self.wfile.write(f'data: {index}\n\n'.encode())
                self.wfile.flush()
                time.sleep(0.02)
            return
        if self.path == '/jump':
            self.send_response(302)
            self.send_header('Location', f'http://127.0.0.1:{self.server.server_port}/landed?x=1')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        payload = json.dumps({'host': self.headers.get('Host'),
                              'origin': self.headers.get('Origin'),
                              'path': self.path}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        """收满 body 再回长度：用来验证网关是「边收边转」而不是「先攒后转」。"""
        length = int(self.headers.get('Content-Length', 0) or 0)
        received = 0
        while received < length:
            chunk = self.rfile.read(min(65536, length - received))
            if not chunk:
                break
            received += len(chunk)
        payload = json.dumps({'received': received, 'declared': length}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def serve_backend():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Backend)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def call(port, host, path, method='GET', body=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        conn.request(method, path, body=body, headers={'Host': host, 'Origin': 'http://' + host})
        response = conn.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        conn.close()


def test_route_label_maps_hosts_to_backends():
    assert gateway.route_label('gallery.localhost:8080') == 'gallery'
    assert gateway.route_label('MASK.localhost:8080') == 'mask'
    assert gateway.route_label('127.0.0.1:8080') == ''
    assert gateway.route_label('localhost:8080') == ''
    assert gateway.route_label('evil.example:8080') == ''
    assert gateway.route_label('notaroute.localhost:8080') == ''


def test_location_rewrite_only_touches_backend_urls():
    assert (gateway.rewrite_location('http://127.0.0.1:8104/FaceID', 8104, 'gallery.localhost:8080')
            == 'http://gallery.localhost:8080/FaceID')
    assert (gateway.rewrite_location('http://127.0.0.1:8002/api/a?b=1', 8002, 'merge.localhost:8080')
            == 'http://merge.localhost:8080/api/a?b=1')
    assert gateway.rewrite_location('/relative', 8104, 'x.localhost:8080') == '/relative'
    assert gateway.rewrite_location('http://example.com/a', 8104, 'x.localhost:8080') == 'http://example.com/a'
    assert gateway.rewrite_location('http://127.0.0.1:9999/a', 8104, 'x.localhost:8080') == 'http://127.0.0.1:9999/a'


def test_backend_port_survives_a_lost_registry_entry():
    """登记表丢了（临时实例退出后留下死记录）也要能找到真在跑的后端。

    2026-10-21：临时的 faceid_browser 实例把自己登记成 gallery 后退出，
    真正在跑的 8104 反而没登记 → 网关回 503「启动后没有登记端口」，相册进不去。
    """
    with patch.object(gateway.registry, 'read', return_value={}), \
         patch.object(gateway.registry, 'port_open', return_value=True):
        assert gateway.backend_port('gallery') == gateway.registry.DEFAULT_PORTS['gallery']
        assert gateway.backend_port('mask') == gateway.registry.DEFAULT_PORTS['mask']
    with patch.object(gateway.registry, 'read', return_value={}), \
         patch.object(gateway.registry, 'port_open', return_value=False):
        assert gateway.backend_port('gallery') is None


class GatewayCase:
    """每个用例一套：真后端 + 真网关，只把"后端端口"喂成临时端口。"""

    def __enter__(self):
        self.backend = serve_backend()
        self.original_backend_port = gateway.backend_port
        gateway.backend_port = lambda key: self.backend.server_port
        self.server = gateway.make_server(0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.public = f'gallery.localhost:{self.server.server_port}'
        return self

    def __exit__(self, *exc):
        gateway.backend_port = self.original_backend_port
        self.server.shutdown()
        self.server.server_close()
        self.backend.shutdown()
        self.backend.server_close()


def test_requests_are_forwarded_with_backend_host_and_origin():
    with GatewayCase() as case:
        status, headers, body = call(case.server.server_port, case.public, '/api/echo')
        data = json.loads(body)
        assert status == 200
        assert data['host'] == f'127.0.0.1:{case.backend.server_port}', data
        assert data['origin'] == f'http://127.0.0.1:{case.backend.server_port}', data
        assert data['path'] == '/api/echo'


def test_backend_absolute_redirect_is_rewritten_to_the_public_host():
    with GatewayCase() as case:
        status, headers, _ = call(case.server.server_port, case.public, '/jump')
        assert status == 302
        assert headers['Location'] == f'http://{case.public}/landed?x=1', headers


def test_sse_is_passed_through_in_order():
    with GatewayCase() as case:
        status, headers, body = call(case.server.server_port, case.public, '/events')
        assert status == 200
        assert headers['Content-Type'].startswith('text/event-stream')
        assert body == b'data: 0\n\ndata: 1\n\ndata: 2\n\n', body


def test_landing_page_offers_start_training_and_hides_the_dev_board():
    with GatewayCase() as case:
        port = case.server.server_port
        status, headers, body = call(port, f'127.0.0.1:{port}', '/')
        page = body.decode('utf-8')
        assert status == 200 and 'text/html' in headers['Content-Type']
        # 日常入口只展示四个工具。
        for name in ('看板', '脸册', '换脸', '遮罩'):
            assert name in page, name
        assert page.count('class="card"') == 3
        assert 'class="card training-card"' in page
        assert '最近训练' in page and '启动训练和看板' in page
        assert '继续上次训练' not in page and '上次训练</span>' not in page
        assert '服务管理' not in page
        assert f'data-board-url="http://monitor.localhost:{port}/"' in page
        # 看板卡片的图标必须和看板自己标题栏那枚一致（四格 layout-dashboard），别一张卡一个样
        assert 'data-icon="lucide:layout-dashboard"' in page, '看板卡片用看板自己的图标'
        # 调试地址不占用日常首页。
        assert '独立看板' not in page
        assert '前端调试' not in page


def test_training_models_list_resume_target_first():
    models = [{'id': 'newest'}, {'id': 'last'}, {'id': 'older'}]
    with GatewayCase() as case, patch.object(gateway.Handler, 'training_resume_info',
                                            return_value={'dat': 'last'}), \
         patch('WebUI.training_launcher.recent_models', return_value=models):
        port = case.server.server_port
        status, _, body = call(port, f'127.0.0.1:{port}', '/api/training/models')
        assert status == 200
        assert json.loads(body)['models'] == [models[1], models[0], models[2]]


def test_hidden_board_without_training_redirects_to_the_board():
    with GatewayCase() as case:
        gateway.backend_port = lambda key: None          # 训练没在跑（__exit__ 会还原）
        status, headers, _ = call(case.server.server_port,
                                  f'trainer.localhost:{case.server.server_port}', '/')
        assert status == 302
        assert headers['Location'].endswith('/?autostart=1'), headers
        assert headers['Location'].startswith('http://monitor.localhost:')


def test_unknown_host_is_refused():
    with GatewayCase() as case:
        status, _, body = call(case.server.server_port, f'evil.example:{case.server.server_port}', '/api/echo')
        assert status == 404 and '没有这个地址' in body.decode('utf-8')


def test_large_upload_is_forwarded_without_a_size_cap():
    """视频导入动辄几百 MB：网关必须原样转给后端，不能自己拦。

    2026-10-21：网关 request_body 硬限 64 MB，285 MB 的视频在这里就被 400 掉，
    前端只看到 "Failed to fetch"，表现为「拖进去还是未导入」。
    """
    with GatewayCase() as case:
        body = b'\0' * (70 * 1024 * 1024)          # 70 MB：越过旧的 64 MB 硬限
        status, headers, payload = call(case.server.server_port, case.public,
                                        '/api/videos/import?name=x.mp4', 'POST', body)
        data = json.loads(payload)
        assert status == 200, payload[:200]
        assert data['declared'] == len(body), data
        assert data['received'] == len(body), data


def test_upload_larger_than_the_ceiling_is_refused_before_reading():
    with GatewayCase() as case:
        original = gateway.MAX_REQUEST_BODY
        gateway.MAX_REQUEST_BODY = 1024
        try:
            status, _, body = call(case.server.server_port, case.public,
                                   '/api/videos/import?name=x.mp4', 'POST', b'x' * 4096)
        finally:
            gateway.MAX_REQUEST_BODY = original
        assert status == 400 and '请求体过大' in body.decode('utf-8')


def test_failed_autostart_reports_why():
    with GatewayCase() as case:
        gateway.backend_port = lambda key: None
        original = gateway.upstream_for
        def broken(key):
            return None, '拉起 gallery 失败：相册需要一个存在的目录'
        gateway.upstream_for = broken
        try:
            status, _, body = call(case.server.server_port, case.public, '/')
        finally:
            gateway.upstream_for = original
        assert status == 503 and '相册需要一个存在的目录' in body.decode('utf-8')


if __name__ == '__main__':
    failures = 0
    tests = [(name, fn) for name, fn in sorted(globals().items()) if name.startswith('test_') and callable(fn)]
    for name, fn in tests:
        try:
            fn()
            print(f'ok   {name}')
        except AssertionError as error:
            failures += 1
            print(f'FAIL {name}: {error}')
    print(f'\n{len(tests) - failures} passed, {failures} failed')
    sys.exit(1 if failures else 0)
