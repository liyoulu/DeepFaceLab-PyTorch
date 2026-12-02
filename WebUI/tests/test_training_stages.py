# -*- coding: utf-8 -*-
"""阶段账本：参数变了才切阶段，同一阶段只记 relative-to-previous 的开关。"""
import json
import tempfile
import unittest
from pathlib import Path

from WebUI import training_stages as stages

OPTIONS = {'model_name': 'Test_SAEHD', 'resolution': 256, 'archi': 'liae-ud',
           'lr': 5e-05, 'random_warp': False, 'gan_power': 0.0, 'max_backups': 10}
SETTINGS = {'settings_src': {'loader': {'batch_size': 4},
            'output_sample_types': [{'ct_mode': 'rct', 'warp': False}]}}
BIGGER_BATCH = {'settings_src': {'loader': {'batch_size': 8},
                'output_sample_types': [{'ct_mode': 'rct', 'warp': False}]}}


class StageTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        stages.configure(self.folder.name)
        self.now = 1000.0

    def tearDown(self):
        stages.configure(None)
        self.folder.cleanup()

    def tick(self, seconds=10):
        self.now += seconds

    def test_same_options_stay_in_one_stage_even_after_a_break(self):
        first = stages.observe(100, OPTIONS, SETTINGS, now=self.now)
        self.assertEqual((first['index'], first['iters']), (1, 1))
        self.tick()
        self.assertEqual(stages.observe(200, OPTIONS, SETTINGS, now=self.now)['index'], 1)
        # 停了很久再开：参数没变，仍是同一个阶段，只多记一次 run
        self.tick(3600)
        again = stages.observe(300, OPTIONS, SETTINGS, now=self.now)
        self.assertEqual((again['index'], again['runs'], again['iters']), (1, 2, 201))

    def test_changed_option_opens_a_stage_that_only_records_the_toggle(self):
        stages.observe(100, OPTIONS, SETTINGS, now=self.now)
        self.tick()
        stages.observe(500, OPTIONS, SETTINGS, now=self.now)
        self.tick()
        changed = dict(OPTIONS, lr=2.5e-05)
        stage = stages.observe(501, changed, SETTINGS, now=self.now)
        self.assertEqual(stage['index'], 2)
        self.assertEqual(stage['changed'], {'lr': [5e-05, 2.5e-05]})
        self.tick()
        self.assertEqual(stages.observe(901, changed, SETTINGS, now=self.now)['iters'], 401)

        stored = json.loads((Path(self.folder.name) / stages.FILENAME).read_text(encoding='utf-8'))
        rows = stored['models']['Test_SAEHD']['stages']
        self.assertIn('lr', rows[0]['params'], 'first stage keeps the full baseline')
        self.assertEqual(rows[0]['params']['batch_size'], 4)
        self.assertNotIn('params', rows[1], 'later stages only keep the toggle')

    def test_sampling_settings_that_change_training_also_open_a_stage(self):
        stages.observe(100, OPTIONS, SETTINGS, now=self.now)
        self.tick()
        stages.observe(400, OPTIONS, SETTINGS, now=self.now)      # 这一段先真的练过
        self.tick()
        stage = stages.observe(401, OPTIONS, BIGGER_BATCH, now=self.now)
        self.assertEqual(stage['index'], 2)
        self.assertEqual(stage['changed'], {'batch_size': [4, 8]})

    def test_save_bookkeeping_is_not_a_stage(self):
        stages.observe(100, OPTIONS, SETTINGS, now=self.now)
        self.tick()
        self.assertEqual(stages.observe(200, dict(OPTIONS, max_backups=3), SETTINGS,
                                        now=self.now)['index'], 1)

    def test_two_changes_without_a_single_iteration_leave_no_empty_stage(self):
        stages.observe(100, OPTIONS, SETTINGS, now=self.now)
        self.tick()
        stages.observe(400, OPTIONS, SETTINGS, now=self.now)
        self.tick()
        on = dict(OPTIONS, random_warp=True)
        self.assertEqual(stages.observe(401, on, SETTINGS, now=self.now)['index'], 2)
        self.tick(1)
        # 一个 iter 都没练就又改回去：这一段被就地覆盖，不留空阶段
        off = stages.observe(401, OPTIONS, SETTINGS, now=self.now)
        self.assertEqual(off['index'], 2, 'an untouched stage must be replaced, not stacked')
        self.assertEqual(off['changed'], {})

    def test_full_params_are_replayed_from_the_baseline(self):
        stages.observe(100, OPTIONS, SETTINGS, now=self.now)
        self.tick()
        stages.observe(200, OPTIONS, SETTINGS, now=self.now)
        self.tick()
        stages.observe(201, dict(OPTIONS, lr=2.5e-05), SETTINGS, now=self.now)
        self.tick()
        stages.observe(300, dict(OPTIONS, lr=2.5e-05), SETTINGS, now=self.now)
        self.tick()
        stages.observe(301, dict(OPTIONS, lr=2.5e-05, masked_training=True),
                       BIGGER_BATCH, now=self.now)
        rows = stages.stages('Test_SAEHD')
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[2]['params']['lr'], 2.5e-05)
        self.assertTrue(rows[2]['params']['masked_training'])
        self.assertEqual(rows[2]['params']['batch_size'], 8)
        self.assertEqual([row['iters'] for row in rows], [101, 100, 1])

    def test_corrupt_ledger_never_breaks_the_monitor(self):
        (Path(self.folder.name) / stages.FILENAME).write_text('{not json', encoding='utf-8')
        stages.configure(self.folder.name)
        self.assertEqual(stages.summary(), {'status': 'pending'})
        self.assertEqual(stages.stages(), [])

    def test_missing_iteration_or_options_is_ignored(self):
        self.assertIsNone(stages.observe(0, OPTIONS, SETTINGS, now=self.now))
        self.assertIsNone(stages.observe(10, {}, SETTINGS, now=self.now))
        self.assertEqual(stages.summary(), {'status': 'pending'})


if __name__ == '__main__':
    unittest.main()
