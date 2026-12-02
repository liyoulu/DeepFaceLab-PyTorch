"""XSeg 遮罩提取的回归防线（2026-11-08）。

两条实测踩过的坑：

  1. XSegLite 的 ONNX 有两个输出，0 号是 **logits**（未过 sigmoid 的原始分数，
     实测 mean≈-9、min≈-24）。旧代码 `sess.run(None, ...)[0]` 取到 logits，
     再 `clip(0,1)` 整幅归零 → 合成 alpha 全 0 → 表象是「选了 XSegLite 不换脸」。
     必须按名字取 `pred`。
  2. `routes_preview` 曾漏掉 `import numpy as np`，extractor 一调用就 NameError，
     被 MergeMaskedFace 的兜底吞掉后返回原帧 —— 同样表现为「不换脸」。

这些测试不依赖真模型文件：用假 session 复造 XSegLite 的双输出结构。
"""
import types

import numpy as np
import pytest

from MergeStudio.api import routes_preview


class _FakeOutput:
    def __init__(self, name, shape):
        self.name = name
        self.shape = shape


class _FakeSession:
    """复造 XSegLite：输入 NCHW 256、输出 [logits, pred]。"""

    def __init__(self, with_logits=True):
        outs = ([_FakeOutput("Convlogits_dim_0", ["batch", 1, 256, 256])] if with_logits else [])
        outs.append(_FakeOutput("pred", ["batch", 1, 256, 256]))
        self._outs = outs
        self._in = _FakeOutput("input", ["batch", 3, 256, 256])
        self.last_inp = None

    def get_inputs(self):
        return [self._in]

    def get_outputs(self):
        return self._outs

    def run(self, names, feed):
        self.last_inp = feed["input"]
        logits = np.full((1, 1, 256, 256), -9.3, np.float32)
        pred = np.zeros((1, 1, 256, 256), np.float32)
        pred[:, :, 64:192, 64:192] = 0.9  # 一张脸的中心区
        by_name = {"Convlogits_dim_0": logits, "pred": pred}
        # 复刻 onnxruntime 语义：names=None → 按声明顺序全给
        if names is None:
            return [by_name[o.name] for o in self._outs]
        return [by_name[n] for n in names]


def _install(seg_mode, session):
    if seg_mode == "xseg":
        routes_preview._xseg_session = session
        routes_preview._xseg_input = "input"
        routes_preview._xseg_output = routes_preview._xseg_mask_output(session)
    else:
        routes_preview._xseglite_session = session
        routes_preview._xseglite_input = "input"
        routes_preview._xseglite_output = routes_preview._xseg_mask_output(session)


@pytest.fixture
def _restore_xseg():
    saved = (routes_preview._xseg_session, routes_preview._xseg_input, getattr(routes_preview, "_xseg_output", None),
             routes_preview._xseglite_session, routes_preview._xseglite_input, getattr(routes_preview, "_xseglite_output", None))
    yield
    (routes_preview._xseg_session, routes_preview._xseg_input, routes_preview._xseg_output,
     routes_preview._xseglite_session, routes_preview._xseglite_input, routes_preview._xseglite_output) = saved


class TestXSegMaskOutput:
    def test_prefers_named_pred_over_logits(self):
        """双输出时选中 'pred'，绝不能落到 0 号 logits。"""
        assert routes_preview._xseg_mask_output(_FakeSession()) == "pred"

    def test_falls_back_to_first_when_uniquely_named(self):
        """单输出且名字不含 pred（XSeg.onnx 之外的模型）→ 退回 0 号。"""
        assert routes_preview._xseg_mask_output(_FakeSession(with_logits=False)) == "pred"

    def test_fallback_uses_zero_when_no_pred_name(self):
        class _S:
            def get_outputs(self):
                return [_FakeOutput("mask", ["b", 1, 256, 256])]
        assert routes_preview._xseg_mask_output(_S()) == "mask"


class TestExtractorRuns:
    @pytest.mark.parametrize("seg_mode", ["xseg", "xseglite"])
    def test_extractor_returns_real_mask_not_zeros(self, seg_mode, monkeypatch, _restore_xseg):
        """假 session 走完整 extractor：拿到 pred 的分数分布，不是 logits 归零的结果。"""
        _install(seg_mode, _FakeSession())
        ex = routes_preview.get_xseg_extractor(seg_mode)
        assert ex is not None
        face = np.random.RandomState(0).rand(256, 256, 3).astype(np.float32)
        out = ex(face)
        assert out.shape == (256, 256)
        assert out.dtype == np.float32
        # logits 全是 -9.3，若取错输出这里会是全 0
        assert out.max() > 0.5, "取到了 logits 输出（整幅归零）"
        assert 0.0 <= out.min() and out.max() <= 1.0

    @pytest.mark.parametrize("seg_mode", ["xseg", "xseglite"])
    def test_accepts_uint8_and_float_input(self, seg_mode, monkeypatch, _restore_xseg):
        """合成预览传 0-1 float，导出 worker 传 uint8；两条路径都不能炸。"""
        _install(seg_mode, _FakeSession())
        ex = routes_preview.get_xseg_extractor(seg_mode)
        rng = np.random.RandomState(1)
        assert ex(rng.randint(0, 255, (256, 256, 3), dtype=np.uint8)).max() > 0.5
        assert ex(rng.rand(256, 256, 3).astype(np.float32)).max() > 0.5

    def test_unknown_mode_returns_none(self):
        assert routes_preview.get_xseg_extractor("model") is None

    def test_missing_session_returns_none(self, monkeypatch, _restore_xseg):
        routes_preview._xseg_session = None
        assert routes_preview.get_xseg_extractor("xseg") is None


def test_numpy_is_imported_in_routes_preview():
    """曾因漏 import numpy 让 extractor 一调用就 NameError（静默退回原帧）。"""
    assert hasattr(routes_preview, "np")
