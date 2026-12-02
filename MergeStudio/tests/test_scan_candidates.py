"""The rules of the coverage scan, without a video or a detector: frame tuples in, decisions out."""
import unittest

from MergeStudio.core import scan_candidates as rules


def clip(total, noface=(), unknown=(), cuts=(), strong=None, weak=()):
    """Frame tuples: faces everywhere except the given stretches."""
    strong = strong or {}
    return [((0, 0, 0, 0, None) if index in unknown else
             (1, 0, int(index in weak), int(index in cuts), strong.get(index)) if index in noface else
             (1, 1, 0, int(index in cuts), None))
            for index in range(total)]


def shape(item):
    return item['start'], item['end'], item['kind'], item['suggestion'], item['reason']


class StatusTests(unittest.TestCase):
    def test_every_frame_has_exactly_one_status(self):
        self.assertEqual(rules.status((1, 1, 0, False, None)), 'face')
        self.assertEqual(rules.status((1, 0, 0, False, None)), 'no_face')
        self.assertEqual(rules.status((1, 0, 0, False, 0)), 'no_face')
        self.assertEqual(rules.status((1, 0, 0, False, 2)), 'face')
        self.assertEqual(rules.status((1, 0, 0, False, -1)), 'unknown')
        self.assertEqual(rules.status((0, 0, 0, False, None)), 'unknown')


class CandidateTests(unittest.TestCase):
    def test_long_run_is_suggested_as_original_with_exact_boundaries(self):
        frames = clip(100, noface=range(10, 90), strong={10: 0, 89: 0})
        (item,) = rules.candidates(frames, 10)
        self.assertEqual(shape(item), (10, 89, 'noface', 'original', 'long'))
        self.assertEqual((item['frames'], item['seconds'], item['rechecked']), (80, 8.0, 2))
        self.assertEqual((item['before'], item['after'], item['same_shot']), ('face', 'face', True))

    def test_single_frame_gap_between_faces_is_suggested_for_completion(self):
        (item,) = rules.candidates(clip(100, noface=[50]), 10)
        self.assertEqual(shape(item), (50, 50, 'noface', 'complete', 'dropout'))
        self.assertNotIn('ranges', rules.summary(clip(100, noface=[50]), 10))

    def test_run_just_under_two_seconds_is_not_original(self):
        (item,) = rules.candidates(clip(100, noface=range(40, 59)), 10)
        self.assertEqual(shape(item), (40, 58, 'noface', 'complete', 'dropout'))

    def test_no_suggestion_next_to_a_cut_an_unknown_frame_or_the_clip_end(self):
        def noface(**case):
            return [shape(item) for item in rules.candidates(clip(100, **case), 10) if item['kind'] == 'noface']

        self.assertEqual([noface(noface=range(50, 56), cuts=[cut]) for cut in (50, 56)],
                         [[(50, 55, 'noface', 'confirm', 'cut_edge')]] * 2)
        self.assertEqual([noface(noface=range(50, 56), unknown=[frame]) for frame in (56, 49)],
                         [[(50, 55, 'noface', 'confirm', 'beside_unknown')]] * 2)
        self.assertEqual([noface(noface=stretch) for stretch in (range(0, 6), range(94, 100))],
                         [[(0, 5, 'noface', 'confirm', 'clip_edge')], [(94, 99, 'noface', 'confirm', 'clip_edge')]])

    def test_a_face_from_the_strong_detector_splits_a_run(self):
        found = rules.candidates(clip(100, noface=range(50, 61), strong={55: 1}), 10)
        self.assertEqual([shape(item) for item in found],
                         [(50, 54, 'noface', 'complete', 'dropout'), (56, 60, 'noface', 'complete', 'dropout')])

    def test_a_failed_recheck_makes_the_frame_unknown(self):
        found = rules.candidates(clip(100, noface=range(50, 56), strong={53: -1}), 10)
        self.assertEqual([shape(item) for item in found],
                         [(50, 52, 'noface', 'confirm', 'beside_unknown'),
                          (53, 53, 'unknown', 'original', 'inference_failed'),
                          (54, 55, 'noface', 'confirm', 'beside_unknown')])

    def test_unknown_stretch_is_an_item_that_suggests_original(self):
        (item,) = rules.candidates(clip(100, unknown=range(20, 40)), 10)
        self.assertEqual(shape(item), (20, 39, 'unknown', 'original', 'decode_failed'))
        self.assertEqual(rules.coverage(clip(100, unknown=range(20, 40)))['unknown'], 20)

    def test_undecodable_tail_stays_available_for_review(self):
        frames = clip(100, unknown=range(90, 100), noface=[50])
        self.assertEqual([shape(item) for item in rules.candidates(frames, 10)],
                         [(50, 50, 'noface', 'complete', 'dropout'),
                          (90, 99, 'unknown', 'original', 'decode_failed')])
        self.assertEqual(rules.tail_unknown(frames), (90, 99))
        result = rules.coverage(frames)
        self.assertEqual((result['tail_unknown'], result['unknown'], result['decode_failed']), ((90, 99), 10, 10))

    def test_every_run_is_listed_in_order_including_risks_the_editor_still_reads(self):
        frames = clip(100, noface=[30, *range(40, 70), *range(80, 84)], cuts=[80], strong={40: 0, 69: 0})
        result = rules.summary(frames, 10)
        self.assertEqual([item['frames'] for item in result['candidates']], [1, 30, 4])
        self.assertEqual(result['candidates'][1]['suggestion'], 'original')
        self.assertNotIn('ranges', result)
        self.assertEqual((result['scan_version'], result['total'], result['fps']), (5, 100, 10))


