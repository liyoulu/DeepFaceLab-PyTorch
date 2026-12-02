import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from WebUI import training_output as output
from WebUI import launch_center


class OutputTests(unittest.TestCase):
    def test_run_start_reads_gbk_header_after_loader_progress(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'run.log'
            path.write_bytes(b'loading\r'*500000+'当前迭代: 4129939'.encode('gb18030'))
            self.assertEqual(output.run_start(path),4129939)
            # Subsequent saves change the model total, never this run's start.
            with path.open('ab') as stream: stream.write(b'\n[#4130000]')
            self.assertEqual(output.run_start(path),4129939)

    def test_missing_run_header_can_arrive_later(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'loading.log';path.write_bytes(b'loading')
            self.assertIsNone(output.run_start(path))
            path.write_bytes('当前迭代: 0'.encode('utf-8'))
            self.assertEqual(output.run_start(path),0)

    def test_save_interval_mean_is_distinct_from_live_carriage_return_steps(self):
        data=(b'[09:00:00][#1000][1000ms][lr:1e-05][0.3000][0.4000]\r\n'
              b'[09:01:00][#1001][1000ms][lr:1e-05][9.0000][8.0000]\r'
              b'[09:10:00][#1500][1000ms][lr:1e-05][0.2000][0.3500]\r\n'
              b'[09:10:01][#1501][1000ms][lr:1e-05][7.0000][6.0000]\r')
        result=output.parse_saved_summary(data)
        self.assertEqual((result['src'],result['dst']),(.2,.35))
        self.assertEqual((result['iter'],result['start_iter'],result['count']),(1500,1001,500))

    def test_incomplete_save_line_is_not_published(self):
        data=b'[09:10:00][#1500][1000ms][0.2000][0.3500]'
        self.assertEqual(output.parse_saved_summary(data)['status'],'pending')

    def test_live_step_followed_by_console_message_is_not_a_summary(self):
        data=b'[09:10:01][#1501][1000ms][7.0000][6.0000]\r[WebUI] connected\r\n'
        self.assertEqual(output.parse_saved_summary(data)['status'],'pending')

    def test_first_summary_does_not_invent_a_starting_iteration(self):
        data=b'[09:10:00][#1500][1000ms][0.2000][0.3500]\n'
        result=output.parse_saved_summary(data)
        self.assertEqual(result['iter'],1500)
        self.assertIsNone(result['start_iter'])
        self.assertIsNone(result['count'])

    def test_terminal_control_sequences_and_credentials_are_removed(self):
        raw = '\x1b[31mold\rnew\x1b[0m\n--token=private\npassword from argv: secret-value'
        text = output.sanitize_output(raw, ['--webui-password', 'secret-value'])
        self.assertEqual(text, 'new\n--token=<redacted>\npassword from argv: <redacted>')

    def test_tail_is_bounded_and_returns_latest_terminal_line(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'output.log'
            path.write_text('old\n'*1000+'iter 1\riter 2\n', encoding='utf-8')
            text = output.tail_file(path, limit=100)
            self.assertTrue(text.endswith('iter 2\n'))
            self.assertNotIn('iter 1', text)
            self.assertLess(len(text), 100)

    def test_carriage_return_at_end_does_not_erase_current_iteration(self):
        self.assertEqual(output.sanitize_output('iter 10\riter 11\r'),'iter 11')

    def test_completed_loss_iterations_become_lines_without_changing_summary(self):
        lines = [f'[09:00:0{i}][#{100+i}][1000ms][lr:1e-05][0.3000][0.4000]' for i in range(3)]
        raw = '\r'.join(lines)+'\r'
        self.assertEqual(output.sanitize_output(raw), '\n'.join(lines)+'\n')
        self.assertEqual(output.parse_saved_summary(raw.encode())['status'], 'pending')
        self.assertEqual(output.sanitize_output(lines[0]+'\r\n'+lines[1]+'\r'),
                         lines[0]+'\n'+lines[1]+'\n')

    def test_cr_only_loss_tail_keeps_recent_iterations_after_byte_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'output.log'
            lines = [f'[09:00:00][#{i}][1000ms][0.3000][0.4000]' for i in range(300)]
            path.write_bytes(('\r'.join(lines)+'\r').encode())
            text = output.tail_file(path, limit=800)
            self.assertIn(lines[-2]+'\n'+lines[-1]+'\n', text)
            self.assertNotIn(lines[0]+'\n', text)
            self.assertLessEqual(len(text.splitlines()), 180)

    def test_only_open_logs_inside_project_are_exposed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'workspace').mkdir()
            allowed = root/'workspace/train.out.log'
            outside = root/'private.log'
            weights = root/'workspace/model.pth'
            for path in (allowed, outside, weights):
                path.write_text('training line',encoding='utf-8')
            process=Mock(pid=123)
            process.cmdline.return_value=['main.py','train']
            process.open_files.return_value=[Mock(path=str(p)) for p in (allowed,outside,weights)]
            with patch.object(output,'ROOT',root):
                data=output.training_output(6789,process)
            self.assertEqual(data['status'],'ready')
            self.assertEqual([s['name'] for s in data['streams']],['train.out.log'])

    def test_existing_windows_console_encoding_is_readable(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'output.log'
            path.write_bytes('训练继续，正在保存\n'.encode('gb18030'))
            self.assertEqual(output.tail_file(path),'训练继续，正在保存\n')

    def test_unverified_process_has_no_output(self):
        with patch.object(output,'find_training_process',return_value=None):
            self.assertEqual(output.training_output(6789)['streams'],[])

    def test_demo_endpoint_is_explicit_and_does_not_read_processes(self):
        from WebUI.monitor_server import make_server
        import threading
        from urllib.request import urlopen
        server=make_server(0,demo=True)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with patch('WebUI.monitor_server.training_output',side_effect=AssertionError('must not inspect trainer')):
                with urlopen(f'http://127.0.0.1:{server.server_port}/api/terminal') as response:
                    data=json.load(response)
                self.assertEqual(data['status'],'demo')
                self.assertIn('[demo]',data['streams'][0]['text'])
        finally:
            server.shutdown();server.server_close()


class LauncherTests(unittest.TestCase):
    def test_ready_center_is_reused_without_spawn(self):
        with patch.object(launch_center,'fetch_json',return_value={'service_id':'dfl-control-center'}),patch.object(launch_center.subprocess,'Popen') as spawn:
            self.assertEqual(launch_center.launch(),'http://127.0.0.1:6780')
            spawn.assert_not_called()

    def test_launch_detaches_and_waits_for_identity(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(launch_center,'ROOT',Path(folder)),patch.object(launch_center,'fetch_json',side_effect=[OSError(),{'service_id':'dfl-control-center'}]),patch.object(launch_center.subprocess,'Popen') as spawn:
            launch_center.launch()
            self.assertEqual(spawn.call_args.kwargs['stdin'],launch_center.subprocess.DEVNULL)
            self.assertTrue(spawn.call_args.kwargs['close_fds'])
            self.assertIn('WebUI.control_center',spawn.call_args.args[0])

    def test_failed_child_provides_log_location(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(launch_center,'ROOT',Path(folder)),patch.object(launch_center,'fetch_json',side_effect=OSError()),patch.object(launch_center.subprocess,'Popen') as spawn:
            spawn.return_value.poll.return_value=1
            with self.assertRaisesRegex(RuntimeError,'center.log'):
                launch_center.launch()


class TerminalFeedTests(unittest.TestCase):
    def test_loss_iterations_append_across_polls_and_do_not_duplicate(self):
        feed = output.TerminalFeed()
        lines = [f'[09:00:0{i}][#{100+i}][1000ms][0.3000][0.4000]' for i in range(4)]
        def update(raw):
            return feed.update({'status':'ready', 'pid':1, 'streams':[
                {'name':'combined', 'text':output.sanitize_output(raw)}]})
        update(lines[0]+'\r')
        update(lines[0]+'\r'+lines[1]+'\r'+lines[2][:20])
        result = update('\r'.join(lines)+'\r')
        self.assertEqual(result, '\n'.join(lines))
        self.assertEqual(update('\r'.join(lines)+'\r'), result)

    def test_combines_errors_progress_and_new_messages_without_duplicates(self):
        feed = output.TerminalFeed()
        def update(out, err):
            return feed.update({'status':'ready','pid':1,'streams':[
                {'name':'out','text':out},{'name':'err','text':err}]})
        first = update('训练开始\n', 'iter 100')
        self.assertIn('训练开始', first); self.assertIn('iter 100', first)
        second = update('训练开始\n', 'iter 101')
        self.assertNotIn('iter 100', second); self.assertIn('iter 101', second)
        self.assertEqual(second, update('训练开始\n', 'iter 101'))
        third = update('训练开始\n保存完成\n', 'iter 102\nTraceback\nerror detail\n')
        self.assertIn('保存完成', third)
        self.assertIn('Traceback', third); self.assertIn('error detail', third)
        self.assertNotIn('iter 101', third)
        self.assertEqual(feed.update({'status':'ready','pid':2,'streams':[{'name':'combined','text':'新训练\n'}]}),'新训练')


class LossRateTests(unittest.TestCase):
    @staticmethod
    def records(times, src, dst):
        return ''.join(f'[{stamp}][#{1000+index}][1000ms][{a:.4f}][{b:.4f}]\n'
                       for index,(stamp,a,b) in enumerate(zip(times,src,dst))).encode()

    def test_hourly_rate_uses_saved_means_and_actual_elapsed_time(self):
        from datetime import datetime
        data=self.records(['09:00:00','09:15:00','09:40:00','10:00:00'],[.3,.275,.2333,.2],[.4,.425,.4667,.5])
        rate=output.parse_loss_rate(data,datetime(2026,10,19,10,0,0).timestamp())
        self.assertEqual(rate['status'],'ready')
        self.assertAlmostEqual(rate['src_per_hour'],-.1,places=3)
        self.assertAlmostEqual(rate['dst_per_hour'],.1,places=3)
        self.assertEqual(rate['span_minutes'],60)

    def test_midnight_rollover_and_stale_history(self):
        from datetime import datetime
        data=self.records(['23:50:00','00:05:00','00:20:00'],[.3,.28,.26],[.4,.38,.36])
        rate=output.parse_loss_rate(data,datetime(2026,10,20,0,20,0).timestamp())
        self.assertEqual(rate['span_minutes'],30)
        self.assertAlmostEqual(rate['src_per_hour'],-.08,places=4)
        self.assertEqual(output.parse_loss_rate(data,datetime(2026,10,20,3,0,0).timestamp())['status'],'pending')

    def test_short_history_and_live_progress_are_not_a_rate(self):
        from datetime import datetime
        data=self.records(['09:00:00','09:05:00','09:10:00'],[.3,.29,.28],[.4,.39,.38])
        timestamp=datetime(2026,10,19,9,10,0).timestamp()
        self.assertEqual(output.parse_loss_rate(data,timestamp)['status'],'pending')
        self.assertEqual(output.parse_loss_rate(data.replace(b'\n',b'\r'),timestamp)['status'],'pending')
