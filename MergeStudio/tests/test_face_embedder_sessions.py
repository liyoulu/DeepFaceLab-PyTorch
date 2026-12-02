import threading
from types import SimpleNamespace

from MergeStudio.core import face_embedder


def test_thread_device_selection_after_cpu_session(monkeypatch):
    class Session:
        def __init__(self, path, sess_options, providers):
            self.providers = providers

        def get_providers(self):
            return self.providers

        def get_inputs(self):
            return [SimpleNamespace(name='input')]

    monkeypatch.setattr(face_embedder, '_cpu_session', None)
    monkeypatch.setattr(face_embedder, '_cuda_session', None)
    monkeypatch.setattr(face_embedder, '_find_model', lambda: 'model.onnx')
    monkeypatch.setattr(face_embedder.onnxruntime, 'InferenceSession', Session)
    from MergeStudio.core import analysis_jobs
    monkeypatch.setattr(analysis_jobs, '_enable_cuda_dlls', lambda: None)

    face_embedder.prefer_cuda(False)
    cpu, _ = face_embedder._get_arcface_session()
    result = []

    def worker():
        face_embedder.prefer_cuda(True)
        gpu, _ = face_embedder._get_arcface_session()
        result.append((gpu, face_embedder.arcface_on_cuda()))

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    assert result[0][0] is not cpu
    assert result[0][1]
    assert not face_embedder.arcface_on_cuda()


def test_cuda_creation_failure_falls_back_to_cpu(monkeypatch):
    class Session:
        def __init__(self, path, sess_options, providers):
            if 'CUDAExecutionProvider' in providers:
                raise RuntimeError('CUDA unavailable')

        def get_providers(self):
            return ['CPUExecutionProvider']

        def get_inputs(self):
            return [SimpleNamespace(name='input')]

    monkeypatch.setattr(face_embedder, '_cuda_session', None)
    monkeypatch.setattr(face_embedder, '_find_model', lambda: 'model.onnx')
    monkeypatch.setattr(face_embedder.onnxruntime, 'InferenceSession', Session)
    from MergeStudio.core import analysis_jobs
    monkeypatch.setattr(analysis_jobs, '_enable_cuda_dlls', lambda: None)
    try:
        face_embedder.prefer_cuda(True)
        session, _ = face_embedder._get_arcface_session()
        assert session.get_providers() == ['CPUExecutionProvider']
        assert not face_embedder.arcface_on_cuda()
    finally:
        face_embedder.prefer_cuda(False)
def test_analysis_embedding_cache_is_task_local_and_validates_crop():
    import numpy as np
    from MergeStudio.core.face_embedder import AnalysisEmbeddingCache

    calls = []

    def compute(image):
        calls.append(1)
        return np.array([image.sum(), len(calls)], dtype=np.float32)

    crop = np.zeros((3, 3, 3), dtype=np.uint8)
    first = AnalysisEmbeddingCache(compute, capacity=1)
    expected = first.remember(crop)
    hit = first.lookup(crop.copy())
    hit[0] = 99
    np.testing.assert_array_equal(first.lookup(crop), expected)
    changed = crop.copy()
    changed[0, 0, 0] = 1
    first.lookup(changed)
    assert (first.hits, first.misses, len(calls)) == (2, 1, 2)
    second = AnalysisEmbeddingCache(compute)
    second.lookup(crop)
    assert len(calls) == 3
    first.remember(changed)
    first.lookup(crop)
    assert len(calls) == 5
