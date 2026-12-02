from collections import Counter

import numpy as np
import pytest

from MergeStudio.core import light_analysis as light


@pytest.mark.parametrize('count', range(1, 10))
def test_shot_lookahead_keeps_all_original_indices(count):
    source = [(i, np.zeros((16, 16, 3), np.uint8)) for i in range(count)]
    assert [i for i, _, _ in light.shot_frames(source, 'adaptive')] == list(range(count))


@pytest.mark.parametrize(('cut', 'identities', 'expected'), [
    (None, {}, [3, 4, 6, 7]),
    (4, {}, []),
    (None, {5: 'different'}, []),
])
def test_light_window_uses_verified_geometry(monkeypatch, cut, identities, expected):
    def face(i):
        return {'face_rect': (0, 0, 10, 10), 'index': i}

    monkeypatch.setattr(light, 'propagate', lambda previous, i, *args: face(i))
    stats = Counter()
    detected = []

    def detect(i, _):
        detected.append(i)
        return [face(i)], {'raw_detections': 1}

    result = list(light.analyze_frames(
        [(i, i, i == cut) for i in range(9)], detect,
        lambda i, *_: identities.get(i, 'target'), lambda _: True, 'whole_face', stats))
    assert [i for i, *_ in result] == list(range(9))
    tracked = [i for i, _, _, observation in result
               if observation and observation[1].get('evidence_source') == 'light_tracking']
    if cut is None and not identities:
        assert tracked == expected
    else:
        assert not {3, 4}.intersection(tracked)
        assert 3 in detected
    assert stats['tracked_frames'] == len(tracked)
    assert all(observation[0][0]['index'] == i for i, _, _, observation in result if observation)


def test_pending_frames_are_detected_when_clip_ends(monkeypatch):
    monkeypatch.setattr(light, 'propagate', lambda *args: {'face_rect': (0, 0, 10, 10)})
    stats = Counter()
    detected = []

    def detect(i, _):
        detected.append(i)
        return [{'face_rect': (0, 0, 10, 10)}], {'raw_detections': 1}

    result = list(light.analyze_frames(
        [(i, i, False) for i in range(5)], detect,
        lambda *_: 'target', lambda _: True, 'whole_face', stats))
    assert [i for i, *_ in result] == list(range(5))
    assert detected == list(range(5))
    assert stats['fallback_frames'] == 2


def test_unreadable_frame_cannot_verify_a_pending_window(monkeypatch):
    monkeypatch.setattr(light, 'propagate', lambda *args: {'face_rect': (0, 0, 10, 10)})
    stats = Counter()

    def detect(frame, image):
        assert image is not None
        return [{'face_rect': (0, 0, 10, 10), 'index': frame}], {'raw_detections': 1}

    result = list(light.analyze_frames(
        [(i, None if i == 4 else i, False) for i in range(6)], detect,
        lambda *_: 'target', lambda _: True, 'whole_face', stats))
    assert result[3][3][0][0]['index'] == 3
    assert result[4] == (4, None, False, None)
    assert stats['tracked_frames'] == 0
    assert stats['fallback_frames'] >= 1


@pytest.mark.parametrize('endpoint_identity, expected', [('target', [3, 4, 5, 6]), ('other', [])])
def test_reserved_detection_verifies_pending_frames_without_track_embeddings(monkeypatch, endpoint_identity, expected):
    rect = (0, 0, 10, 10)
    monkeypatch.setattr(light, 'propagate', lambda *args: {'face_rect': rect, 'tracked': True})

    def confirm(frame, image, face):
        assert not face.get('tracked')
        return endpoint_identity if frame == 7 else 'target'

    rows = list(light.analyze_frames(
        [(i, i, False) for i in range(8)],
        lambda frame, image: ([{'face_rect': rect}], {'raw_detections': 1}),
        confirm, lambda _: True, 'whole_face', Counter(),
        max_tracked=5, can_track=lambda frame, _: frame != 7))
    assert [frame for frame, *_ in rows] == list(range(8))
    assert [frame for frame, _, _, observation in rows
            if observation[1].get('evidence_source') == 'light_tracking'] == expected
