"""看板的预览删除/撤销代理：独立看板没起来时要自动拉起，而不是甩一句 503。

`WebUI/page_trainer.py` 不能直接 import（模块级会拉起设备探测子进程），所以和
test_preview_pipeline.py 一样从 AST 里抠函数出来跑。

跑法：python WebUI/tests/test_preview_proxy.py
"""
import ast
import json
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SOURCE = ROOT / 'WebUI' / 'page_trainer.py'


def load_scope():
    tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
    wanted = {'monitor_base', 'start_monitor', '_monitor_identity', '_preview_proxy'}
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in wanted]
    scope = {'json': json, 'urllib': urllib, 'urllib.request': urllib.request,
             'urllib.error': urllib.error, 'os': __import__('os')}
    module = ast.Module(body=[n for n in tree.body if n in nodes] + [n for n in nodes if n not in tree.body],
                        type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), '<page-trainer>', 'exec'), scope)
    assert set(wanted) <= set(scope), sorted(scope)
    return scope


class FakeResponse:
    def __init__(self, payload, status=200):
        self._body = json.dumps(payload).encode()
        self.status = status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class MonitorProxyTests(unittest.TestCase):
    def setUp(self):
        self.scope = load_scope()
        # 保留原始实现，函数级测试要用它们；代理测试再按需替换成桩
        self.orig_monitor_base = self.scope['monitor_base']
        self.orig_start_monitor = self.scope['start_monitor']
        self.scope['monitor_base'] = lambda: 'http://127.0.0.1:6791'
        self.scope['_monitor_identity'] = lambda base: None
        self.scope['start_monitor'] = lambda: ''

    def handler(self, path='/api/preview/trash', method='POST', body=b'{}', port=6789, host=None):
        self_obj = Mock()
        self_obj.path = path
        self_obj.command = method
        self_obj.headers = {'Host': host or f'127.0.0.1:{port}', 'Content-Length': str(len(body))}
        self_obj.rfile = Mock()
        self_obj.rfile.read.return_value = body
        self_obj.server.server_port = port
        self_obj._send_json = Mock()
        return self_obj

    def test_forwards_to_the_monitor_when_it_is_up(self):
        self_obj = self.handler()
        with patch('urllib.request.urlopen', return_value=FakeResponse({'moved': 1})):
            self.scope['_preview_proxy'](self_obj)
        self.assertEqual(self_obj._send_json.call_args[0][0], {'moved': 1})
        self.assertNotIn('error', self_obj._send_json.call_args[0][0])

    def test_starts_the_monitor_on_demand_instead_of_failing(self):
        """独立看板没起来：自动拉起一次，再转发——不该把 503 甩给用户。"""
        self_obj = self.handler()
        calls = []

        def identity(base):
            calls.append(base)
            if base == 'http://127.0.0.1:6791':
                raise OSError('[WinError 10061] 目标计算机积极拒绝')

        self.scope['_monitor_identity'] = identity
        self.scope['start_monitor'] = lambda: 'http://127.0.0.1:6795'
        with patch('urllib.request.urlopen', return_value=FakeResponse({'moved': 2})):
            self.scope['_preview_proxy'](self_obj)
        self.assertEqual(calls, ['http://127.0.0.1:6791', 'http://127.0.0.1:6795'])
        self.assertEqual(self_obj._send_json.call_args[0][0], {'moved': 2})

    def test_reports_503_only_when_even_the_autostart_fails(self):
        self_obj = self.handler()
        self.scope['_monitor_identity'] = Mock(side_effect=OSError('refused'))
        self.scope['start_monitor'] = lambda: ''
        self.scope['_preview_proxy'](self_obj)
        payload, status = self_obj._send_json.call_args[0]
        self.assertEqual(status, 503)
        self.assertIn('自动启动也没成功', payload['error'])

    def test_rejects_cross_origin_requests(self):
        self_obj = self.handler()
        self_obj.headers = {'Host': '127.0.0.1:6789', 'Origin': 'http://evil.example'}
        self.scope['_preview_proxy'](self_obj)
        payload, status = self_obj._send_json.call_args[0]
        self.assertEqual(status, 403)
        self.assertIn('仅允许本机同源', payload['error'])

    def test_monitor_base_prefers_the_registered_port(self):
        from WebUI import service_registry
        with patch.object(service_registry, 'read', return_value={'monitor': {'port': 6799}}):
            self.assertEqual(self.orig_monitor_base(), 'http://127.0.0.1:6799')
        # 没有活记录 → 用登记表里的默认端口，页面里不再写死任何数字
        with patch.object(service_registry, 'read', return_value={}):
            self.assertEqual(self.orig_monitor_base(),
                             'http://127.0.0.1:%d' % service_registry.DEFAULT_PORTS['monitor'])
        with patch.object(service_registry, 'read', return_value={}), \
                patch.object(service_registry, 'DEFAULT_PORTS', {}):
            self.assertEqual(self.orig_monitor_base(), '', '一点线索都没有时返回空串，别猜端口')

    def test_empty_monitor_base_still_tries_to_start_it(self):
        self_obj = self.handler()
        self.scope['monitor_base'] = lambda: ''
        self.scope['start_monitor'] = lambda: 'http://127.0.0.1:6796'
        with patch('urllib.request.urlopen', return_value=FakeResponse({'moved': 3})):
            self.scope['_preview_proxy'](self_obj)
        self.assertEqual(self_obj._send_json.call_args[0][0], {'moved': 3})

    def test_start_monitor_returns_empty_when_the_launch_fails(self):
        from WebUI import service_launcher
        with patch.object(service_launcher, 'ensure', side_effect=ValueError('没能在 45 秒内就绪')):
            self.assertEqual(self.orig_start_monitor(), '')
        with patch.object(service_launcher, 'ensure', return_value={'port': 6795, 'started': True}):
            self.assertEqual(self.orig_start_monitor(), 'http://127.0.0.1:6795')


if __name__ == '__main__':
    unittest.main(verbosity=2)
