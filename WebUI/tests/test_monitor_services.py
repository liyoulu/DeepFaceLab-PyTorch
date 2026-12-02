"""Protocol regression checks using disposable local HTTP servers, no training."""
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from WebUI.monitor_protocol import public_command
from WebUI.monitor_server import make_server, loopback_url
from WebUI.control_center import Manager, Handler, SERVICES
from http.server import ThreadingHTTPServer


class MonitorTests(unittest.TestCase):
    def test_ui_readiness_does_not_wait_for_training(self):
        with patch.object(self.server.state, 'runtime', side_effect=AssertionError('must not discover training')):
            data = json.loads(self.request('/api/ui-service')[1])
        self.assertEqual(data['service_id'], 'monitor-ui')
        self.assertEqual(data['activity'], 'idle')

    def setUp(self):
        self.server = make_server(0, demo=True)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.state.stop.set()
        self.server.shutdown()
        self.server.server_close()

    def request(self, path, payload=None, headers=None):
        req = Request(self.base+path, data=json.dumps(payload).encode() if payload is not None else None,
                      headers={'Content-Type':'application/json', **(headers or {})})
        with urlopen(req, timeout=3) as r:
            return r, r.read()

    def test_assets_have_correct_types_and_unknown_scripts_are_404(self):
        for path, expected in [('/Trainer','text/html'),('/app-shell.js','application/javascript'),('/ui-kit.css','text/css')]:
            response, data = self.request(path)
            self.assertIn(expected,response.headers['Content-Type'])
            self.assertTrue(data)
        with self.assertRaises(HTTPError) as error:
            self.request('/missing.js')
        self.assertEqual(error.exception.code,404)

    def test_demo_fixture_and_edit_never_control_training(self):
        runtime = json.loads(self.request('/api/runtime')[1])
        self.assertEqual(runtime['mode'],'demo')
        self.assertFalse(runtime['capabilities']['save'])
        series = json.loads(self.request('/api/loss-series')[1])
        self.assertEqual(series['records'][-1]['step'], 12000)
        self.assertEqual(series['records'][0]['step'], 11821)
        self.assertIsNotNone(series['records'][0]['ts'])
        data = json.loads(self.request('/request-preview')[1])
        self.assertEqual(data['labels']['n_cols'],5)
        self.assertEqual(data['labels']['n_samples'],4)
        self.assertEqual(len(data['labels']['src_fnames']),4)
        self.assertEqual(len(data['labels']['dst_fnames']),4)
        self.assertEqual(len(data['previews']),4)
        self.request('/update-model-options',{'lr':.0001})
        self.assertEqual(json.loads(self.request('/current-model-options')[1])['lr'],.0001)
        for path in ('/request-save','/request-quit','/FlitGame/api/trash'):
            with self.assertRaises(HTTPError) as error:
                self.request(path,{})
            self.assertEqual(error.exception.code,409)

    def test_cross_origin_requests_are_refused(self):
        with self.assertRaises(HTTPError) as error:
            self.request('/update-model-options',{'lr':1},{'Origin':'https://example.com'})
        self.assertEqual(error.exception.code,403)

    def test_sidebar_navigation_from_another_port_is_allowed_but_xhr_is_not(self):
        # 从相册（8104）点侧边栏跳到看板是一次文档导航：Chrome 会带 cross-site，
        # 但那是用户点击、不是跨站脚本请求，必须放行；脚本请求仍然要拦。
        response, body = self.request('/Trainer', headers={'Sec-Fetch-Site': 'cross-site',
                                                           'Sec-Fetch-Mode': 'navigate'})
        self.assertIn('text/html', response.headers['Content-Type'])
        self.assertTrue(body)
        with self.assertRaises(HTTPError) as error:
            self.request('/api/runtime', headers={'Sec-Fetch-Site': 'cross-site',
                                                  'Sec-Fetch-Mode': 'cors'})
        self.assertEqual(error.exception.code, 403)

    def test_force_stop_is_local_post_only_and_demo_cannot_kill(self):
        with patch('WebUI.monitor_server.training_launcher.force_stop') as stop:
            for headers,expected in [({},409),({'Origin':'https://example.com'},403),({'Sec-Fetch-Site':'cross-site'},403)]:
                with self.assertRaises(HTTPError) as error:
                    self.request('/api/training/force-stop',{'pid':123,'started_at':456},headers)
                self.assertEqual(error.exception.code,expected)
            with self.assertRaises(HTTPError) as error:
                self.request('/api/training/force-stop')
            self.assertEqual(error.exception.code,404)
            stop.assert_not_called()

    def test_force_stop_forwards_identity_and_refuses_bad_payload(self):
        self.server.state.demo=False
        with patch('WebUI.monitor_server.training_launcher.force_stop',return_value={'ok':True,'terminated':[123],'remaining':[]}) as stop:
            data=json.loads(self.request('/api/training/force-stop',{'pid':123,'started_at':456})[1])
            self.assertTrue(data['ok']);stop.assert_called_once_with(123,456,6789)
            stop.reset_mock()
            with self.assertRaises(HTTPError) as error:
                self.request('/api/training/force-stop',[])
            self.assertEqual(error.exception.code,409);stop.assert_not_called()

    def test_offline_mode_does_not_invent_training_data(self):
        self.server.state.demo=False
        runtime=json.loads(self.request('/api/runtime')[1])
        self.assertEqual(runtime['mode'],'archive')
        self.assertFalse(runtime['capabilities']['preview'])
        self.assertEqual(json.loads(self.request('/loss-history')[1]),[])

    def test_passwords_are_redacted_in_both_cli_forms(self):
        text=public_command(['python','main.py','train','--webui-password','very-secret','--auth=also-secret','--model','SAEHD'])
        self.assertNotIn('very-secret',text)
        self.assertNotIn('also-secret',text)
        self.assertIn('SAEHD',text)

    def test_upstream_is_loopback_only(self):
        self.assertEqual(loopback_url('http://127.0.0.1:6789'),'http://127.0.0.1:6789')
        for value in ('https://127.0.0.1:6789','http://example.com:6789','http://user:pass@127.0.0.1:6789','http://127.0.0.1:6789/path'):
            with self.assertRaises(ValueError):
                loopback_url(value)

    def test_demo_sse_contains_data_and_complete_preview(self):
        with urlopen(self.base+'/events',timeout=3) as response:
            self.assertIn('text/event-stream',response.headers['Content-Type'])
            payloads=[]
            while len(payloads)<2:
                line=response.readline().decode()
                if line.startswith('data: '):
                    payloads.append(json.loads(line[6:]))
            self.assertTrue(payloads[0]['demo'])
            self.assertEqual(payloads[1]['type'],'preview')

    def test_invalid_json_is_a_clear_400(self):
        req=Request(self.base+'/update-model-options',data=b'not-json',headers={'Content-Type':'application/json'})
        with self.assertRaises(HTTPError) as error:
            urlopen(req,timeout=3)
        self.assertEqual(error.exception.code,400)

    def test_self_proxy_is_refused(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1',0))
            port=probe.getsockname()[1]
        with self.assertRaises(ValueError):
            make_server(port,upstream=f'http://127.0.0.1:{port}')

    def test_unverified_upstream_has_no_training_controls(self):
        from http.server import BaseHTTPRequestHandler
        class Upstream(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                good=self.path=='/loss-history'
                data=b'[]' if good else b'<html>not an API</html>'
                self.send_response(200)
                self.send_header('Content-Type','application/json' if good else 'text/html')
                self.send_header('Content-Length',str(len(data)))
                self.end_headers();self.wfile.write(data)
        upstream=ThreadingHTTPServer(('127.0.0.1',0),Upstream)
        threading.Thread(target=upstream.serve_forever,daemon=True).start()
        self.server.state.upstream=f'http://127.0.0.1:{upstream.server_port}'
        try:
            with patch.object(self.server.state,'_legacy_command',return_value=''):
                info=json.loads(self.request('/api/runtime')[1])
                self.assertFalse(info['capabilities']['save'])
                with self.assertRaises(HTTPError) as error:
                    self.request('/request-save',{})
                self.assertEqual(error.exception.code,409)
        finally:
            upstream.shutdown();upstream.server_close()

    def test_windows_zero_listener_pid_uses_verified_accepted_owner(self):
        from types import SimpleNamespace
        try:
            import psutil
        except ImportError:
            self.skipTest('optional psutil is not installed')
        from WebUI.monitor_server import MonitorState, ROOT
        process=Mock()
        process.exe.return_value=str(ROOT/'python/python.exe')
        process.cmdline.return_value=[process.exe.return_value,'main.py','train','--webui-port','6789','--webui-password','test-secret']
        connections=[SimpleNamespace(pid=0,status=psutil.CONN_LISTEN,laddr=SimpleNamespace(port=6789)),SimpleNamespace(pid=321,status=psutil.CONN_ESTABLISHED,laddr=SimpleNamespace(port=6789))]
        with patch('psutil.net_connections',return_value=connections),patch('psutil.Process',return_value=process):
            command=MonitorState(upstream='http://127.0.0.1:6789')._legacy_command()
        self.assertIn('<redacted>',command)
        self.assertNotIn('test-secret',command)

    def test_ambiguous_legacy_trainers_remain_read_only(self):
        try:
            import psutil
        except ImportError:
            self.skipTest('optional psutil is not installed')
        from WebUI.monitor_server import MonitorState, ROOT
        processes=[]
        for model in ('A','B'):
            process=Mock(info={'name':'python.exe'})
            process.exe.return_value=str(ROOT/'python/python.exe')
            process.cmdline.return_value=[process.exe.return_value,'main.py','train','--webui-port','6789','--model',model]
            processes.append(process)
        with patch('psutil.net_connections',return_value=[]),patch('psutil.process_iter',return_value=processes):
            self.assertEqual(MonitorState(upstream='http://127.0.0.1:6789')._legacy_command(),'')


class ManagerTests(unittest.TestCase):
    def test_alive_process_without_listener_times_out(self):
        manager = Manager()
        process = Mock()
        process.pid = 123
        process.poll.return_value = None
        manager.owned['monitor'] = {'process':process, 'started_at':0}
        with patch('WebUI.control_center.port_open', return_value=False), patch('WebUI.control_center.time.monotonic', return_value=31):
            row = manager.status('monitor')
        self.assertEqual(row['lifecycle'], 'unresponsive')
        process.terminate.assert_not_called()

    def test_external_service_cannot_be_stopped(self):
        with tempfile.TemporaryDirectory() as directory:
            manager=Manager(directory)
            with self.assertRaises(ValueError):
                manager.stop('monitor')

    def test_occupied_default_port_moves_to_a_free_port_and_never_kills(self):
        # 端口被别的程序占着不再是"不能启动"，而是换一个系统分配的空闲端口；
        # 占位进程一律不动（旧行为是直接报错拒绝启动）。
        process = Mock(pid=4321)
        process.poll.return_value = None
        with tempfile.TemporaryDirectory() as directory, \
                patch('WebUI.control_center.port_open', return_value=True), \
                patch('WebUI.control_center.fetch_json', side_effect=ValueError()), \
                patch('WebUI.control_center.known_external', return_value=False), \
                patch('WebUI.control_center.registry.free_port', return_value=45999), \
                patch('WebUI.control_center.subprocess.Popen', return_value=process) as spawn:
            manager = Manager(directory)
            with self.assertRaises(ValueError):
                manager.start('gallery')        # 缺相册目录仍然拒绝
            manager.start('monitor')
            self.assertEqual(spawn.call_count, 1)
            argv = spawn.call_args.args[0]
            self.assertIn('45999', argv)
            process.terminate.assert_not_called()
            process.kill.assert_not_called()

    def test_repeated_start_reuses_managed_process(self):
        process=Mock(pid=1234)
        process.poll.return_value=None
        with tempfile.TemporaryDirectory() as directory, patch('WebUI.control_center.port_open',return_value=False), patch('WebUI.control_center.subprocess.Popen',return_value=process) as spawn:
            manager=Manager(directory)
            first=manager.start('monitor')
            second=manager.start('monitor')
            self.assertEqual(first['pid'],second['pid'])
            self.assertEqual(spawn.call_count,1)
            argv=spawn.call_args.args[0]
            self.assertIn('WebUI.monitor_server',argv)
            self.assertNotIn('train',argv)

    def test_center_rejects_missing_session_token_and_arbitrary_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
            server.manager=Manager(directory)
            threading.Thread(target=server.serve_forever,daemon=True).start()
            base=f'http://127.0.0.1:{server.server_port}'
            try:
                request=Request(base+'/api/service/monitor/start',data=b'{}',headers={'Content-Type':'application/json'})
                with self.assertRaises(HTTPError) as error:
                    urlopen(request,timeout=2)
                self.assertEqual(error.exception.code,403)
                request=Request(base+'/api/service/arbitrary/start',data=b'{}',headers={'Content-Type':'application/json','X-Control-Token':server.manager.token})
                with self.assertRaises(HTTPError) as error:
                    urlopen(request,timeout=2)
                self.assertEqual(error.exception.code,404)
            finally:
                server.shutdown();server.server_close()


if __name__=='__main__':
    unittest.main(verbosity=2)
