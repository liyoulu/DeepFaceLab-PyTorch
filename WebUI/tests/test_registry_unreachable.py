"""注册表与网关：进程活着但端口没响应时，不能报「没有在运行」。

跑法：python WebUI/tests/test_registry_unreachable.py
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from WebUI import service_registry as registry


CLOSED_PORT = 65531          # 本机没有服务监听这个端口


def write_registry(path, entries):
    Path(path).write_text(json.dumps(entries), encoding='utf-8')


class RegistryPortHealthTests(unittest.TestCase):
    def test_live_pid_with_dead_port_is_hidden_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = Path(tmp) / 'registry.json'
            write_registry(reg, {'trainer': {'port': CLOSED_PORT, 'pid': os.getpid(),
                                             'url': '', 'source': 'trainer', 'started_at': 0}})
            self.assertEqual(registry.read(path=reg), {})

    def test_live_pid_with_dead_port_is_describable(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = Path(tmp) / 'registry.json'
            write_registry(reg, {'trainer': {'port': CLOSED_PORT, 'pid': os.getpid(),
                                             'url': '', 'source': 'trainer', 'started_at': 0}})
            entry = registry.read(path=reg, require_port=False)['trainer']
            self.assertEqual(entry['pid'], os.getpid())
            self.assertFalse(entry['port_ok'], '端口不可用要如实标记')

    def test_dead_pid_is_dropped_even_without_port_requirement(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = Path(tmp) / 'registry.json'
            write_registry(reg, {'trainer': {'port': CLOSED_PORT, 'pid': 999999,
                                             'url': '', 'source': 'trainer', 'started_at': 0}})
            self.assertEqual(registry.read(path=reg, require_port=False), {})


class GatewayMessageTests(unittest.TestCase):
    def test_message_says_process_alive_but_port_dead(self):
        from WebUI import gateway
        original = registry.read

        def fake_read(path=None, require_port=True):
            if require_port:
                return {}
            return {'trainer': {'port': CLOSED_PORT, 'pid': 4242, 'port_ok': False,
                                'url': '', 'source': 'trainer', 'started_at': 0}}

        registry.read = fake_read
        try:
            port, error = gateway.upstream_for('trainer')
        finally:
            registry.read = original
        self.assertIsNone(port)
        self.assertIn('4242', error, '要把 PID 写出来')
        self.assertIn(str(CLOSED_PORT), error)
        self.assertNotIn('没有在运行', error, '进程还在，别说没在运行')

    def test_message_still_says_not_running_when_absent(self):
        from WebUI import gateway
        original = registry.read

        def fake_read(path=None, require_port=True):
            return {}

        registry.read = fake_read
        try:
            port, error = gateway.upstream_for('trainer')
        finally:
            registry.read = original
        self.assertIsNone(port)
        self.assertIn('没有在运行', error)


if __name__ == '__main__':
    unittest.main(verbosity=2)
