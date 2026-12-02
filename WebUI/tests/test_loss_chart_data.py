import pickle
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from WebUI.loss_chart_data import history_payload, checkpoint_payload, anchored_payload
from WebUI.monitor_server import MonitorState


class LossChartDataTests(unittest.TestCase):
    def test_training_append_or_trim_cannot_shift_cached_iteration_labels(self):
        rows = [[.3], [.2], [.1]]
        anchor = rows[-1]
        rows.append([.09])  # Training appended a new row but has not updated its UI cache yet.
        payload = anchored_payload(rows, 100, anchor)
        self.assertEqual([row['step'] for row in payload['records']], [98, 99, 100])
        self.assertEqual(payload['records'][-1]['loss'], [.1])
        rows.pop(0)  # A bounded training history can also trim its first row.
        self.assertEqual(anchored_payload(rows, 100, anchor)['records'][0]['step'], 99)
        self.assertEqual(anchored_payload([[.09]], 100, anchor)['records'], [])

    def test_truncated_history_uses_actual_iterations_and_no_fake_times(self):
        payload = history_payload([[.1, .2], [.11, .21], [float('nan'), .22]], 4100000, limit=2)
        self.assertEqual([row['step'] for row in payload['records']], [4099999, 4100000])
        self.assertTrue(all(row['ts'] is None for row in payload['records']))
        self.assertIsNone(payload['records'][1]['loss'][0])
        self.assertTrue(payload['limited'])

    def test_unknown_iteration_does_not_get_a_fake_offset(self):
        self.assertEqual(history_payload([[.1]], None)['records'], [])
        self.assertEqual(history_payload([[.1], [.2]], 1)['records'], [])

    def test_checkpoint_and_save_annotations(self):
        from core import train_summary
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = Path(directory) / 'unit_SAEHD_data.dat'
            checkpoint.write_bytes(pickle.dumps({'iter': 100, 'loss_base_iter': 97, 'loss_history': [[.3, .4], [.2, .3], [.1, .2]]}))
            train_summary.append(directory, {'iter': 100, 'time': '12:00:00', 'ts': 1000, 'src': .2, 'dst': .3})
            payload = checkpoint_payload(directory)
            self.assertEqual([row['step'] for row in payload['records']], [98, 99, 100])
            self.assertTrue(all(row['ts'] is None for row in payload['records']))
            self.assertEqual(payload['events'][0]['ts'], 1000, 'save time annotates the save, not every historic step')

    def test_legacy_upstream_uses_verified_checkpoint_without_training_restart(self):
        state = MonitorState(upstream='http://127.0.0.1:6789')
        with patch('WebUI.monitor_server.fetch_json', return_value=[] ) as fetch, \
             patch('WebUI.monitor_server.find_training_process', return_value=None), \
             patch('core.checkpoint_stats.resolve_model_dir', return_value='fixture'), \
             patch('WebUI.loss_chart_data.checkpoint_payload', return_value={'records': [], 'source': 'checkpoint'}) as saved:
            self.assertEqual(state.loss_series()['source'], 'checkpoint')
            state.loss_series()
            self.assertEqual(fetch.call_count, 1, 'legacy probing is backed off')
            self.assertEqual(saved.call_count, 2)


if __name__ == '__main__':
    unittest.main()
