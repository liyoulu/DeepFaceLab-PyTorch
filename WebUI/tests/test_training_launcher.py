import tempfile
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch, Mock
from WebUI import training_launcher as launcher


class LauncherTests(TestCase):
    def test_selected_checkpoint_uses_saved_dataset_and_exact_name(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / 'workspace' / 'model'
            directory.mkdir(parents=True)
            for folder in ('models/Model_SAEHD', 'workspace/data_src/aligned', 'workspace/data_dst/aligned'):
                (root / folder).mkdir(parents=True)
            first = directory / 'First_SAEHD_data.dat'
            second = directory / 'Second_SAEHD_data.dat'
            first.write_bytes(b'a')
            second.write_bytes(b'b')
            with patch.object(launcher, 'ROOT', root), patch.object(launcher, 'find_training_process', return_value=None):
                launcher.record_start(directory, root/'workspace/data_src/aligned', root/'workspace/data_dst/aligned', model='SAEHD', name='First')
                self.assertEqual(len(launcher.recent_models()), 2)
                info, argv = launcher.resume_info(directory, selected_dat=second)
                self.assertEqual(info['model'], 'Second_SAEHD')
                self.assertEqual(argv[argv.index('--force-model-name') + 1], 'Second')
                with self.assertRaises(ValueError):
                    launcher.resume_info(directory, selected_dat=root/'missing_SAEHD_data.dat')

    def test_selected_model_does_not_silently_reuse_other_active_training(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / 'workspace' / 'model'
            directory.mkdir(parents=True)
            (root/'models/Model_SAEHD').mkdir(parents=True)
            selected = directory/'Second_SAEHD_data.dat'
            selected.write_bytes(b'dat')
            process = Mock(pid=77)
            import time
            process.create_time.return_value = time.time()
            process.open_files.return_value = []
            process.net_connections.return_value = []
            process.cmdline.return_value = ['python', 'main.py', 'train', '--model-dir', str(directory),
                                            '--model', 'SAEHD', '--force-model-name', 'First']
            with patch.object(launcher, 'ROOT', root), patch.object(launcher, 'find_training_process', return_value=process), patch.object(launcher.subprocess, 'Popen') as spawn:
                with self.assertRaisesRegex(ValueError, '其他模型'):
                    launcher.resume(directory, selected_dat=selected)
                spawn.assert_not_called()
    def test_force_stop_requires_current_verified_identity(self):
        process=Mock(pid=77)
        process.create_time.return_value=123.5
        with patch.object(launcher,'find_training_process',return_value=process):
            for pid,started in [(78,123.5),(77,123.6),(True,123.5),(77,None)]:
                with self.assertRaises(ValueError):launcher.force_stop(pid,started)
            process.kill.assert_not_called()
            process.children.assert_not_called()
        with patch.object(launcher,'find_training_process',return_value=None):
            with self.assertRaisesRegex(ValueError,'没有可验证'):launcher.force_stop(77,123.5)

    def test_force_stop_reports_partial_cleanup_and_parent_access_denied(self):
        import psutil
        process=Mock(pid=77);process.create_time.return_value=123.5
        child=Mock(pid=78);process.children.return_value=[child]
        child.kill.side_effect=psutil.AccessDenied(78)
        with patch.object(launcher,'find_training_process',return_value=process),patch('psutil.wait_procs',return_value=([process],[child])):
            result=launcher.force_stop(77,123.5)
            self.assertFalse(result['ok']);self.assertEqual(result['terminated'],[77])
            self.assertEqual(result['remaining'],[{'pid':78,'error':'AccessDenied'}])
        process.kill.side_effect=psutil.AccessDenied(77);child.kill.reset_mock()
        with patch.object(launcher,'find_training_process',return_value=process):
            with self.assertRaisesRegex(ValueError,'无法中止'):launcher.force_stop(77,123.5)
        child.kill.assert_not_called()

    def test_force_stop_disposable_process_tree(self):
        import psutil,subprocess,sys
        script="import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); print(p.pid,flush=True); time.sleep(60)"
        parent=subprocess.Popen([sys.executable,'-u','-c',script],stdout=subprocess.PIPE,text=True)
        child=None
        try:
            child=psutil.Process(int(parent.stdout.readline().strip()))
            process=psutil.Process(parent.pid)
            with patch.object(launcher,'find_training_process',return_value=process):
                result=launcher.force_stop(process.pid,process.create_time())
            self.assertTrue(result['ok'],result)
            self.assertIn(parent.pid,result['terminated']);self.assertIn(child.pid,result['terminated'])
            self.assertFalse(child.is_running())
            parent.wait(timeout=5)
        finally:
            for process in [child,psutil.Process(parent.pid) if parent.poll() is None else None]:
                if process is not None:
                    try:process.kill();process.wait(timeout=5)
                    except psutil.NoSuchProcess:pass
            parent.stdout.close()

    def test_recent_output_counts_even_when_training_http_is_offline(self):
        import time
        with tempfile.TemporaryDirectory() as temp,patch.object(launcher,'ROOT',Path(temp)):
            log=Path(temp)/'logs/train.log';log.parent.mkdir();log.write_text('iteration output')
            process=Mock(pid=99)
            process.open_files.return_value=[Mock(path=str(log))]
            process.net_connections.return_value=[];process.create_time.return_value=1
            self.assertTrue(launcher.training_activity(process,6789)['running'])
            import os
            os.utime(log,(time.time()-3600,time.time()-3600))
            self.assertFalse(launcher.training_activity(process,6789)['running'])

    def test_gallery_title_follows_bound_dataset_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            info={'model':'Example_SAEHD','src_dir':str(root/'src'),'dst_dir':str(root/'dst')}
            for name in ('src','dst'):
                self.assertEqual(launcher.gallery_context(root/name,info)['title'],'Example_SAEHD')
            self.assertEqual(launcher.gallery_context(root/'groups',info)['title'],'Face id groups')

    def test_saved_dat_resume_and_duplicate_guard(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            models=root/'workspace/model'
            models.mkdir(parents=True)
            (models/'Example_SAEHD_data.dat').write_bytes(b'not unpickled')
            for folder in ('models/Model_SAEHD','workspace/data_src/aligned','workspace/data_dst/aligned'):
                (root/folder).mkdir(parents=True)
            with patch.object(launcher,'ROOT',root), patch.object(launcher,'_child',None), patch.object(launcher,'find_training_process',return_value=None), patch.object(launcher.subprocess,'Popen') as spawn:
                info,args=launcher.resume_info(models)
                self.assertEqual(info['model'],'Example_SAEHD')
                self.assertTrue(info['available'])
                self.assertIn('--silent-start',args)
                self.assertEqual(args[args.index('--force-model-name')+1],'Example')
                spawn.return_value.pid=123
                spawn.return_value.poll.return_value=None
                self.assertTrue(launcher.resume(models)['started'])
                self.assertFalse(launcher.resume(models)['started'])
                self.assertEqual(spawn.call_count,1)
                self.assertIs(spawn.call_args.kwargs['stderr'],launcher.subprocess.STDOUT)

    def test_active_training_is_never_started_twice(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(launcher,'find_training_process') as find, patch.object(launcher.subprocess,'Popen') as spawn:
            process=Mock(pid=77)
            import time
            process.create_time.return_value=time.time()
            process.open_files.return_value=[]
            process.net_connections.return_value=[]
            process.cmdline.return_value=['python','main.py','train']
            find.return_value=process
            info=launcher.resume(temp)
            self.assertTrue(info['running'])
            self.assertFalse(info['started'])
            spawn.assert_not_called()

    def test_stale_process_is_not_training_but_blocks_duplicate_start(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(launcher,'find_training_process') as find,patch.object(launcher.subprocess,'Popen') as spawn:
            process=Mock(pid=88)
            process.cmdline.return_value=['python','main.py','train']
            process.create_time.return_value=1
            process.open_files.return_value=[]
            process.net_connections.return_value=[]
            find.return_value=process
            info=launcher.resume_info(temp)[0]
            self.assertFalse(info['running']);self.assertTrue(info['process_present'])
            self.assertEqual(info['state'],'stopped')
            with self.assertRaisesRegex(ValueError,'旧训练进程'):launcher.resume(temp)
            spawn.assert_not_called()

    def test_missing_dat_does_not_create_new_model(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(launcher,'find_training_process',return_value=None), patch.object(launcher,'_child',None), patch.object(launcher.subprocess,'Popen') as spawn:
            with self.assertRaises(ValueError):launcher.resume(temp)
            spawn.assert_not_called()


    def test_record_start_makes_resume_available(self):
        """从控制台启动的训练只要记下参数，看板「启动训练 / ?autostart=1」才恢复得起来。"""
        import json, os, shutil, tempfile
        root = tempfile.mkdtemp(prefix='record_start_')
        try:
            model = Path(root) / 'model_身份C'; model.mkdir()
            src = Path(root) / 'src'; src.mkdir()
            dst = Path(root) / 'dst'; dst.mkdir()
            (model / '身份C_SAEHD_data.dat').write_bytes(b'dat')
            record = launcher.record_start(model, src, dst)
            self.assertTrue(record and record.is_file(), '要写 .last-training.json')
            payload = json.loads(record.read_text(encoding='utf-8'))
            self.assertEqual(payload['--training-data-src-dir'], str(src))
            with patch.object(launcher, 'find_training_process', return_value=None):
                info, argv = launcher.resume_info(model, 6789)
            self.assertTrue(info['available'], info['reason'])
            self.assertIn(str(src), ' '.join(argv))
            first = record.read_text(encoding='utf-8')
            launcher.record_start(model, src, dst)
            self.assertEqual(record.read_text(encoding='utf-8'), first, '同参数应幂等')
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_pick_active_model_dir_prefers_the_newest_checkpoint(self):
        """看板默认指向 workspace/model，但真正在训的可能是 model_身份C。"""
        import os, shutil, tempfile, time
        from core import checkpoint_stats
        root = tempfile.mkdtemp(prefix='pick_model_')
        try:
            stale = Path(root) / 'model'; stale.mkdir()
            (stale / '身份B_SAEHD_data.dat').write_bytes(b'dat')
            old = time.time() - 3 * 86400
            os.utime(stale / '身份B_SAEHD_data.dat', (old, old))
            active = Path(root) / 'model_身份C'; active.mkdir()
            (active / '身份C_SAEHD_data.dat').write_bytes(b'dat')
            self.assertEqual(checkpoint_stats.pick_active_model_dir(stale), active)
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__=='__main__':main()
