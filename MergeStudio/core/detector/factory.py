"""
Face detector and landmarker factory. Reference: Extractor/Extractor.py.
Only the requested backend is imported and constructed; importing every model
made each export worker spend several minutes before the first frame.
"""
import sys
import types
from pathlib import Path

_proj_root = str(Path(__file__).resolve().parent.parent.parent.parent)
if _proj_root not in sys.path:
    sys.path.insert(0, _proj_root)


def _safe_import(module_path, attr=None):
    try:
        import importlib
        module = importlib.import_module(module_path)
        if not attr:
            return module
        value = getattr(module, attr, None)
        # 别处直接 import 子模块（如 modelhub.onnx.TinyMog.TinyMog）后，包上的同名
        # 属性会变成模块对象；沿模块链取到真正的类，避免 create() 去调用一个模块。
        seen = set()
        while isinstance(value, types.ModuleType) and value.__name__ not in seen:
            seen.add(value.__name__)
            try:
                inner = getattr(value, attr, None)
                if inner is None:
                    inner = importlib.import_module(value.__name__ + '.' + attr)
            except Exception:
                return None
            if inner is value:
                return None
            value = inner
        return None if isinstance(value, types.ModuleType) else value
    except Exception:
        return None


class DetectorFactory:
    DETECTORS = {}
    _SPECS = {
        'BlazeFace': ('modelhub.onnx', 'BlazeFace'),
        'CenterFace': ('modelhub.onnx', 'CenterFace'),
        'S3FD': ('modelhub.onnx', 'S3FD'),
        'YoloV5Face': ('modelhub.onnx', 'YoloV5Face'),
        'YoloV8Face': ('modelhub.onnx.YoloV8Face', 'YoloV8Face'),
        'YOLOv8': ('modelhub.onnx.YoloV8Face', 'YoloV8Face'),
        'RetinaFace': ('modelhub.onnx', 'RetinaFace'),
        'RetinaFace_10g': ('modelhub.onnx', 'RetinaFace'),
        'RetinaFace_500m': ('modelhub.onnx', 'RetinaFace'),
        'DamoFD': ('modelhub.onnx', 'DamoFD'),
        'TinyMog': ('modelhub.onnx', 'TinyMog'),
        'ULFD': ('modelhub.onnx', 'ULFD'),
        'MogFace': ('modelhub.onnx', 'MogFace'),
        'MTCNN': ('modelhub.onnx', 'MTCNN'),
        'LightweightFD': ('modelhub.onnx.LightweightFD', 'LightweightFD'),
        'YoloV11nFace': ('modelhub.onnx.YoloV11nFace', 'YoloV11nFace'),
    }

    _RETINAFACE_MODELS = {
        'RetinaFace': 'det_10g',
        'RetinaFace_10g': 'det_10g',
        'RetinaFace_500m': 'det_500m',
    }

    @classmethod
    def _load(cls, name):
        cached = cls.DETECTORS.get(name)
        if cached is not None and not isinstance(cached, types.ModuleType):
            return cached
        spec = cls._SPECS.get(name)
        if spec is None:
            raise ValueError(f"Unsupported detector: {name}. modelhub may not be installed.")
        module_path, class_name = spec
        detector_class = _safe_import(module_path, class_name)
        if detector_class is None:
            raise ValueError(f"Unsupported detector: {name}. modelhub may not be installed.")
        cls.DETECTORS[name] = detector_class
        print(f"[MergeStudio] Detector ready: {name}", flush=True)
        return detector_class

    @classmethod
    def _ensure_loaded(cls):
        for name in cls._SPECS:
            cls._load(name)

    @classmethod
    def create(cls, name: str, device_info):
        detector_class = cls._load(name)
        if name in cls._RETINAFACE_MODELS:
            return detector_class(device_info, model_name=cls._RETINAFACE_MODELS[name])
        return detector_class(device_info)


class LandmarkFactory:
    LANDMARKS = {}
    _SPECS = {
        'insightface-2d106det': ('modelhub.onnx', 'InsightFace2D106'),
        '2DFAN-4': ('modelhub.onnx.FAN', 'FAN'),
        '3DFAN-4': ('modelhub.onnx.FAN', 'FAN'),
        'insightface-3d68': ('modelhub.onnx', 'InsightFace3D68'),
        'Google-mediapipe': ('modelhub.onnx', 'FaceMesh'),
        'OpenSeeFace': ('modelhub.onnx.OpenSeeFace', 'OpenSeeFace'),
        'PFLD': ('modelhub.onnx.PFLD', 'PFLD'),
        'MobileFaceNet': ('modelhub.onnx.MobileFaceNet', 'MobileFaceNet'),
    }

    @classmethod
    def _load(cls, name):
        cached = cls.LANDMARKS.get(name)
        if cached is not None and not isinstance(cached, types.ModuleType):
            return cached
        spec = cls._SPECS.get(name)
        if spec is None:
            raise ValueError(f"Unsupported landmarker: {name}. modelhub may not be installed.")
        module_path, class_name = spec
        landmark_class = _safe_import(module_path, class_name)
        if landmark_class is None:
            raise ValueError(f"Unsupported landmarker: {name}. modelhub may not be installed.")
        cls.LANDMARKS[name] = landmark_class
        print(f"[MergeStudio] Landmarker ready: {name}", flush=True)
        return landmark_class

    @classmethod
    def _ensure_loaded(cls):
        for name in cls._SPECS:
            cls._load(name)

    @classmethod
    def create(cls, name: str, device_info):
        landmark_class = cls._load(name)
        try:
            if name == '3DFAN-4':
                landmarker = landmark_class(device_info, landmarks_3D=True)
            elif name == '2DFAN-4':
                landmarker = landmark_class(device_info, landmarks_3D=False)
            else:
                landmarker = landmark_class(device_info)
            print(f"[MergeStudio] Landmarker loaded: {name}", flush=True)
            return landmarker
        except Exception as e:
            import traceback
            print(f"[MergeStudio] Landmarker {name} create failed: {e}", flush=True)
            traceback.print_exc()
            raise


def get_device_info():
    """Get the first available device for modelhub detectors."""
    from xlib.onnxruntime import get_available_devices_info
    devices = get_available_devices_info()
    if devices:
        return devices[0]
    raise RuntimeError("No available devices found for ONNX Runtime")
