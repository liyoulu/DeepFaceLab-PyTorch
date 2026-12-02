"""The coverage scan end to end on a fake source: no model, no GPU, no real video.

Frames are 8x8 grey images carrying their own index, so the fake detectors "see" a
frame number. What is checked here is the order of work and what comes out of it.
"""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from MergeStudio.core import no_face_scan as scan
from MergeStudio.core.scan_candidates import status


class Capture:
    fps = 10

    def __init__(self, total, failed=()):
        self.total, self.failed, self.index, self.reads, self.seeks = total, set(failed), 0, 0, []

    def isOpened(self):
        return True

    def get(self, field):
        return self.total if field == scan.cv2.CAP_PROP_FRAME_COUNT else self.fps

    def set(self, field, value):
        self.index = int(value)
        self.seeks.append(int(value))
        return True

    def read(self):
        self.reads += 1
        index = self.index
        self.index += 1
        if index in self.failed or index >= self.total:
            return False, None
        return True, np.full((8, 8, 3), index, np.uint8)

    def release(self):
        pass


def light_for(faces, weak=()):
    """Faces and weak boxes by frame number."""
    faces, weak = set(faces), set(weak)

    def detector(images):
        return [(1, 0) if int(image[0, 0, 0]) in faces else (0, 1) if int(image[0, 0, 0]) in weak else (0, 0)
                for image in images]
    return detector


def strong_for(faces, calls=None):
    faces = set(faces)

    def verifier(image):
        index = int(image[0, 0, 0])
        if calls is not None:
            calls.append(index)
        return 1 if index in faces else 0
    return verifier


class Fixture:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.video = self.root / 'clip.mp4'
        self.video.write_bytes(b'video')

    def run(self, capture, detector, verifier, stop=None, **options):
        with patch.object(scan.cv2, 'VideoCapture', return_value=capture):
            return scan.scan_video(str(self.video), stop or threading.Event(), lambda *_: None,
                                   detector, verifier, store=self.root / 'store', **options)


