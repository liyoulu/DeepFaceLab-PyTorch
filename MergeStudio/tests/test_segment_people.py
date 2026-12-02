"""People segments: conservative classification and independent identity tracks."""
import json
import sqlite3
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from MergeStudio.core.segment_people import apply_single, validate_export
from MergeStudio.core.edit_segments import normalize_edit_segments
from MergeStudio.core.identity_continuity import recover_identity_gaps


def test_normalization_preserves_people_boundaries_and_original_protection():
    rows = [dict(start=0,end=39,person_mode='single'), dict(start=10,end=19,person_mode='multi'),
            dict(start=15,end=16,mode='original')]
    assert normalize_edit_segments(rows, 40) == [
        dict(start=0,end=9,person_mode='single'), dict(start=10,end=14,person_mode='multi'),
        dict(start=15,end=16,mode='original',person_mode='multi'), dict(start=17,end=19,person_mode='multi'),
        dict(start=20,end=39,person_mode='single')]
    with pytest.raises(ValueError):
        normalize_edit_segments([dict(start=0,end=1,person_mode='typo')],40)


def test_export_requires_reference_binding_only_for_retained_multi_or_unknown():
    validate_export([dict(start=0,end=3,person_mode='single')], {}, {}, 'model')
    validate_export([dict(start=0,end=3,person_mode='multi',mode='original')], {}, {}, '')
    validate_export([dict(start=0,end=3,person_mode='multi')], {'a':[1,0]}, {'a':'model'}, '')
    for mode in ('multi','unknown'):
        with pytest.raises(ValueError):
            validate_export([dict(start=0,end=3,person_mode=mode)], {}, {}, 'model')
    with pytest.raises(ValueError):
        validate_export([dict(start=0,end=3,person_mode='single')], {}, {}, '')


def test_single_export_rejects_a_second_unaligned_detection_and_preserves_manual(tmp_path):
    db = tmp_path/'faces.db'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE face_data(frame_idx,face_idx,model,face_id)')
        conn.execute('CREATE TABLE detection_evidence(frame_idx PRIMARY KEY,payload)')
        conn.execute('CREATE TABLE identity_evidence(frame_idx,face_idx,payload,PRIMARY KEY(frame_idx,face_idx))')
        conn.executemany('INSERT INTO face_data VALUES(?,?,?,?)',[(0,0,'',''),(1,0,'',''),(2,0,'',''),(2,1,'',''),(3,0,'manual','a')])
        conn.execute('INSERT INTO detection_evidence VALUES(?,?)',(1,json.dumps({'raw_detections':2})))
        conn.execute('INSERT INTO identity_evidence VALUES(?,?,?)',(3,0,json.dumps({'assignment_source':'manual'})))
    apply_single(db,'current')
    with sqlite3.connect(db) as conn:
        assert conn.execute('SELECT model FROM face_data ORDER BY frame_idx,face_idx').fetchall() == [('current',),('',),('',),('',),('manual',)]


def test_single_preview_does_not_swap_both_people_and_multi_bootstraps_without_refs(tmp_path):
    from MergeStudio.core.preview_identity import prepare
    video=tmp_path/'source.mp4'; video.write_bytes(b'stable fixture')
    face=lambda: dict(alignment_quality={'ok':True})
    request=SimpleNamespace(person_mode='single',identity_scope='all',selected_faces=[])
    faces=prepare(video,0,None,[face(),face()],request)
    assert request.selected_faces == [-1]
    assert all(f['identity']['status']=='identity_ambiguous' for f in faces)
    request=SimpleNamespace(person_mode='single',identity_scope='all',selected_faces=[])
    prepare(video,0,None,[face()],request)
    assert request.selected_faces == [0]
    request=SimpleNamespace(person_mode='single',identity_scope='all',selected_faces=[])
    faces=prepare(video,0,None,[face()],request,{'raw_detections':2})
    assert request.selected_faces == [-1]
    assert faces[0]['identity']['status']=='identity_ambiguous'
    request=SimpleNamespace(person_mode='multi',identity_scope='all',selected_faces=[])
    prepare(video,0,None,[face(),face()],request)
    assert request.selected_faces == [-1]


@pytest.mark.parametrize('case,expected', [('reorder',1),('ambiguous',0),('duplicate_identity',0),('cut',0),('single',0),('boundary',0),('weak',0),('missing',0)])
def test_two_people_compensation_uses_actual_motion_and_stable_anchors(tmp_path,case,expected):
    rng=np.random.default_rng(37)
    image=cv2.GaussianBlur(rng.integers(0,256,(240,640,3),dtype=np.uint8),(7,7),1.2)
    points=rng.uniform([70,60],[200,180],(68,2)).astype(np.float32)
    points[36:42]=[100,100]; points[42:48]=[160,100]
    index={}; db=tmp_path/'faces.db'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE face_data(frame_idx,face_idx,landmarks,model,face_id)')
        for frame in range(3):
            dx=frame*2
            picture=cv2.warpAffine(image,np.float32([[1,0,dx],[0,1,0]]),(640,240))
            if case=='cut' and frame==1: picture[:]=255
            path=tmp_path/f'{frame}.png'; assert cv2.imwrite(str(path),picture)
            index[frame]=path
            entries=[(points+[dx,0], '' if frame==1 else 'model-a', '' if frame==1 else 'a'),
                     (points+[dx+320,0], 'model-b', 'b')]
            if case=='ambiguous': entries[1]=(points+[dx,0],'model-b','b')
            if case=='duplicate_identity' and frame==1: entries[1]=(points+[dx+320,0],'model-a','a')
            if frame==1: entries.reverse()  # Face indices are explicitly unstable.
            for face,(pts,model,person) in enumerate(entries):
                if case=='missing' and frame==1 and not model: continue
                conn.execute('INSERT INTO face_data VALUES(?,?,?,?,?)',(frame,face,json.dumps(pts.tolist()),model,person))
    segments=None
    if case=='single': segments=[dict(start=0,end=2,person_mode='single')]
    if case=='boundary': segments=[dict(start=0,end=0,person_mode='multi'),dict(start=1,end=2,person_mode='multi')]
    score=.3 if case=='weak' else .46
    report=recover_identity_gaps(db,index,{'a':np.float32([1,0])},{'a':['a']},
        lambda im,pts:im,lambda im:np.float32([score,np.sqrt(1-score**2)]),segments=segments)
    assert report['recovered_faces']==expected
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM face_data WHERE frame_idx=1 AND model='model-a'").fetchone()[0] == (1 if expected or case=='duplicate_identity' else 0)
