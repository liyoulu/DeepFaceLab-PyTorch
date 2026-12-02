import json
import shutil
import sqlite3
from contextlib import closing

import pytest

from MergeStudio.core import identity_plan, identity_signatures, merge_diagnostics as diag
from MergeStudio.core import project_archive as archive, project_document as projects
from MergeStudio.core import repair_store, scan_evidence


def test_archive_moves_analysis_and_review_decisions(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, 'STORE', tmp_path / 'projects')
    monkeypatch.setattr(diag, 'ROOT', tmp_path / 'diagnostics')
    monkeypatch.setattr(archive.alignment_corrections, 'ROOT', tmp_path / 'corrections')
    monkeypatch.setattr(archive, '_cover', lambda *_: False)
    monkeypatch.setattr(identity_signatures, 'detector_versions', lambda *_: {})
    video = tmp_path / 'source.mp4'
    video.write_bytes(b'source video fixture')
    doc = projects.new_document('归档测试')
    asset = dict(id='test-asset', name=video.name, path=str(video), fps='30',
                 totalFrames=1, fingerprint=projects.fingerprint(video),
                 originalRanges=[dict(start=0, end=0)])
    doc['assets'].append(asset)
    diag.dump(repair_store._path(video), dict(revision=1, frames={}, history=[]))
    with scan_evidence.Evidence(asset['fingerprint']) as evidence:
        evidence.add([(0, True, True, False, False, None)])
    signature = identity_signatures.analysis(doc, asset)
    meta = diag.create_job(video, {'model_versions': {}, 'analysis_signature': signature})
    diag.update_job(meta['id'], status='complete')
    asset['identityPlan'] = dict(jobId=meta['id'], version=identity_plan.VERSION,
                                 analysisSignature=signature)
    original = projects.save(doc, 0)
    packed = tmp_path / 'packed'
    assert archive.pack(original['id'], packed)['analyses'] == 1
    moved = tmp_path / 'moved'
    packed.rename(moved)
    imported = archive.unpack(moved)['document']
    restored = imported['assets'][0]
    assert imported['id'] != original['id']
    assert restored['path'] == str(moved / 'dst' / '0.mp4')
    assert restored['originalRanges'] == asset['originalRanges']
    assert repair_store.read(restored['path'])['revision'] == 1
    assert identity_plan.validate(imported, restored)['jobId'] != meta['id']
    with scan_evidence.Evidence(restored['fingerprint']) as evidence:
        assert evidence.frames(1)[0] is not None
    with closing(sqlite3.connect(diag.job_path(restored['identityPlan']['jobId']) / 'analysis.sqlite')) as db:
        assert db.execute('SELECT * FROM records').fetchall() == []
    copied = tmp_path / 'tampered'
    shutil.copytree(moved, copied)
    (copied / 'dst' / '0.mp4').write_bytes(b'edited')
    with pytest.raises(ValueError, match='归档文件已变更'):
        archive.unpack(copied)
    manifest = json.loads((moved / archive.MANIFEST).read_text('utf-8'))
    assert manifest['document']['assets'][0]['path'] == 'dst/0.mp4'
