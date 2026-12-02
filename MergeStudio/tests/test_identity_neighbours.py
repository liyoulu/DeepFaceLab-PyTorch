import json
import sqlite3
from contextlib import closing

import numpy as np
import pytest

from MergeStudio.core import identity_neighbours as neighbours, identity_signatures


@pytest.mark.parametrize('case, expected', [
    ('same_side', 1), ('cut', 0), ('occupied', 0),
    ('derived_anchor', 0), ('alignment_failed', 0), ('disabled', 0),
])
def test_two_neighbour_recovery(monkeypatch, case, expected):
    monkeypatch.setattr(neighbours, 'motion_agrees', lambda *_: True)
    monkeypatch.setattr(neighbours, 'read_frame', lambda *_: np.zeros((32, 32, 3), np.uint8))
    with closing(sqlite3.connect(':memory:')) as conn:
        conn.executescript('''
            CREATE TABLE face_data(frame_idx, face_idx, face_rect, landmarks, model, face_id);
            CREATE TABLE identity_evidence(frame_idx, face_idx, payload);
            CREATE TABLE identity_vectors(frame_idx, face_idx, embedding, quality);
        ''')

        def add(frame, face=0, matched=True, box=(0, 0, 16, 16), source='reference', aligned=True):
            person, model = ('A', 'test') if matched else ('', '')
            conn.execute('INSERT INTO face_data VALUES(?,?,?,?,?,?)',
                         (frame, face, json.dumps(box), json.dumps([[8, 8]] * 68), model, person))
            evidence = dict(status='matched' if matched else 'identity_unmatched', person_id=person,
                            model=model, assignment_source=source, score=.53 if matched else .32,
                            margin=.5, alignment_quality={'ok': aligned})
            conn.execute('INSERT INTO identity_evidence VALUES(?,?,?)', (frame, face, json.dumps(evidence)))
            conn.execute('INSERT INTO identity_vectors VALUES(?,?,?,?)', (frame, face, '[1, 0]', 40))

        add(10, matched=False, aligned=case != 'alignment_failed')
        add(11)
        add(12, source=neighbours.SOURCE if case == 'derived_anchor' else 'reference')
        if case == 'occupied':
            add(10, face=1, box=(20, 20, 30, 30))
        settings = {} if case == 'disabled' else {'neighbour_policy': neighbours.TRIAL_POLICY}
        summary = neighbours.recover_if_enabled(conn, None, {'A': {'model': 'test'}}, settings,
                                                [12] if case == 'cut' else [], lambda: None)
        assert summary.get('neighbour_faces', 0) == expected
        model, person = conn.execute('SELECT model, face_id FROM face_data WHERE frame_idx=10 AND face_idx=0').fetchone()
        ev = json.loads(conn.execute('SELECT payload FROM identity_evidence WHERE frame_idx=10 AND face_idx=0').fetchone()[0])
        if expected:
            assert (model, person) == ('test', 'A')
            assert ev['assignment_source'] == neighbours.SOURCE
            assert ev['neighbour_anchors'] == [[11, 0], [12, 0]]
        else:
            assert (model, person) == ('', '')
            assert ev['status'] == 'identity_unmatched'


def test_neighbour_trial_changes_judgement_without_invalidating_detection(monkeypatch, tmp_path):
    doc = {'people': [], 'assets': []}
    source = tmp_path / 'test.mp4'
    source.touch()
    asset = {'path': str(source)}
    monkeypatch.setattr(neighbours, 'TRIAL_ENABLED', False)
    reference = identity_signatures.policy(doc, asset)
    detection = identity_signatures.analysis(doc, asset, versions={})
    monkeypatch.setattr(neighbours, 'TRIAL_ENABLED', True)
    assert identity_signatures.policy(doc, asset) != reference
    assert identity_signatures.analysis(doc, asset, versions={}) == detection
