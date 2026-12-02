import json
import sqlite3

import numpy as np
import pytest

from MergeStudio.core import identity_tracks


@pytest.mark.parametrize('end_identity,cut,expected', [
    ('person', False, 'matched'),
    ('other', False, 'identity_unmatched'),
    ('person', True, 'identity_unmatched'),
])
@pytest.mark.parametrize('sampled', [True, False])
def test_weak_frame_inherits_only_an_uncontested_track(monkeypatch, end_identity, cut, expected, sampled):
    def links(rows, _, progress, shots, *, motion_cache=None):
        assert bool(shots) is cut
        for row in rows:
            frame = row['frame_idx']
            yield [row], {0: 0} if frame and frame not in shots else {}

    monkeypatch.setattr(identity_tracks, 'motion_links', links)
    with sqlite3.connect(':memory:') as db:
        db.executescript('''
            CREATE TABLE face_data(frame_idx,face_idx,landmarks,model,face_id);
            CREATE TABLE identity_evidence(frame_idx,face_idx,payload);
            CREATE TABLE identity_vectors(frame_idx,face_idx,embedding,quality);
        ''')
        for frame, (person, vector) in enumerate([
            ('person', [1, 0]), ('', [.6, .8]), (end_identity, [.8, .6]),
        ]):
            status = 'matched' if person else 'identity_unmatched'
            pending = frame == 1 and not sampled
            db.execute('INSERT INTO face_data VALUES(?,?,?,?,?)', (frame, 0, '[]', '', person))
            db.execute('INSERT INTO identity_evidence VALUES(?,?,?)',
                       (frame, 0, json.dumps(dict(status=status, person_id=person,
                                                 assignment_source='track_pending' if pending else 'reference'))))
            if not pending:
                db.execute('INSERT INTO identity_vectors VALUES(?,?,?,?)',
                           (frame, 0, json.dumps(vector), 80))
        identity_tracks.apply_tracks(db, {}, {'person': {'model': 'dfm'}}, [2] if cut else [], None)
        recovered = json.loads(db.execute('SELECT payload FROM identity_evidence WHERE frame_idx=1').fetchone()[0])
        assert recovered['status'] == expected
        if expected == 'matched':
            assert recovered['person_id'] == 'person'
            assert recovered['assignment_source'] == ('track' if sampled else 'track_sampled')


def test_geometry_recovery_writes_a_face_only_between_verified_anchors(monkeypatch):
    from MergeStudio.core import export_pipeline, face_embedder, merge_diagnostics
    from MergeStudio.core.detector import factory

    points = np.full((68, 2), 12, dtype=np.float32)
    image = np.zeros((32, 32, 3), dtype=np.uint8)
    candidate = dict(face_rect=[8, 8, 18, 18], landmarks=points,
                     transform_mat=np.eye(2, 3), out_size=256)
    monkeypatch.setattr(merge_diagnostics, 'iter_records', lambda _: [
        dict(frame_idx=1, status='not_detected', faces=[])
    ])
    monkeypatch.setattr(merge_diagnostics, 'detect_evidence', lambda *a, **k: ([candidate], {}))
    monkeypatch.setattr(factory, 'get_device_info', lambda: object())
    monkeypatch.setattr(factory.DetectorFactory, 'create', lambda *a: object())
    monkeypatch.setattr(factory.LandmarkFactory, 'create', lambda *a: object())
    monkeypatch.setattr(identity_tracks, 'motion_agrees', lambda *a: True)
    monkeypatch.setattr(export_pipeline, '_identity_crop', lambda *a: image)
    monkeypatch.setattr(face_embedder, 'compute_embedding', lambda _: np.array([1, 0]))

    class Frames:
        def read(self, frame):
            return image

    with sqlite3.connect(':memory:') as db:
        db.executescript('''
            CREATE TABLE face_data(frame_idx,face_idx,face_rect,landmarks,transform_mat,out_size,model,face_id);
            CREATE TABLE identity_evidence(frame_idx,face_idx,payload);
            CREATE TABLE identity_vectors(frame_idx,face_idx,embedding,quality);
            CREATE TABLE records(frame_idx,payload);
            INSERT INTO records VALUES(1,'{}');
        ''')
        for frame in (0, 2):
            db.execute('INSERT INTO identity_evidence VALUES(?,?,?)', (frame, 0, json.dumps(
                dict(status='matched', person_id='person', landmarks=points.tolist()))))
        db.commit()
        people = {'person': {'model': 'model', 'references': [np.array([1, 0])]}}
        recover = lambda shots: identity_tracks.recover_geometry(db, 'fixture', Frames(), people,
                                                                 {}, shots, 10, lambda: None)
        assert recover([2]) == 0
        assert recover([]) == 1
        assert db.execute('SELECT frame_idx,face_id FROM face_data').fetchall() == [(1, 'person')]
        record = json.loads(db.execute('SELECT payload FROM records WHERE frame_idx=1').fetchone()[0])
        assert record['faces'][0]['assignment_source'] == 'geometry_recovery'
