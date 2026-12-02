import json
import sqlite3

import cv2
import numpy as np
import pytest

from MergeStudio.core import identity_continuity
from MergeStudio.core.identity_continuity import (MotionCache, motion_links, short_gaps,
                                                  recover_identity_gaps)


def test_light_precompute_reuses_only_matching_pixels(monkeypatch):
    calls = []
    monkeypatch.setattr(identity_continuity, 'motion_agrees',
                        lambda *args: calls.append(1) or True)
    points = np.array([[10 + i % 8, 10 + i // 8] for i in range(68)], np.float32)
    images = [np.zeros((32, 32, 3), np.uint8) for _ in range(2)]
    observation = ([{'landmarks': points}], {'evidence_source': 'light_tracking'})
    packets = [(i, image, False, observation) for i, image in enumerate(images)]
    cache = MotionCache()
    assert len(list(identity_continuity.precompute_light_motion(iter(packets), cache))) == 2
    assert len(calls) == 2
    rows = [dict(frame_idx=i, landmarks=json.dumps(points.tolist())) for i in range(2)]

    class Source:
        def read(self, frame):
            return images[frame]

    assert list(motion_links(rows, Source(), motion_cache=cache))[1][1] == {0: 0}
    assert len(calls) == 2
    images[1][0, 0] = 255
    assert list(motion_links(rows, Source(), motion_cache=cache))[1][1] == {0: 0}
    assert len(calls) == 4


def test_light_precompute_respects_cut_and_closes_source(monkeypatch):
    calls = []
    monkeypatch.setattr(identity_continuity, 'motion_agrees',
                        lambda *args: calls.append(1) or True)
    points = np.full((68, 2), 10, np.float32)
    image = np.zeros((32, 32, 3), np.uint8)
    observation = ([{'landmarks': points}], {'evidence_source': 'light_tracking'})
    closed = []

    def packets():
        try:
            yield 0, image, False, observation
            yield 1, image, True, observation
            yield 2, image, False, observation
        finally:
            closed.append(True)

    cache = MotionCache()
    stream = identity_continuity.precompute_light_motion(packets(), cache)
    next(stream)
    next(stream)
    stream.close()
    assert closed == [True]
    assert calls == []


def test_prefetched_motion_links_preserve_unreadable_frame():
    class Source:
        def __init__(self):
            self.frames = []

        def read(self, frame):
            self.frames.append(frame)
            return None if frame == 2 else np.zeros((32, 32, 3), np.uint8)

    rows = [dict(frame_idx=frame, landmarks=json.dumps([[10, 10]] * 68)) for frame in (1, 2, 3)]
    baseline = list(motion_links(rows, Source()))
    source = Source()
    with identity_continuity.prefetch_frames(source, (1, 2, 3)) as reader:
        assert list(motion_links(rows, reader)) == baseline
    assert source.frames == [1, 2, 3]
    assert all(not parents for _, parents in baseline)


def row(frame, model='', identity='', face=0):
    return dict(frame_idx=frame, face_idx=face, model=model, face_id=identity)


@pytest.mark.parametrize('rows', [
    [row(1, '身份C', 'a'), row(2)],  # no right anchor
    [row(1), row(2, '身份C', 'a')],  # no left anchor
    [row(1, '身份C', 'a'), row(2), row(3, '身份C', 'b')],
    [row(1, '身份C', 'a'), row(2), row(3, 'other', 'a')],
    [row(1, '身份C', 'a'), row(3), row(4, '身份C', 'a')],  # missing detection
    [row(1, '身份C', 'a'), row(2), row(2, face=1), row(3, '身份C', 'a')],
    [row(1, '身份C', 'a'), row(2), row(3), row(4, '身份C', 'a')],  # too long
])
def test_no_identity_propagation_without_unambiguous_bounded_anchors(rows):
    assert list(short_gaps(rows, max_gap=1)) == []


@pytest.mark.parametrize('score,cut,competitor,expected', [
    (.46, False, False, 1),
    (.30, False, False, 0),
    (.46, True, False, 0),
    (.46, False, True, 0),
])
def test_real_optical_flow_and_identity_evidence(tmp_path, score, cut, competitor, expected):
    # Texture moves two pixels per frame; test actual LK forward/backward flow.
    rng = np.random.default_rng(17)
    image = rng.integers(0, 256, (240, 320, 3), dtype=np.uint8)
    image = cv2.GaussianBlur(image, (7, 7), 1.2)
    points = rng.uniform([90, 60], [220, 180], (68, 2)).astype(np.float32)
    points[36:42] = [120, 100]
    points[42:48] = [180, 100]
    db = tmp_path/'faces.db'
    index = {}
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE face_data(frame_idx,face_idx,landmarks,model,face_id)')
        for frame in range(1, 4):
            dx = 2*(frame-1)
            current = cv2.warpAffine(image, np.float32([[1, 0, dx], [0, 1, 0]]), (320, 240))
            if cut and frame == 2:
                current[:] = 255
            path = tmp_path/f'{frame}.png'
            assert cv2.imwrite(str(path), current)
            index[frame] = path
            conn.execute('INSERT INTO face_data VALUES(?,?,?,?,?)',
                         (frame, 0, json.dumps((points+[dx, 0]).tolist()),
                          '身份C' if frame != 2 else '', 'a' if frame != 2 else ''))
    refs, groups = {'a': np.float32([1, 0])}, {'a': ['a']}
    if competitor:
        refs['b'] = np.float32([.98, np.sqrt(1-.98**2)])
        groups['b'] = ['b']
    report = recover_identity_gaps(db, index, refs, groups,
        lambda image, pts: image, lambda image: np.float32([score, np.sqrt(1-score**2)]))
    assert report['recovered_faces'] == expected
    with sqlite3.connect(db) as conn:
        assert conn.execute('SELECT model FROM face_data WHERE frame_idx=2').fetchone()[0] == ('身份C' if expected else '')


def _textured_frames(tmp_path, cut=None):
    """Real optical-flow fixture: texture slides two pixels per frame."""
    rng = np.random.default_rng(17)
    image = rng.integers(0, 256, (240, 640, 3), dtype=np.uint8)
    image = cv2.GaussianBlur(image, (7, 7), 1.2)
    points = rng.uniform([90, 60], [220, 180], (68, 2)).astype(np.float32)
    points[36:42] = [120, 100]
    points[42:48] = [180, 100]
    index, frame_points = {}, {}
    for frame in range(1, 6):
        dx = 2 * (frame - 1)
        current = cv2.warpAffine(image, np.float32([[1, 0, dx], [0, 1, 0]]), (640, 240))
        if cut is not None and frame == cut:
            current[:] = 255
        path = tmp_path / f'f{frame}.png'
        assert cv2.imwrite(str(path), current)
        index[frame] = path
        frame_points[frame] = points + [dx, 0]
    return frame_points, index


def _frame_gap_entries(case):
    """Same face at every frame; frame 3 is the dropout."""
    entries = []
    for frame in range(1, 6):
        dropped = frame == 3 and case != 'cut'
        entries.append((frame, 0, None, '' if dropped else '身份C', '' if dropped else 'a'))
        if case == 'ambiguous':
            entries.append((frame, 1, [320, 0], 'OTHER' if not dropped else '', 'b' if not dropped else ''))
    return entries


def _jump_gap_entries():
    """A track whose next observation follows an absent frame."""
    return [(frame, 0, None, '身份C', 'a') for frame in (1, 2, 3, 5)]


def _resolve(points, entries):
    """``offset`` is None for the face's own position or a pixel offset."""
    return [(frame, face, points[frame] if offset is None else points[frame] + np.float32(offset),
             model, identity)
            for frame, face, offset, model, identity in entries]


def _make_db(tmp_path, name, entries):
    """entries: (frame, face_idx, points, model, face_id)."""
    db = tmp_path / name
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE face_data(frame_idx,face_idx,landmarks,model,face_id)')
        for frame, face, pts, model, identity in entries:
            conn.execute('INSERT INTO face_data VALUES(?,?,?,?,?)',
                         (frame, face, json.dumps(pts.tolist()), model, identity))
    return db


def _snapshot(db):
    with sqlite3.connect(db) as conn:
        faces = conn.execute('SELECT frame_idx,face_idx,landmarks,model,face_id FROM face_data '
                             'ORDER BY frame_idx,face_idx').fetchall()
        has_evidence = conn.execute("SELECT 1 FROM sqlite_master WHERE name='identity_evidence'").fetchone()
        evidence = (conn.execute('SELECT frame_idx,face_idx,payload FROM identity_evidence '
                                 'ORDER BY frame_idx,face_idx').fetchall()
                    if has_evidence else None)
    return faces, evidence


def _embedding(score):
    return np.float32([score, np.sqrt(1 - score ** 2)])


@pytest.mark.parametrize('case', ['normal', 'cut', 'ambiguous', 'motion'])
def test_motion_cache_does_not_change_recovered_gaps(tmp_path, case):
    if case == 'motion':
        # An absent observation leaves no possible adjacent gap window.
        points, index = _textured_frames(tmp_path)
        points[4] = points[4] + [60, 0]
        entries = _resolve(points, _jump_gap_entries())
        refs, groups, shots, score = {'a': np.float32([1, 0])}, {'a': ['a']}, [], .46
    else:
        points, index = _textured_frames(tmp_path, cut=3 if case == 'cut' else None)
        entries = _resolve(points, _frame_gap_entries(case))
        shots = [3] if case == 'cut' else []
        score = .46 if case == 'normal' else .20
        refs, groups = {'a': np.float32([1, 0])}, {'a': ['a']}
        if case == 'ambiguous':
            refs['b'] = _embedding(.98)
            groups['b'] = ['b']
    embed = lambda image: _embedding(score)
    reports, snapshots = [], []
    for use_cache in (False, True):
        db = _make_db(tmp_path, f'{case}-{use_cache}.db', entries)
        cache = MotionCache() if use_cache else None
        reports.append(recover_identity_gaps(db, index, refs, groups, lambda image, pts: image,
                                             embed, shots=shots, motion_cache=cache))
        snapshots.append(_snapshot(db))
        if cache is not None:
            # Check that the surviving candidate windows use the motion cache.
            assert (cache.hits, cache.misses) == _CACHE_USE[case]
    assert reports[0] == reports[1]
    assert snapshots[0] == snapshots[1]
    # Make sure each case reaches its intended decision instead of doing nothing.
    assert reports[0] == _EXPECTED[case]


_EXPECTED = {
    'normal': {'candidate_gaps': 1, 'recovered_faces': 1, 'recovered_events': 1, 'rejected': {}},
    'cut': {'candidate_gaps': 0, 'recovered_faces': 0, 'recovered_events': 0, 'rejected': {}},
    'ambiguous': {'candidate_gaps': 2, 'recovered_faces': 0, 'recovered_events': 0,
                  'rejected': {'weak_or_ambiguous_identity': 2}},
    'motion': {'candidate_gaps': 0, 'recovered_faces': 0, 'recovered_events': 0, 'rejected': {}},
}

# (hits, misses) inside candidate windows after pruning.
_CACHE_USE = {
    'normal': (2, 4),
    'cut': (0, 0),
    'ambiguous': (2, 8),  # competing faces in one gray image have distinct keys
    'motion': (0, 0),
}


def test_motion_cache_distinguishes_its_inputs_and_evicts(monkeypatch):
    rng = np.random.default_rng(5)
    gray = rng.integers(0, 256, (48, 64), dtype=np.uint8)
    other = rng.integers(0, 256, (48, 64), dtype=np.uint8)
    points = rng.uniform([10, 10], [50, 40], (68, 2)).astype(np.float32)
    moved = points.copy()
    moved[0] += 7
    calls = []

    def counting(previous, current, previous_points, right):
        calls.append(1)
        return True

    real_agrees = identity_continuity.motion_agrees
    monkeypatch.setattr(identity_continuity, 'motion_agrees', counting)
    cache = MotionCache()
    assert cache.capacity == 65536 and cache.hits == cache.misses == 0

    first = cache.key(1, gray, points)
    second = cache.key(2, other, moved)
    evaluate = lambda: counting(gray, other, points, moved)
    assert cache.agrees(first, second, evaluate) is True
    assert (cache.hits, cache.misses, len(calls)) == (0, 1, 1)
    assert cache.agrees(first, second, evaluate) is True
    assert (cache.hits, cache.misses, len(calls)) == (1, 1, 1)  # served, not recomputed
    # Key order encodes direction.
    cache.agrees(second, first, lambda: counting(other, gray, moved, points))
    assert (cache.hits, cache.misses, len(calls)) == (1, 2, 2)
    # Frame index is part of the key.
    assert cache.key(3, gray, points) != first
    cache.agrees(cache.key(3, gray, points), second, evaluate)
    assert (cache.misses, len(calls)) == (3, 3)
    # One changed gray pixel changes the key.
    edited = gray.copy()
    edited[20, 20] ^= 1
    assert cache.key(1, edited, points) != first
    cache.agrees(cache.key(1, edited, points), second, evaluate)
    assert (cache.misses, len(calls)) == (4, 4)
    # Changed landmarks change the key.
    assert cache.key(1, gray, moved) != first
    cache.agrees(cache.key(1, gray, moved), second, evaluate)
    assert (cache.misses, len(calls)) == (5, 5)

    # LRU: capacity 2; run the eviction block without the counting stub.
    monkeypatch.setattr(identity_continuity, 'motion_agrees', real_agrees)
    small = MotionCache(capacity=2)
    k1, k2, k3 = first, second, cache.key(3, gray, points)

    run = lambda: True
    small.agrees(k1, k2, run)
    small.agrees(k2, k3, run)
    small.agrees(k2, k3, run)            # touch (k2,k3): (k1,k2) is now oldest
    small.agrees(k1, k3, run)            # inserts (k1,k3), evicts (k1,k2)
    assert (len(small), small.misses, small.hits) == (2, 3, 1)
    small.agrees(k2, k3, run)            # most recent pair still cached
    assert (small.misses, small.hits) == (3, 2)
    small.agrees(k1, k2, run)            # evicted: recomputed
    assert (small.misses, small.hits) == (4, 2)


def test_motion_cache_keys_do_not_alias_faces_or_retain_images():
    import weakref

    cache = MotionCache(capacity=2)
    gray = np.zeros((48, 64), np.uint8)
    points = np.zeros((68, 2), np.float32)
    first = cache.key(1, gray, points)
    # Two faces in the same decoded frame must not share a motion decision.
    second = cache.key(1, gray, points + 10)
    assert first != second
    assert cache.agrees(first, second, lambda: True)
    assert not cache.agrees(second, first, lambda: False)
    points[0, 0] = 1
    assert cache.key(1, gray, points) != first
    before_edit = cache.key(1, gray, points)
    gray[0, 0] = 1
    assert cache.key(1, gray, points) != before_edit
    image_ref = weakref.ref(gray)
    del gray
    assert image_ref() is None


def test_motion_links_uses_cache_without_changing_links(tmp_path, monkeypatch):
    points, index = _textured_frames(tmp_path)
    rows = [dict(frame_idx=frame, face_idx=0, model='身份C', face_id='a',
                 landmarks=json.dumps(points[frame].tolist()))
            for frame in range(1, 5)]
    plain = list(motion_links(rows, index))
    calls = []
    real = identity_continuity.motion_agrees

    def counting(*args):
        calls.append(1)
        return real(*args)

    monkeypatch.setattr(identity_continuity, 'motion_agrees', counting)
    cache = MotionCache()
    cached = list(motion_links(rows, index, motion_cache=cache))
    assert cached == plain
    assert cache.misses == len(calls) > 0
    assert cache.hits == 0  # each direction is checked once per adjacent pair

    # A second pass over the same frames is served from the cache.
    again = list(motion_links(rows, index, motion_cache=cache))
    assert again == plain
    assert cache.hits == len(calls)
