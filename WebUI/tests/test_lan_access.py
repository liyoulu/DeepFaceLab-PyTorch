"""局域网开关：白名单判定、监听地址、对外 URL。

跑法：python WebUI/tests/test_lan_access.py
"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from WebUI import lan_access
from WebUI import service_registry as registry


def env(**values):
    """替换相关环境变量（None 表示删掉）。"""
    patch.dict(os.environ, {k: v for k, v in values.items() if v is not None}, clear=False)


class LanAccessTests(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in ('DFL_UI_LAN', 'DFL_UI_LAN_ALLOW')}
        for key in self._saved:
            os.environ.pop(key, None)

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_off_by_default(self):
        self.assertFalse(lan_access.enabled())
        self.assertEqual(lan_access.listen_host(), '127.0.0.1')
        self.assertTrue(lan_access.allowed('127.0.0.1'))
        self.assertFalse(lan_access.allowed('192.168.1.9'), '没开局域网时远程一律拒')

    def test_allowlist_decides_without_token(self):
        os.environ['DFL_UI_LAN'] = '1'
        os.environ['DFL_UI_LAN_ALLOW'] = '192.168.1.9, 10.1.0.0/16'
        self.assertTrue(lan_access.enabled())
        self.assertEqual(lan_access.listen_host(), '0.0.0.0')
        self.assertTrue(lan_access.allowed('127.0.0.1'), '本机永远可以')
        self.assertTrue(lan_access.allowed('192.168.1.9'))
        self.assertTrue(lan_access.allowed('10.1.2.3'), 'CIDR 也要认')
        self.assertFalse(lan_access.allowed('192.168.1.10'))

    def test_empty_allowlist_means_loopback_only(self):
        os.environ['DFL_UI_LAN'] = '1'
        os.environ.pop('DFL_UI_LAN_ALLOW', None)
        self.assertEqual(lan_access.allowlist(), [])
        self.assertFalse(lan_access.allowed('192.168.1.9'), '开了局域网但没写白名单 = 只许本机')
        self.assertTrue(lan_access.allowed('127.0.0.1'))

    def test_garbage_entries_are_ignored_not_fatal(self):
        os.environ['DFL_UI_LAN'] = '1'
        os.environ['DFL_UI_LAN_ALLOW'] = 'nonsense, 192.168.1.9 , ,'
        self.assertEqual([str(n) for n in lan_access.allowlist()], ['192.168.1.9/32'])
        self.assertTrue(lan_access.allowed('192.168.1.9'))

    def test_bad_client_address_is_refused(self):
        os.environ['DFL_UI_LAN'] = '1'
        os.environ['DFL_UI_LAN_ALLOW'] = '192.168.1.0/24'
        self.assertFalse(lan_access.allowed(''))
        self.assertFalse(lan_access.allowed('not-an-ip'))

    def test_url_for_switches_between_localhost_and_lan(self):
        self.assertEqual(lan_access.url_for('mask', 8000), 'http://mask.localhost:8000/')
        os.environ['DFL_UI_LAN'] = '1'
        with patch.object(lan_access, 'lan_ip', return_value='192.168.1.16'):
            self.assertEqual(lan_access.url_for('mask', 8000), 'http://192.168.1.16:8000/')
            self.assertEqual(lan_access.url_for('monitor', 6791, '/?autostart=1'),
                             'http://192.168.1.16:6791/?autostart=1')

    def test_side_links_use_ports_on_lan(self):
        """局域网里别的设备解析不了 *.localhost，侧边栏必须拿到 IP:端口。"""
        os.environ['DFL_UI_LAN'] = '1'
        with patch.object(lan_access, 'lan_ip', return_value='192.168.1.16'), \
             patch.object(registry, 'port_open', return_value=False):
            self.assertEqual(registry.links()['mask'], '')
            self.assertEqual(registry.links()['gateway'], '')
        with patch.object(lan_access, 'lan_ip', return_value='192.168.1.16'), \
             patch.object(registry, 'port_open', return_value=True):
            links = registry.links()
            self.assertEqual(links['mask'], 'http://192.168.1.16:8000/')
            self.assertEqual(links['monitor'], 'http://192.168.1.16:6791/Trainer')
            self.assertEqual(registry.public_url('merge'), 'http://192.168.1.16:8002/')

    def test_localhost_hostnames_still_used_off_lan(self):
        with patch.object(registry, 'read', return_value={'gateway': {'port': 8080}}):
            self.assertEqual(registry.links()['mask'], 'http://mask.localhost:8080/')
            self.assertEqual(registry.public_url('mask'), 'http://mask.localhost:8080/')


if __name__ == '__main__':
    unittest.main(verbosity=2)
