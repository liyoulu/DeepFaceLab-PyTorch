import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class UpstreamPortTests(unittest.TestCase):
    def test_detector_exception_becomes_processing_failed(self):
        from MergeStudio.core import merge_diagnostics as diag
        with patch('MergeStudio.core.detector.pipeline.detect_and_align', side_effect=RuntimeError('detector failed')):
            faces, evidence = diag.detect_evidence(object(), object(), None)
        self.assertEqual(faces, [])
        self.assertEqual(evidence['status'], 'processing_failed')
        self.assertIn('detector failed', evidence['error'])

    def test_nonfinite_diagnostic_record(self):
        from MergeStudio.api.routes_analysis import _json_safe
        self.assertEqual(_json_safe([{'score': float('nan'), 'other': [float('inf'), 2.0]}]),
                         [{'score': None, 'other': [None, 2.0]}])

    def test_backup_respects_configured_limit(self):
        from models.ModelBase import ModelBase
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('01', '02', '03', '04'):
                (root / name).mkdir()
            dummy = SimpleNamespace(_crash_detected=False, _ensure_disk_space=lambda: None,
                                    autobackups_path=root, options={'max_backups': 3},
                                    get_model_filename_list=lambda: [],
                                    get_summary_path=lambda: root / 'missing.txt',
                                    model_data_path=root / 'missing.dat', get_previews=lambda: [])
            with patch('models.ModelBase.pathex.delete_all_files') as delete, \
                 patch('models.ModelBase.pathex.move_all_files'):
                ModelBase.create_backup(dummy)
            delete.assert_called_once_with(root / '03')
            self.assertTrue((root / '04').exists())

    def test_conversion_failure_keeps_process_output(self):
        from MergeStudio.api import routes_project as routes
        class FakeProcess:
            stdout = io.StringIO('[dfm-stage] export\nconversion error\n')
            returncode = 1
            def wait(self, timeout=None):
                return 1
        routes._conversion_jobs['test-failure'] = {'status': 'converting', 'stage': 'load'}
        try:
            with patch('subprocess.Popen', return_value=FakeProcess()):
                routes._run_pth_conversion('test-failure', Path('source.pth'), Path('missing.dfm'))
            result = routes._conversion_jobs['test-failure']
            self.assertEqual(result['status'], 'error')
            self.assertEqual(result['stage'], 'export')
            self.assertIn('conversion error', result['error'])
        finally:
            routes._conversion_jobs.pop('test-failure', None)

    def test_conversion_job_consumes_real_stage_markers(self):
        from MergeStudio.api import routes_project as routes
        class FakeProcess:
            stdout = io.StringIO('[dfm-stage] load\n[dfm-stage] export\n[dfm-stage] write\n')
            returncode = 0
            def wait(self, timeout=None):
                return 0
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'result.dfm'
            output.touch()
            routes._conversion_jobs['test'] = {'status': 'converting', 'stage': 'load'}
            try:
                with patch('subprocess.Popen', return_value=FakeProcess()):
                    routes._run_pth_conversion('test', Path(directory) / 'source.pth', output)
                self.assertEqual(routes._conversion_jobs['test']['stage'], 'write')
                self.assertEqual(routes._conversion_jobs['test']['status'], 'complete')
            finally:
                routes._conversion_jobs.pop('test', None)


if __name__ == '__main__':
    unittest.main()
