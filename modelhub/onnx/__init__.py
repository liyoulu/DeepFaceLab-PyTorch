"""
ONNX 模型库 —— 按需导入。

访问模型类时才导入对应模块，单个模型缺失不影响其他模型或程序启动。
已登记模型见 `modelhub.onnx.__all__`。
"""
import importlib

# (导出名, 模块路径, 类名)
_MODELS = [
    ('ArcFace',          'modelhub.onnx.ArcFace.ArcFace',                    'ArcFace'),
    ('BlazeFace',        'modelhub.onnx.BlazeFace.BlazeFace',                'BlazeFace'),
    ('CenterFace',       'modelhub.onnx.CenterFace.CenterFace',              'CenterFace'),
    ('FastFaceAlign',    'modelhub.onnx.FastFaceAlign.FastFaceAlign',        'FastFaceAlign'),
    ('DamoFD',           'modelhub.onnx.DamoFD.DamoFD',                      'DamoFD'),
    ('FAN',              'modelhub.onnx.FAN.FAN',                            'FAN'),
    ('FaceEnhancer',     'modelhub.onnx.FaceEnhancer.FaceEnhancer',          'FaceEnhancer'),
    ('FaceMesh',         'modelhub.onnx.FaceMesh.FaceMesh',                  'FaceMesh'),
    ('GenderAge',        'modelhub.onnx.GenderAge.GenderAge',                'GenderAge'),
    ('InsightFace2D106', 'modelhub.onnx.InsightFace2d106.InsightFace2D106',  'InsightFace2D106'),
    ('InsightFace3D68',  'modelhub.onnx.InsightFace3D68.InsightFace3D68',    'InsightFace3D68'),
    ('LIA',              'modelhub.onnx.LIA.LIA',                            'LIA'),
    ('MTCNN',            'modelhub.onnx.MTCNN.MTCNN',                        'MTCNN'),
    ('MogFace',          'modelhub.onnx.MogFace.MogFace',                    'MogFace'),
    ('RetinaFace',       'modelhub.onnx.RetinaFace.RetinaFace',              'RetinaFace'),
    ('S3FD',             'modelhub.onnx.S3FD.S3FD',                          'S3FD'),
    ('TinyMog',          'modelhub.onnx.TinyMog.TinyMog',                    'TinyMog'),
    ('ULFD',             'modelhub.onnx.ULFD.ULFD',                          'ULFD'),
    ('YoloV5Face',       'modelhub.onnx.YoloV5Face.YoloV5Face',              'YoloV5Face'),
    ('YoloV8Face',       'modelhub.onnx.YoloV8Face.YoloV8Face',              'YoloV8Face'),
    ('YoloV11nFace',     'modelhub.onnx.YoloV11nFace.YoloV11nFace',          'YoloV11nFace'),
    ('FaceParser',       'modelhub.onnx.FaceParser.FaceParser',              'FaceParser'),
]

__all__ = [name for name, _, _ in _MODELS]
_SPECS = {name: (module, cls) for name, module, cls in _MODELS}


def __getattr__(name):
    """Importing one detector must not import every other model first."""
    spec = _SPECS.get(name)
    if spec is None:
        raise AttributeError(name)
    try:
        value = getattr(importlib.import_module(spec[0]), spec[1])
    except Exception as error:
        raise AttributeError(f'模型 {name} 导入失败: {error}') from error
    globals()[name] = value
    return value