class CoverageScanTests(unittest.TestCase):
    def setUp(self):
        self.fixtures = []

    def fixture(self):
        self.fixtures.append(Fixture())
        return self.fixtures[-1]

    def tearDown(self):
        for fixture in self.fixtures:
            fixture.temp.cleanup()

    def test_every_frame_is_seen_and_a_face_rich_clip_has_no_candidate(self):
        seen = []

        def detector(images):
            seen.extend(int(image[0, 0, 0]) for image in images)
            return [(1, 0)] * len(images)

        result = self.fixture().run(Capture(100), detector, strong_for(set()))
        self.assertEqual(sorted(seen), list(range(100)))
        self.assertEqual(result['candidates'], [])
        self.assertEqual(result['coverage']['decoded'], 100)
        self.assertEqual((result['scan_version'], result['origin']), (5, 'auto_scan'))
        self.assertNotIn('ranges', result)
        self.assertGreater(result['timings']['ratio'], 0)

    def test_a_single_frame_gap_is_kept_and_suggested_for_completion(self):
        calls = []
        result = self.fixture().run(Capture(100), light_for(set(range(100)) - {50}), strong_for(set(), calls))
        (item,) = result['candidates']
        self.assertEqual((item['start'], item['end'], item['frames'], item['suggestion'], item['reason']),
                         (50, 50, 1, 'complete', 'dropout'))
        self.assertEqual(calls, [50])

    def test_a_face_the_strong_detector_sees_trims_the_run_to_its_real_boundary(self):
        calls = []
        misses = light_for(set(range(100)) - set(range(20, 25)))
        result = self.fixture().run(Capture(100), misses, strong_for({24}, calls))
        (item,) = result['candidates']
        self.assertEqual((item['start'], item['end']), (20, 23))
        self.assertEqual(calls, [20, 21, 22, 23, 24])

    def test_long_run_is_suggested_as_original_after_both_ends_were_checked(self):
        calls = []
        misses = light_for(set(range(100)) - set(range(10, 90)))
        result = self.fixture().run(Capture(100), misses, strong_for(set(), calls))
        (item,) = result['candidates']
        self.assertEqual((item['start'], item['end'], item['seconds'], item['suggestion']), (10, 89, 8.0, 'original'))
        self.assertEqual(item['rechecked'], 11)
        self.assertEqual(calls[:3], [10, 11, 12])
        self.assertEqual(calls[-2:], [87, 88])
        self.assertNotIn('ranges', result)

    def test_undecodable_block_in_the_middle_is_unknown_and_the_scan_goes_on(self):
        capture = Capture(100, failed=range(20, 40))
        result = self.fixture().run(capture, light_for(set(range(100))), strong_for(set()))
        (item,) = result['candidates']
        self.assertEqual((item['start'], item['end'], item['kind'], item['suggestion'], item['reason']),
                         (20, 39, 'unknown', 'original', 'decode_failed'))
        self.assertEqual(result['coverage']['decode_failed'], 20)
        self.assertEqual(result['coverage']['decoded'], 80)
        self.assertIsNone(result['coverage']['tail_unknown'])

    def test_undecodable_tail_remains_unknown(self):
        result = self.fixture().run(Capture(100, failed=range(90, 100)), light_for(set(range(100))), strong_for(set()))
        self.assertEqual(result['candidates'], [])
        self.assertEqual(result['coverage']['tail_unknown'], (90, 99))
        self.assertEqual(result['coverage']['unknown'], 10)

    def test_a_source_without_a_single_readable_frame_is_an_error(self):
        with self.assertRaises(ValueError):
            self.fixture().run(Capture(100, failed=range(100)), light_for(set()), strong_for(set()))

    def test_a_failing_light_detector_leaves_its_frames_unknown(self):
        def detector(images):
            if any(int(image[0, 0, 0]) >= 40 for image in images):
                raise RuntimeError('session stopped')
            return [(1, 0)] * len(images)

        result = self.fixture().run(Capture(64), detector, strong_for(set()))
        kinds = {(item['start'], item['end'], item['kind'], item['reason']) for item in result['candidates']}
        self.assertIn((40, 63, 'unknown', 'inference_failed'), kinds)
        self.assertEqual(result['coverage']['strong_failed'], 24)

    def test_cancel_keeps_evidence_and_the_next_scan_continues(self):
        fixture, stop = self.fixture(), threading.Event()

        def stop_midway(images):
            if any(int(image[0, 0, 0]) >= 40 for image in images):
                stop.set()
            return [(1, 0)] * len(images)

        with self.assertRaises(scan.ScanCancelled):
            fixture.run(Capture(100), stop_midway, strong_for(set()), stop)
        again = Capture(100)
        result = fixture.run(again, light_for(set(range(100)) - {60}), strong_for(set()))
        self.assertEqual([(item['start'], item['end']) for item in result['candidates']], [(60, 60)])
        self.assertLess(again.reads, 70)        # it picked up where the first scan stopped
        self.assertFalse(result['cached'])

    def test_a_finished_scan_is_read_back_without_decoding(self):
        fixture, first = self.fixture(), Capture(100)
        result = fixture.run(first, light_for(set(range(100))), strong_for(set()))
        self.assertFalse(result['cached'])
        second = Capture(100)

        def never(images):
            raise AssertionError('the detector ran on a cached scan')

        cached = fixture.run(second, never, never)
        self.assertTrue(cached['cached'])
        self.assertEqual(cached['candidates'], result['candidates'])
        self.assertLessEqual(second.reads, 1)

    def test_the_scan_waits_while_the_preview_is_busy(self):
        release, clock = threading.Event(), {}

        def detector(images):
            clock.setdefault('first', time.monotonic())
            return [(1, 0)] * len(images)

        threading.Timer(.15, release.set).start()
        began = time.monotonic()
        self.fixture().run(Capture(64), detector, strong_for(set()), gate=lambda: not release.is_set())
        self.assertGreaterEqual(clock['first'] - began, .1)

    def test_the_editor_job_reads_the_cached_scan_flag_and_passes_the_gate(self):
        fixture = self.fixture()
        result = {'total': 4, 'fps': 10, 'candidates': [], 'coverage': {}, 'ranges': [], 'cached': False}

        def finish(job):
            limit = time.monotonic() + 3
            while time.monotonic() < limit:
                state = service.status(job['id'])
                if state['status'] != 'running':
                    return state
                threading.Event().wait(.01)
            self.fail('scan did not finish')

        service = scan.NoFaceScanner()
        with patch.object(scan, 'scan_video', return_value=dict(result, cached=True)) as own:
            self.assertTrue(finish(service.start(fixture.video, fixture.root / 'cache'))['result']['cached'])
            own.assert_called_once()
            self.assertEqual(own.call_args.kwargs, {'verify_long': True})
            service.gate = lambda: True
            finish(service.start(fixture.video, fixture.root / 'cache'))
            self.assertEqual(own.call_args.kwargs, {'gate': service.gate, 'verify_long': True})

    def test_resuming_inside_a_short_run_redoes_it_from_its_start(self):
        fixture, stop = self.fixture(), threading.Event()
        misses = light_for(set(range(100)) - set(range(40, 100)))

        def stop_midway(images):
            if any(int(image[0, 0, 0]) >= 40 for image in images):
                stop.set()
            return misses(images)

        with self.assertRaises(scan.ScanCancelled):
            fixture.run(Capture(100), stop_midway, strong_for(set()), stop)
        calls, again = [], Capture(100)
        result = fixture.run(again, light_for(set(range(100)) - set(range(40, 46))), strong_for(set(), calls))
        (item,) = result['candidates']
        self.assertEqual((item['start'], item['end'], item['suggestion']), (40, 45, 'complete'))
        self.assertEqual(again.seeks[0], 40)          # back to where the interrupted run began
        self.assertEqual(calls, [43, 44, 45])         # the first three kept their earlier result
        self.assertFalse(result['cached'])

    def test_statuses_after_a_scan_match_the_stored_evidence(self):
        fixture = self.fixture()
        result = fixture.run(Capture(100), light_for(set(range(100)) - {50}), strong_for(set()))
        from MergeStudio.core.scan_evidence import Evidence
        from MergeStudio.core.project_document import fingerprint
        with Evidence(fingerprint(fixture.video), fixture.root / 'store') as evidence:
            rows = evidence.frames(100)
        self.assertEqual([status(row) for row in rows[49:52]], ['face', 'no_face', 'face'])
        self.assertEqual(rows[50], (1, 0, 0, 0, 0))
        self.assertEqual([item['start'] for item in result['candidates']], [50])


if __name__ == '__main__':
    unittest.main()
