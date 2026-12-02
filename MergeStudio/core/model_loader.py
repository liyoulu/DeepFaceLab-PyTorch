"""
Thread-safe ONNX model singleton loader.
Transplanted from WebUI/studio_pipeline.py, inspired by MaskProcessor/core/model_loader.py.
"""
from pathlib import Path
import threading
import onnxruntime


class ModelLoader:
    """Thread-safe singleton ONNX model loader.

    会话按模型路径缓存（GPU provider 下每个 session 常驻显存）。
    之前只有单例创建加了锁，_sessions 的读写在并发请求下存在竞态：
    两个线程同时 miss 会各建一个 session，后写的覆盖前写的 —— 先前那个
    session 成了悬空引用，显存直到进程退出都不还。这里统一加锁。
    """

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            self._sessions = {}
            self._device_info = None
            self._initialized = True

    def get_device_info(self):
        if self._device_info is not None:
            return self._device_info
        providers = onnxruntime.get_available_providers()
        if 'CUDAExecutionProvider' in providers:
            self._device_info = ('CUDAExecutionProvider', {})
        elif 'DmlExecutionProvider' in providers:
            self._device_info = ('DmlExecutionProvider', {})
        else:
            self._device_info = ('CPUExecutionProvider', {})
        return self._device_info

    def load_model(self, model_path: str) -> onnxruntime.InferenceSession:
        model_path = str(Path(model_path).resolve())
        with self._lock:
            if model_path in self._sessions:
                return self._sessions[model_path]
        # 会话构建放在锁外：InferenceSession 构造可能要几秒，持锁会卡住
        # 其它线程的快照/卸载请求。miss 双建由下面的加锁写回兜底（最多浪费一次）。
        session = onnxruntime.InferenceSession(model_path, providers=[self.get_device_info()[0]])
        with self._lock:
            # 双检：并发 miss 时只有第一个写回的生效，后建的那个立即丢弃，
            # 不会留在字典里，也不会被外部拿到（外部只从这里取）。
            existing = self._sessions.get(model_path)
            if existing is not None:
                del session
                return existing
            self._sessions[model_path] = session
            return session

    def unload_model(self, model_path: str):
        with self._lock:
            self._sessions.pop(str(Path(model_path).resolve()), None)

    def unload_all(self):
        with self._lock:
            self._sessions.clear()

    def snapshot_paths(self):
        """已加载路径的快照（副本）。外部遍历一律走这里，
        避免直接摸 _sessions 撞上并发修改。"""
        with self._lock:
            return list(self._sessions.keys())

    def get_session(self, model_path: str):
        """按路径取已加载的 session；未加载返回 None（不触发构建）。"""
        with self._lock:
            return self._sessions.get(str(Path(model_path).resolve()))

    def trim(self, keep_paths, max_keep: int = 8):
        """按 LRU 收缩会话：保留 keep_paths 里的，其余按字典插入序卸载，
        至多保留 max_keep 个。返回本次卸载的路径列表。

        keep_paths 之外的卸载是安全的：正在跑的推理持有 session 的
        Python 引用（predictor 闭包 / 局部变量），对象要等引用消失才真正
        析构 —— 最坏情况是释放被推迟，不会崩推理。
        """
        with self._lock:
            keep = {str(Path(p).resolve()) for p in keep_paths}
            overflow_count = len(self._sessions) - max_keep
            if overflow_count <= 0:
                return []
            # 字典插入序 = 加载序，最旧的在前；keep 是保护名单（多人档导出依赖），
            # 卸载只从非 keep 里挑，不够卸就少卸 —— 保护名单优先。
            candidates = [p for p in self._sessions if p not in keep]
            overflow = candidates[:overflow_count]
            for p in overflow:
                self._sessions.pop(p, None)
            return overflow


model_loader = ModelLoader()
