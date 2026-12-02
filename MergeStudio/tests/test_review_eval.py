"""The acceptance numbers of the evaluation tool, on hand-made scans and labels."""
import unittest

from MergeStudio.tools import review_eval as tool


def run(candidates, device='cuda', ratio=.21, statuses=None):
    return dict(candidates=candidates, device=device,
                timings=dict(total=80.0, ratio=ratio),
                statuses=tool.encode(statuses or ['face'] * 1000))


def item(start, end, suggestion, kind='noface'):
    return dict(start=start, end=end, frames=end - start + 1, kind=kind, suggestion=suggestion)


def label(start, end, kind):
    return dict(start=start, end=end, frames=end - start + 1, label=kind)


class MeasureTests(unittest.TestCase):
    def test_numbers_on_a_hand_made_scan(self):
        scan = run([item(10, 89, 'original'), item(120, 120, 'complete'), item(300, 309, 'complete'),
                    item(400, 409, 'original'), item(500, 519, 'original'), item(600, 610, 'original', 'unknown')])
        found = tool.measure(scan, [label(10, 89, 'noface'), label(120, 120, 'flash'), label(200, 204, 'flash'),
                                    label(300, 309, 'noface'), label(310, 319, 'noface'), label(402, 410, 'flash')])
        self.assertEqual((found['candidates'], found['suggested'], found['unlabelled']), (5, 5, 1))
        self.assertEqual(found['suggestion_accuracy'], .5)         # two of four labelled suggestions pointed right
        self.assertEqual(found['missed_flashes'], [dict(start=200, end=204)])
        self.assertEqual(found['missed_noface'], [dict(start=310, end=319)])
        self.assertEqual(found['wrong_direction'], dict(original_on_flash=[[400, 409]], complete_on_noface=[[300, 309]]))
        # A stretch that could not be decoded is not a no-face candidate and is not counted here.
        self.assertEqual(found['boundary'], dict(median=0, max=2))
        self.assertTrue(found['time']['within_budget'])

    def test_a_perfect_scan_and_the_budget_line(self):
        perfect = tool.measure(run([item(10, 89, 'original'), item(120, 120, 'complete')]),
                               [label(10, 89, 'noface'), label(120, 120, 'flash')])
        self.assertEqual((perfect['suggestion_accuracy'], perfect['missed_flashes'], perfect['missed_noface'],
                          perfect['boundary']), (1.0, [], [], dict(median=0, max=0)))
        slow = tool.measure(run([item(10, 89, 'original')], ratio=.36), [label(10, 89, 'noface')])
        self.assertFalse(slow['time']['within_budget'])
        cheap = tool.measure(run([item(10, 89, 'original')], device='cpu', ratio=.36), [label(10, 89, 'noface')])
        self.assertTrue(cheap['time']['within_budget'])

    def test_without_labels_only_the_time_is_known(self):
        found = tool.measure(run([item(10, 89, 'original')]), [])
        self.assertIsNone(found['suggestion_accuracy'])
        self.assertIsNone(found['boundary'])
        self.assertEqual(found['unlabelled'], 1)

    def test_a_candidate_counts_for_a_label_only_when_it_covers_half_of_it(self):
        # The label is 100 frames, the candidate 30: the label is still reported as missed,
        # while the candidate is judged (and its far end is 70 frames short).
        found = tool.measure(run([item(10, 39, 'original')]), [label(10, 109, 'noface')])
        self.assertEqual(found['missed_noface'], [dict(start=10, end=109)])
        self.assertEqual((found['unlabelled'], found['suggestion_accuracy']), (0, 1.0))
        # Two candidates that together cover it clear the label, and both ends are measured.
        found = tool.measure(run([item(10, 59, 'original'), item(60, 109, 'original')]), [label(10, 109, 'noface')])
        self.assertEqual(found['missed_noface'], [])
        self.assertEqual((found['suggestion_accuracy'], found['boundary']), (1.0, dict(median=25.0, max=50)))


class CompareTests(unittest.TestCase):
    def test_statuses_are_kept_as_runs(self):
        statuses = ['face', 'face', 'no_face', 'unknown', 'unknown', 'face']
        self.assertEqual(tool.encode(statuses), [['F', 2], ['N', 1], ['U', 2], ['F', 1]])
        self.assertEqual(tool.decode(tool.encode(statuses)), ['F', 'F', 'N', 'U', 'U', 'F'])

    def test_disagreement_and_boundary_against_the_baseline(self):
        risk = run([item(10, 19, 'complete'), item(100, 104, 'complete')],
                   statuses=['face'] * 10 + ['no_face'] * 10 + ['face'] * 980)
        base = run([item(10, 21, 'complete'), item(102, 104, 'complete')],
                   statuses=['face'] * 10 + ['no_face'] * 12 + ['face'] * 978)
        self.assertEqual(tool.disagree(risk, base), [20, 21])
        self.assertEqual(tool.boundary_against(risk, base), dict(median=1.0, max=2))

    def test_the_legacy_scan_is_reported_by_time_only(self):
        log = dict(runs={'legacy': dict(ranges=[dict(start=1, end=2)], unknown=0,
                                        timings=dict(total=54.0, ratio=.14))})
        self.assertEqual(tool.report(log, [])['legacy'],
                         dict(time=dict(total=54.0, ratio=.14, device='cpu'), stretches=1, unknown_frames=0))


if __name__ == '__main__':
    unittest.main()
