# -*- coding: utf-8 -*-
"""曲线历史上限：裁剪只丢头部，base 要跟着走，绝对迭代号必须能换算成窗口下标。"""
import unittest

from core import loss_window


class TrimTests(unittest.TestCase):
    def test_under_the_cap_is_untouched(self):
        history = [[float(i)] for i in range(10)]
        self.assertEqual(loss_window.trim(history, 0, keep=20), 0)
        self.assertEqual(len(history), 10)

    def test_over_the_cap_drops_the_head_and_advances_the_base(self):
        history = [[float(i)] for i in range(25)]
        base = loss_window.trim(history, 100, keep=20)
        self.assertEqual(base, 105, '丢了 5 行，base 就要加 5')
        self.assertEqual(len(history), 20)
        self.assertEqual(history[0], [5.0], '留下的必须是最新 20 行')
        self.assertEqual(history[-1], [24.0])

    def test_repeated_trim_keeps_base_and_length_consistent(self):
        history, base = [], 0
        for i in range(1000):
            history.append([float(i)])
            base = loss_window.trim(history, base, keep=50)
        self.assertEqual(len(history), 50)
        self.assertEqual(base, 950)
        self.assertEqual(base + len(history), 1000, 'base + len 必须等于已训练的迭代数')

    def test_keep_is_clamped_to_at_least_one_row(self):
        history = [[1.0], [2.0], [3.0]]
        self.assertEqual(loss_window.trim(history, 0, keep=0), 2)
        self.assertEqual(history, [[3.0]])


class SliceTests(unittest.TestCase):
    def test_inside_the_window_maps_by_base(self):
        # 窗口覆盖 iter 1000..1999（base=1000, len=1000）
        self.assertEqual(loss_window.window_slice(1500, 1600, 1000, 1000), (500, 600))

    def test_save_point_before_the_window_is_clamped_to_zero(self):
        self.assertEqual(loss_window.window_slice(700, 1600, 1000, 1000), (0, 600))

    def test_interval_entirely_before_the_window_is_empty(self):
        self.assertEqual(loss_window.window_slice(100, 900, 1000, 1000), (0, 0))

    def test_end_beyond_the_stored_rows_is_clamped(self):
        # 实际不会出现（base+len 恒等于已训练轮数），这里只钉住不变式：绝不返回 lo>hi
        self.assertEqual(loss_window.window_slice(1800, 2000, 1000, 500), (800, 800))

    def test_negative_and_zero_length_are_safe(self):
        self.assertEqual(loss_window.window_slice(0, 0, 0, 0), (0, 0))
        self.assertEqual(loss_window.window_slice(-5, 3, 0, 10), (0, 3))


class SimulatedRunTests(unittest.TestCase):
    """跑一遍「每轮 append + 每轮裁剪」，逐次核对切片拿到的正是应得那几行。"""

    def test_save_interval_mean_always_covers_the_right_rows(self):
        keep = 100
        history, base, save_iter = [], 0, 0
        for it in range(1, 1001):
            history.append([float(it)])          # 第 it 轮写入 [it]
            base = loss_window.trim(history, base, keep=keep)
            if it % 30 == 0:                     # 每 30 轮相当于一次保存
                lo, hi = loss_window.window_slice(save_iter, it, base, len(history))
                rows = history[lo:hi]
                self.assertTrue(rows, f'iter={it} 的保存区间不该是空的')
                # 区间是 [save_iter, it)：此刻 history 长度就是 it，下标 it-1 = 第 it 轮，
                # 所以覆盖的是第 save_iter+1 .. it 轮（含当前这轮，与改前的切片一致）
                low = max(save_iter + 1, base + 1)
                expect = [[float(k)] for k in range(low, it + 1)]
                self.assertEqual(rows, expect, f'iter={it} 的区间边界错位')
                save_iter = it

    def test_long_save_interval_degrades_to_the_whole_window(self):
        keep, base, history = 50, 0, []
        for it in range(1, 201):
            history.append([float(it)])
            base = loss_window.trim(history, base, keep=keep)
        # 从第 1 轮一直没保存过：区间早于窗口，拿窗口全部而不是崩
        lo, hi = loss_window.window_slice(1, 201, base, len(history))
        self.assertEqual((lo, hi), (0, 50))


if __name__ == '__main__':
    unittest.main()