class TrackerTests(unittest.TestCase):
    """fps 10: runs shorter than 20 frames are short, 3 frames guard each end, a spot every 10."""
    NEGATIVE = (True, 0, 0, False)
    FACE = (True, 1, 0, False)

    def test_short_run_is_checked_in_full_once_it_ends(self):
        tracker = rules.Tracker(10)
        due = []
        for index in range(20, 26):
            due += tracker.feed(index, *self.NEGATIVE, 'image%d' % index)
        self.assertEqual([frame for frame, _ in due], [20, 21, 22])
        self.assertEqual(tracker.feed(26, *self.FACE, None), [(23, 'image23'), (24, 'image24'), (25, 'image25')])

    def test_long_run_is_checked_at_both_ends_and_spot_checked_inside(self):
        tracker = rules.Tracker(10)
        checked = []
        for index in range(10, 90):
            checked += [frame for frame, _ in tracker.feed(index, *self.NEGATIVE, None)]
        self.assertEqual(checked, [10, 11, 12, 39, 49, 59, 69, 79, 89])
        self.assertEqual([frame for frame, _ in tracker.feed(90, *self.FACE, None)], [87, 88])
        self.assertFalse(tracker.limited)

    def test_weak_and_cut_adjacent_frames_are_checked_at_once(self):
        tracker = rules.Tracker(10)
        due = []
        for index in range(20, 50):
            weak, cut = index == 35, index == 44
            due += tracker.feed(index, True, 0, int(weak), cut, None)
        self.assertEqual([frame for frame, _ in due], [20, 21, 22, 35, 44, 49])   # 49: the spot at 30 frames

    def test_a_face_found_by_the_strong_detector_ends_the_run(self):
        tracker = rules.Tracker(10)
        for index in range(20, 22):
            tracker.feed(index, *self.NEGATIVE, None)
        self.assertEqual(tracker.feed(22, *self.NEGATIVE, None), [(22, None)])
        self.assertEqual(tracker.strong(1), [])
        self.assertEqual([frame for frame, _ in tracker.feed(23, *self.NEGATIVE, None)], [23])
        self.assertEqual(tracker.feed(24, *self.FACE, None), [])

    def test_an_undecodable_frame_ends_the_run_like_a_face(self):
        tracker = rules.Tracker(10)
        for index in range(20, 25):
            tracker.feed(index, *self.NEGATIVE, 'image%d' % index)
        self.assertEqual([frame for frame, _ in tracker.feed(25, False, 0, 0, False, None)], [23, 24])

    def test_budget_gives_up_the_middle_of_short_runs_before_the_edges(self):
        tracker = rules.Tracker(10, budget=3)
        due = []
        for index in range(20, 30):
            due += tracker.feed(index, *self.NEGATIVE, None)
        due += tracker.feed(30, *self.FACE, None)
        self.assertEqual([frame for frame, _ in due], [20, 21, 22, 27, 28, 29])
        self.assertTrue(tracker.limited)

    def test_baseline_mode_shows_every_negative_frame_to_the_strong_detector(self):
        tracker = rules.Tracker(10, every=True)
        due = []
        for index in range(20, 70):
            due += tracker.feed(index, *self.NEGATIVE, None)
        self.assertEqual([frame for frame, _ in due], list(range(20, 70)))

    def test_flush_reports_the_run_that_reaches_the_end_of_the_file(self):
        tracker = rules.Tracker(10)
        for index in range(20, 25):
            tracker.feed(index, *self.NEGATIVE, 'image%d' % index)
        self.assertEqual(tracker.flush(), [(23, 'image23'), (24, 'image24')])
        self.assertEqual(tracker.flush(), [])


if __name__ == '__main__':
    unittest.main()
