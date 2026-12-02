"""Frame counts and model identities must survive container/UI differences."""
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from MergeStudio.core import export_pipeline as ep


def test_mkv_without_declared_count_uses_decoded_frames(tmp_path):
    source = tmp_path / 'source.mkv'
    result = subprocess.run([ep._FFMPEG, '-v', 'error', '-y', '-f', 'lavfi', '-i',
                             'color=size=32x32:rate=30000/1001', '-frames:v', '7',
                             '-c:v', 'libx264', str(source)], capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert ep.verified_frame_count(source) == 7
    from MergeStudio.core.chunked_runner import _probe_fps_bitrate
    assert _probe_fps_bitrate(source)[1] == ''  # MKV reports N/A, not a usable bitrate.


def test_catalogue_id_is_translated_to_worker_model(tmp_path):
    model = str(tmp_path / '身份C.dfm')
    with patch('MergeStudio.api.media_library.resolve_model', return_value=Path(model)):
        paths, aliases = ep._resolve_export_models(['catalogue-id'], [model])
    assert paths == [model]
    assert aliases == {'catalogue-id': ep.model_id(model)}


def test_ambiguous_model_never_falls_back_to_a_different_model(tmp_path):
    with patch('MergeStudio.api.media_library.resolve_model', return_value=None):
        with pytest.raises(ValueError, match='不唯一'):
            ep._resolve_export_models(['身份C'], [str(tmp_path/'a'/'身份C.dfm'), str(tmp_path/'b'/'身份C.dfm')])


def test_model_package_import_does_not_import_all_backends():
    import sys
    result = subprocess.run([sys.executable, '-c',
        "import sys, modelhub.onnx; assert 'modelhub.onnx.S3FD.S3FD' not in sys.modules; "
        "assert 'modelhub.onnx.ArcFace.ArcFace' not in sys.modules"], capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_reference_frame_uses_one_based_export_identity(tmp_path):
    import sqlite3
    import cv2
    import numpy as np
    frames = tmp_path / 'frames'
    frames.mkdir()
    for idx in (30,31):
        assert cv2.imwrite(str(frames/f'{idx:08d}.png'), np.full((32,32,3),100,np.uint8))
    database=tmp_path/'export.db'
    with sqlite3.connect(database) as conn:
        conn.execute('CREATE TABLE face_data(frame_idx INTEGER,face_idx INTEGER,face_rect TEXT,landmarks TEXT)')
        conn.executemany('INSERT INTO face_data VALUES(?,?,?,?)',[(30,0,'[4,4,28,28]',None),(31,0,'[4,4,28,28]',None)])
    with patch.object(ep,'_build_frame_index',wraps=ep._build_frame_index) as scan:
        rows=[]
        for idx in (30,31):
            rows.extend(ep._worker_stage3(([(idx,0,'[4,4,28,28]')],str(frames),str(database),{}, {}, {'30_0':'身份C'},None)))
        assert scan.call_count == 1  # Reuse the directory index across small work batches.
    assert rows == [(30,0,'',''),(31,0,'身份C','30_0')]


def test_matching_does_not_hold_a_write_lock_while_computing_embeddings(tmp_path):
    import sqlite3
    import cv2
    import numpy as np
    database = tmp_path / 'matching.sqlite'
    with sqlite3.connect(database) as conn:
        conn.execute('CREATE TABLE face_data(frame_idx,face_idx,face_rect,landmarks)')
        conn.executemany('INSERT INTO face_data VALUES(?,?,?,?)',
                         [(i, 0, '[4,4,28,28]', None) for i in (1, 2)])
    for i in (1, 2):
        cv2.imwrite(str(tmp_path / f'{i:08d}.png'), np.full((32, 32, 3), 100, np.uint8))

    def embedding(_crop):
        # Another worker must be able to save its results even after this
        # worker has calculated an earlier face in the same chunk.
        with sqlite3.connect(database, timeout=.05) as other:
            other.execute('BEGIN IMMEDIATE')
        return np.array([1., 0.], np.float32)

    with patch('MergeStudio.core.face_embedder.compute_embedding', side_effect=embedding):
        rows = ep._worker_stage3(([(i, 0, '[4,4,28,28]') for i in (1, 2)],
            str(tmp_path), str(database), {'ref': [1., 0.]}, {}, {'ref': 'model'}, None))
    assert len(rows) == 2
    with sqlite3.connect(database) as conn:
        assert conn.execute('SELECT COUNT(*) FROM identity_evidence').fetchone()[0] == 2
