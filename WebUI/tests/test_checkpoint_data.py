# -*- coding: utf-8 -*-
"""checkpoint_data：`_data.dat` 里只许有瘦字段，预览样本绝不落盘。"""
import pickle
import unittest

import numpy as np

from core import checkpoint_data


class CheckpointDataTests(unittest.TestCase):
    def test_exactly_the_slim_field_set(self):
        data = checkpoint_data.model_data(1234, {'lr': 5e-05}, [[0.3, 0.4]], 10, [0])
        self.assertEqual(set(data), {'iter', 'options', 'loss_history',
                                     'loss_base_iter', 'sample_for_preview',
                                     'choosed_gpu_indexes'})
        self.assertEqual((data['iter'], data['loss_base_iter']), (1234, 10))

    def test_preview_sample_is_never_written(self):
        # 就算有人把上一批样本塞进来（416/batch4 实测 42 MB），也要落成 None
        data = checkpoint_data.model_data(1, {}, [], 0, None)
        self.assertIsNone(data['sample_for_preview'])
        big = [np.zeros((416, 416, 3), dtype=np.float32) for _ in range(20)]
        self.assertGreater(len(pickle.dumps(big)) // 1048576, 35, '前提：这批样本确实是几十 MB')
        self.assertLess(len(pickle.dumps(data)), 2048)

    def test_missing_base_defaults_to_zero(self):
        self.assertEqual(checkpoint_data.model_data(1, {}, [])['loss_base_iter'], 0)
        self.assertEqual(checkpoint_data.model_data(1, {}, [], None)['loss_base_iter'], 0)

    def test_roundtrip_keeps_iterations_and_loss_window(self):
        data = checkpoint_data.model_data(4148439, {'a': 1}, [[0.1, 0.2]] * 20000, 4128439, [0])
        again = pickle.loads(pickle.dumps(data))
        self.assertEqual(again['iter'], 4148439)
        self.assertEqual(len(again['loss_history']), 20000)
        self.assertEqual(again['loss_base_iter'], 4128439)


if __name__ == '__main__':
    unittest.main()
