"""No model/GPU required. The first six cases pin the sampling scan (version 4) that full
coverage replaced, so the evaluation can keep comparing against it; the rest cover the
job class: reuse, waiting, cancellation and the result cache."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from MergeStudio.core import no_face_scan as scan
from MergeStudio.core import no_face_scan_legacy as legacy


class Capture:
    def __init__(self, fail_at=None):
        self.index, self.fail_at, self.closed = 0, fail_at, False
    def isOpened(self): return True
    def get(self, field): return 100 if field == scan.cv2.CAP_PROP_FRAME_COUNT else 10
    def set(self, field, value):
        self.index = int(value)
        return True
    def read(self):
        index = self.index
        self.index += 1
        return (False, None) if index == self.fail_at else (True, np.full((1, 1), index))
    def grab(self):
        index = self.index
        self.index += 1
        return index != self.fail_at
    def release(self): self.closed = True


class Detector:
    def extract(self, image, **kwargs):
        index = int(image[0, 0])
        if index == 50: raise ValueError('detection failed')
        return [[]] if 10 <= index < 90 else [[(0, 0, 10, 10)]]


class EmptyVerifier:
    def extract(self,image,**kwargs):return [[]]


class NoFaceTests(unittest.TestCase):
    def test_long_candidate_checks_interior_frames_and_preserves_failures(self):
        from MergeStudio.core.scan_candidates import candidates
        from MergeStudio.core.scan_evidence import Evidence

        frames = [(1, int(frame < 10 or frame >= 90), 0, 0, None) for frame in range(100)]
        calls = []
        def verify(image):
            frame = int(image[0, 0])
            calls.append(frame)
            if frame == 65:
                raise RuntimeError('inference failed')
            return int(frame == 40)

        with tempfile.TemporaryDirectory() as directory, Evidence('fixture', directory) as evidence:
            scan._verify_long_candidates(Capture(), frames, 10, verify, evidence, lambda: None, lambda *_: None)
            self.assertEqual(calls, list(range(10, 90)))
            self.assertEqual(evidence.frames(100)[65][4], -1)
            self.assertEqual([(item['start'], item['end'], item['kind']) for item in candidates(frames, 10)],
                             [(10, 39, 'noface'), (41, 64, 'noface'), (65, 65, 'unknown'),
                              (66, 89, 'noface')])

    def test_secondary_detector_or_existing_evidence_vetoes_false_no_face(self):
        class Verifier:
            def extract(self,image,**kwargs):
                return [[(0,0,10,10)]]
        with patch.object(scan.cv2,'VideoCapture',side_effect=lambda _:Capture()):
            result=legacy.scan_video('fixture',threading.Event(),lambda *args:None,Detector(),verifier=Verifier())
        self.assertEqual(result['ranges'],[])
        with patch.object(scan.cv2,'VideoCapture',side_effect=lambda _:Capture()):
            result=legacy.scan_video('fixture',threading.Event(),lambda *args:None,Detector(),
                                   verifier=EmptyVerifier(),known_faces=set(range(100)))
        self.assertEqual(result['ranges'],[])

    def test_short_detection_dropouts_never_become_original(self):
        class BriefMiss:
            def extract(self,image,**kwargs):
                return [[]] if 30<=int(image[0,0])<42 else [[(0,0,10,10)]]
        with patch.object(scan.cv2,'VideoCapture',side_effect=lambda _:Capture()):
            result=legacy.scan_video('fixture',threading.Event(),lambda *args:None,BriefMiss(),verifier=EmptyVerifier())
        self.assertEqual(result['ranges'],[])

    def test_unknown_and_guard_frames_are_not_protected(self):
        cap = Capture()
        with patch.object(scan.cv2, 'VideoCapture', side_effect=[cap, Capture()]):
            result = legacy.scan_video('fixture', threading.Event(), lambda *args: None, Detector(),verifier=EmptyVerifier())
        self.assertEqual(result['ranges'], [{'start': 13, 'end': 46}, {'start': 54, 'end': 86}])
        self.assertEqual(result['unknown'], 1)
        self.assertTrue(cap.closed)

    def test_decode_failure_leaves_remainder_unknown(self):
        with patch.object(scan.cv2, 'VideoCapture', side_effect=lambda _: Capture(fail_at=20)):
            result = legacy.scan_video('fixture', threading.Event(), lambda *args: None, Detector(),verifier=EmptyVerifier())
        self.assertEqual(result['ranges'], [])
        self.assertEqual(result['unknown'], 80)

    def test_sampling_limits_work_but_unsampled_face_is_not_protected(self):
        class FaceBetweenSamples:
            calls = 0
            def extract(self, image, **kwargs):
                self.calls += 1
                frame = int(image[0, 0])
                return [[(0, 0, 10, 10)]] if frame < 50 or frame == 76 else [[]]
        detector = FaceBetweenSamples()
        with patch.object(scan.cv2, 'VideoCapture', side_effect=lambda _: Capture()):
            result = legacy.scan_video('fixture', threading.Event(), lambda *args: None, detector, verifier=EmptyVerifier())
        self.assertEqual(result['ranges'], [{'start': 53, 'end': 72}, {'start': 80, 'end': 99}])
        self.assertLess(detector.calls, 80)

    def test_face_rich_clip_finishes_screening_without_dense_pass(self):
        class FacesEverywhere:
            calls = 0
            def extract(self, image, **kwargs):
                self.calls += 1
                return [[(0, 0, 10, 10)]]
        detector = FacesEverywhere()
        with patch.object(scan.cv2, 'VideoCapture', return_value=Capture()) as opened:
            result = legacy.scan_video('fixture', threading.Event(), lambda *args: None, detector, verifier=EmptyVerifier())
        self.assertEqual(result['ranges'], [])
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(detector.calls, 7)

    def test_cancel_closes_source_without_a_result(self):
        stopped = threading.Event(); stopped.set()
        cap = Capture()
        with patch.object(scan.cv2, 'VideoCapture', return_value=cap), self.assertRaises(scan.ScanCancelled):
            legacy.scan_video('fixture', stopped, lambda *args: None, Detector(),verifier=EmptyVerifier())
        self.assertTrue(cap.closed)

    def test_same_source_reuses_active_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / 'clip.mp4'
            video.write_bytes(b'video')
            started = threading.Event()

            def worker(path, stop, progress, known_faces=None):
                started.set()
                stop.wait(2)
                raise scan.ScanCancelled()

            service = scan.NoFaceScanner(scan=worker)
            first = service.start(video, root / 'cache')
            try:
                self.assertTrue(started.wait(1))
                second = service.start(video, root / 'cache')
                self.assertEqual(second['id'], first['id'])
                self.assertEqual(second['status'], 'running')
            finally:
                service.cancel(first['id'])

    def test_forget_scan_resets_only_validated_source_evidence_and_invalidates_preview(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from MergeStudio.api.routes_timeline import router
        from MergeStudio.core import scan_evidence, project_document

        app = FastAPI()
        app.include_router(router)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / 'clip.mp4'
            video.write_bytes(b'video')
            key = project_document.fingerprint(video)
            service = scan.NoFaceScanner()
            with patch.object(scan_evidence, 'root', return_value=root), patch.object(scan, 'scanner', service), \
                    patch('MergeStudio.core.sequence_preview.invalidate_scan_results') as invalidate:
                with scan_evidence.Evidence(key) as evidence:
                    evidence.add([(0, 1, 0, 0, 0, 0)])
                    evidence.note('long_verified', 1)
                with TestClient(app) as client:
                    url = '/timeline/no-face-scan/forget'
                    payload = {'video_path': str(video), 'fingerprint': key}
                    self.assertEqual(client.post(url, json=dict(payload, fingerprint='old')).status_code, 409)
                    service.job = dict(status='running', video_path=str(video.resolve()))
                    self.assertEqual(client.post(url, json=payload).status_code, 409)
                    service.job = None
                    invalidate.assert_not_called()
                    response = client.post(url, json=payload)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json(), {'forgotten': True})
                    self.assertEqual(client.post(url, json=payload).json(), {'forgotten': False})
                    invalidate.assert_called_once()
                with scan_evidence.Evidence(key) as evidence:
                    self.assertEqual(evidence.frames(1), [None])
                    self.assertIsNone(evidence.note('long_verified'))

    def test_lower_priority_detection_waits_for_a_scan_and_can_be_cancelled(self):
        from MergeStudio.core import analysis_jobs
        stop = threading.Event()
        with patch.object(scan.scanner, 'running', side_effect=[True, False]), patch.object(stop, 'wait', return_value=False) as wait:
            analysis_jobs.check(stop)
            wait.assert_called_once_with(.25)
        stop.set()
        with patch.object(scan.scanner, 'running', return_value=True), self.assertRaises(analysis_jobs.Cancelled):
            analysis_jobs.check(stop)

    def test_completed_cache_tracks_source_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); video = root / 'clip.mp4'; video.write_bytes(b'video')
            result = {'total': 100, 'fps': 10, 'unknown': 0, 'ranges': [{'start': 10, 'end': 80}]}
            calls = []
            def worker(*args, **options):
                calls.append(1)
                return dict(result)
            # A scan function of its own (people observations) uses the result cache;
            # the editor's scan keeps per-frame evidence instead, covered in test_face_coverage.
            service = scan.NoFaceScanner(scan=worker)
            def finish(job):
                limit = time.monotonic() + 3
                while time.monotonic() < limit:
                    status = service.status(job['id'])
                    if status['status'] != 'running': return status
                    threading.Event().wait(.01)
                self.fail('scan did not finish')
            first = finish(service.start(video, root / 'cache'))
            second = finish(service.start(video, root / 'cache'))
            self.assertEqual(first['status'], 'complete')
            self.assertTrue(second['result']['cached'])
            self.assertEqual(len(calls), 1)
            video.write_bytes(b'changed video')
            third = finish(service.start(video, root / 'cache'))
            self.assertFalse(third['result']['cached'])
            self.assertEqual(len(calls), 2)


if __name__ == '__main__': unittest.main()
