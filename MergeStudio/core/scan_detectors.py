"""Detectors of the face coverage scan: the graphics card when it loads cleanly, otherwise the CPU.

The stock wrappers take one image per call and spend as much time around the network as
in it. `Light` pushes a batch through the same TinyMog session and reads the scores
itself, so a box that is too weak to be a face can still ask for a strong recheck. The
faces it accepts are exactly those `TinyMog.extract` accepts at FACE_THRESHOLD: boxes
below WEAK_THRESHOLD are dropped before NMS, and they could never have suppressed one.
"""
import cv2
import numpy as np

from .scan_candidates import FACE_THRESHOLD, WEAK_THRESHOLD

THREADS = 4
BATCH = 8              # only helps on the graphics card; the CPU is fed one frame at a time
COPY_SIDE = 640        # negatives are kept at this size for a possible strong recheck


class Light:
    def __init__(self, tiny, batch=None):
        self.tiny = tiny
        self.session = tiny._sess
        self.input = self.session.get_inputs()[0].name
        self.size = int(tiny.INPUT_SIZE)
        self.batch = BATCH if batch is None else batch
        self._anchors = {}

    def providers(self):
        session = getattr(self.session, 'sess', self.session)
        try:
            return list(session.get_providers())
        except AttributeError:
            return []

    def _centers(self, stride):
        key = (stride, self.size)
        if key not in self._anchors:
            side = self.size // stride
            centers = np.stack(np.mgrid[:side, :side][::-1], axis=-1).astype(np.float32)
            centers = (centers * stride).reshape((-1, 2))
            if self.tiny._num_anchors > 1:
                centers = np.stack([centers] * self.tiny._num_anchors, axis=1).reshape((-1, 2))
            self._anchors[key] = centers
        return self._anchors[key]

    def scan(self, images):
        """[(accepted faces, weak boxes)] for each image, in order."""
        out = []
        for start in range(0, len(images), self.batch):
            out.extend(self._run(images[start:start + self.batch]))
        return out

    def _run(self, images):
        size = self.size
        blob = np.empty((len(images), 3, size, size), np.float32)
        blob.fill((128 - 127.5) / 128.0)
        scales = []
        for n, image in enumerate(images):
            height, width = image.shape[:2]
            scale = min(size / height, size / width)
            new_h = max(1, int(round(height * scale)))
            new_w = max(1, int(round(width * scale)))
            resized = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_AREA)
            # Straight into the plane as RGB, then scaled in place: the same numbers as
            # cv2.dnn.blobFromImage at a third of its cost.
            region = blob[n, :, :new_h, :new_w]
            region[...] = resized[:, :, ::-1].transpose(2, 0, 1)
            region -= 127.5
            region *= 1.0 / 128.0
            scales.append(scale)
        outputs = self.session.run(None, {self.input: blob})
        return [self._read(outputs, n, scale, image)
                for n, (scale, image) in enumerate(zip(scales, images))]

    def _read(self, outputs, n, scale, image):
        boxes, found = [], []
        for index, stride in enumerate(self.tiny._feat_stride_fpn):
            values = outputs[index * 3][n].ravel()
            picks = np.flatnonzero(values >= WEAK_THRESHOLD)
            if picks.size:
                found.append(values[picks])
                boxes.append(self.tiny._distance2bbox(self._centers(stride)[picks],
                                                      outputs[index * 3 + 1][n][picks] * stride))
        if not found:
            return 0, 0
        found = np.concatenate(found)
        det = np.hstack((np.concatenate(boxes, axis=0) / scale, found[:, None])).astype(np.float32)
        det = det[found.argsort()[::-1]]
        det = det[self.tiny._nms(det)]
        height, width = image.shape[:2]
        faces = weak = 0
        for x1, y1, x2, y2, score in det:
            x1, y1, x2, y2 = max(0, int(x1)), max(0, int(y1)), min(width, int(x2)), min(height, int(y2))
            if min(x2 - x1, y2 - y1) < 8:
                continue
            if score >= FACE_THRESHOLD:
                faces += 1
                if faces == 100:
                    break
            else:
                weak += 1
        return faces, weak


def small(image, side=COPY_SIDE):
    """A negative frame at detector scale; both detectors never see more than this."""
    height, width = image.shape[:2]
    scale = min(1.0, side / max(height, width))
    if scale == 1.0:
        return image
    size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
    return cv2.resize(image, size, interpolation=cv2.INTER_AREA)


class Rig:
    """Both detectors of one scan, built for one device."""
    def __init__(self, light, strong, name):
        self.light, self.strong, self.name = light, strong, name

    def counts(self, images):
        return self.light.scan(images)

    def count(self, image):
        return len(self.strong.extract(image, threshold=FACE_THRESHOLD, min_face_size=8)[0])

    def single_face_box(self, image):
        boxes = self.light.tiny.extract(image, threshold=FACE_THRESHOLD, min_face_size=24)[0]
        return boxes[0] if len(boxes) == 1 else None


def build(prefer_gpu=True, batch=None):
    """A Rig on CUDA when the session really runs there, otherwise on the CPU."""
    from xlib.onnxruntime import get_available_devices_info, get_cpu_device_info
    from modelhub.onnx.TinyMog.TinyMog import TinyMog
    from modelhub.onnx.RetinaFace.RetinaFace import RetinaFace
    if prefer_gpu:
        try:
            from .analysis_jobs import _enable_cuda_dlls
            _enable_cuda_dlls()
            gpu = next((d for d in get_available_devices_info() if not d.is_cpu()), None)
            if gpu is not None:
                light = Light(TinyMog(gpu), batch)
                if 'CUDAExecutionProvider' in light.providers():
                    return Rig(light, RetinaFace(gpu, model_name='det_500m'), 'cuda')
        except Exception:
            pass    # the CPU path is always there; never the slow CUDA fallback
    cpu = get_cpu_device_info()
    cpu._intra_threads = THREADS
    return Rig(Light(TinyMog(cpu), batch or 1), RetinaFace(cpu, model_name='det_500m'), 'cpu')
