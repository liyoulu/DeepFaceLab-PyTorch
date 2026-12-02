import subprocess
from threading import Event

import cv2
import numpy as np
import pytest

from MergeStudio.core import export_pipeline as ep
from MergeStudio.core.merge_semantics import apply_erode_blur
from MergeStudio.core.overlap_encode import encode_png_batches, merged_batches


@pytest.mark.parametrize('erode,blur', [(4, 0), (-4, 0), (-21, 1), (80, 0), (-80, 0), (0, 4), (-10, 10)])
def test_mask_matches_preview_aligned(erode, blur):
    """erode/blur 与预览对齐后的独立参照（2026-11-28 用户拍板采纳上游
    41d43f1+ad4d1ed，取代旧「固定 pad32 保守变体」决策）。

    参照用预览同款语义的**整画布 pad** 版（软边清 0 → pad=input_size →
    形态学 → 外圈清 0 → blur → 裁回）；apply_erode_blur 用「pad=核半径+4」
    的等价实现（数学上 pad>核半径即逐位等价，上游 ad4d1ed 的主张），
    两者结果必须逐位一致。
    """
    mask = np.random.default_rng(2).random((91, 87), dtype=np.float32)
    expected = mask.copy()
    expected[expected < (1.0 / 255.0)] = 0.0
    big = 256
    expected = np.pad(expected, ((big, big), (big, big)))
    if erode:
        morph = cv2.erode if erode > 0 else cv2.dilate
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (abs(erode), abs(erode)))
        expected = morph(expected, kernel, iterations=1)
    expected[:big, :] = 0
    expected[-big:, :] = 0
    expected[:, :big] = 0
    expected[:, -big:] = 0
    if blur:
        expected = cv2.GaussianBlur(expected, (blur | 1, blur | 1), 0)
    np.testing.assert_array_equal(apply_erode_blur(mask, erode, blur), expected[big:-big, big:-big])


class ReversePool:
    def imap_unordered(self, worker, frames, chunksize):
        return self.Results(iter(map(worker, reversed(frames))))

    class Results:
        def __init__(self, results):
            self.results = results

        def next(self, timeout):
            return next(self.results)


def test_batches_preserve_encoded_frame_order(tmp_path):
    paths = [tmp_path / f'{i:08}.png' for i in range(1, 20)]
    for i, path in enumerate(paths):
        path.write_bytes(cv2.imencode('.png', np.full((32, 32, 3), i * 12, np.uint8))[1].tobytes())
    output = tmp_path / 'ordered.mp4'
    command = [ep._FFMPEG, '-f', 'image2pipe', '-framerate', '24', '-vcodec', 'png',
               '-i', 'pipe:0', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(output)]
    with encode_png_batches(command, Event()) as send:
        results = merged_batches(ReversePool(), lambda p: {'frame_idx': int(p[-12:-4]), 'done': 1},
                                 list(map(str, paths)), tmp_path, send, Event())
        assert len(list(results)) == len(paths)
    assert ep.probe_frame_count(str(output)) == len(paths)
    serial = tmp_path / 'serial.mp4'
    subprocess.run([ep._FFMPEG, '-v', 'error', '-framerate', '24',
                    '-i', str(tmp_path / '%08d.png'), '-c:v', 'libx264',
                    '-pix_fmt', 'yuv420p', str(serial)], check=True)

    def decoded(path):
        return subprocess.check_output([ep._FFMPEG, '-v', 'error', '-i', str(path),
                                        '-f', 'rawvideo', '-pix_fmt', 'gray', 'pipe:1'])

    actual = decoded(output)
    assert actual == decoded(serial)
    assert np.all(np.diff(np.frombuffer(actual, dtype=np.uint8).reshape(-1, 1024).mean(axis=1)) > 0)


def test_encoder_failure_and_cancel(tmp_path):
    command = [ep._FFMPEG, '-f', 'image2pipe', '-i', 'pipe:0', '-not-a-valid-option']
    with pytest.raises(RuntimeError, match='并行编码失败'):
        with encode_png_batches(command, Event()):
            pass
    stop = Event()
    with pytest.raises(ep.StopRequested):
        with encode_png_batches(command, stop):
            stop.set()


def test_missing_merge_frame_rejected(tmp_path):
    paths = [str(tmp_path / f'{i:08}.png') for i in (1, 2)]
    with pytest.raises(RuntimeError, match='缺失或重复'):
        list(merged_batches(ReversePool(), lambda p: {'frame_idx': 1, 'done': 1},
                            paths, tmp_path, lambda batch: pytest.fail('unexpected batch'), Event()))
