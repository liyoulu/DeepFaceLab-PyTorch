"""Regression: export workers must import only the requested detector/landmarker."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from MergeStudio.core.detector import factory


class _FakeDetector:
    def __init__(self, device_info, **kwargs):
        self.device_info = device_info
        self.kwargs = kwargs


class _FakeLandmarker:
    def __init__(self, device_info, **kwargs):
        self.device_info = device_info
        self.kwargs = kwargs


class LazyFactoryTests(unittest.TestCase):
    def setUp(self):
        factory.DetectorFactory.DETECTORS.clear()
        factory.LandmarkFactory.LANDMARKS.clear()

    def test_s3fd_imports_only_s3fd(self):
        calls = []

        def fake_import(module_path, attr=None):
            calls.append((module_path, attr))
            return _FakeDetector

        with patch.object(factory, '_safe_import', side_effect=fake_import):
            factory.DetectorFactory.create('S3FD', 'cpu')

        self.assertEqual(calls, [('modelhub.onnx', 'S3FD')])
        self.assertEqual(list(factory.DetectorFactory.DETECTORS), ['S3FD'])

    def test_retinaface_alias_keeps_model_variant(self):
        calls = []

        def fake_import(module_path, attr=None):
            calls.append((module_path, attr))
            return _FakeDetector

        with patch.object(factory, '_safe_import', side_effect=fake_import):
            detector = factory.DetectorFactory.create('RetinaFace_500m', 'cpu')

        self.assertEqual(calls, [('modelhub.onnx', 'RetinaFace')])
        self.assertEqual(detector.kwargs['model_name'], 'det_500m')

    def test_landmarker_imports_only_requested_model(self):
        calls = []

        def fake_import(module_path, attr=None):
            calls.append((module_path, attr))
            return _FakeLandmarker

        with patch.object(factory, '_safe_import', side_effect=fake_import):
            factory.LandmarkFactory.create('insightface-2d106det', 'cpu')

        self.assertEqual(calls, [('modelhub.onnx', 'InsightFace2D106')])
        self.assertEqual(list(factory.LandmarkFactory.LANDMARKS), ['insightface-2d106det'])

    def test_3dfan_flag_is_preserved(self):
        def fake_import(module_path, attr=None):
            return _FakeLandmarker

        with patch.object(factory, '_safe_import', side_effect=fake_import):
            landmarker = factory.LandmarkFactory.create('3DFAN-4', 'cpu')

        self.assertTrue(landmarker.kwargs['landmarks_3D'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
