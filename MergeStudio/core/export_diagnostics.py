"""Copy evidence out of temporary exports, retaining original source frame IDs."""
from contextlib import closing
import json
import sqlite3
from . import merge_diagnostics as diag


def persist(jid, database, frame_ids, zero_based=False, default_model=''):
    if not jid:
        return
    with closing(sqlite3.connect(str(database),timeout=30)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        raw = dict(conn.execute('SELECT frame_idx,payload FROM detection_evidence')) if 'detection_evidence' in tables else {}
        identities = {(r[0],r[1]):json.loads(r[2]) for r in conn.execute('SELECT * FROM identity_evidence')} if 'identity_evidence' in tables else {}
        faces = {}
        for idx,fi,rect,points,model,pid in conn.execute('SELECT frame_idx,face_idx,face_rect,landmarks,model,face_id FROM face_data'):
            record = dict(face_idx=fi,face_rect=json.loads(rect),landmarks=json.loads(points),
                          model=model or default_model,person_id=pid,
                          status='matched' if model or default_model else 'identity_unmatched',
                          assignment_source='all_faces' if default_model else 'reference')
            record.update(identities.get((idx,fi),{}))
            faces.setdefault(idx,[]).append(record)
        pending = []
        for idx in frame_ids:
            evidence = json.loads(raw[idx]) if idx in raw else dict(raw_detections=None,valid_alignments=len(faces.get(idx,[])),
                status='matched' if faces.get(idx) else 'processing_failed',error='' if faces.get(idx) else '缺少逐阶段检测证据')
            current = faces.get(idx,[])
            if current and evidence['status'] in ('not_detected','alignment_failed'):
                evidence=dict(evidence,status='matched',repair_source='manual_geometry')
            pending.append(dict(evidence,frame_idx=idx-(0 if zero_based else 1),faces=current,status=diag.frame_status(evidence,current)))
        diag.save_records(jid,pending)


def composite(jid, result, zero_based=False, existing=None):
    if not jid:
        return
    idx = result['frame_idx']-(0 if zero_based else 1)
    previous = [existing[idx]] if existing is not None and idx in existing else diag.records(jid,idx,idx)
    if not previous:
        return
    record = previous[0]
    record['composite'] = result
    for face in record['faces']:
        metrics = result.get('face_metrics', {}).get(str(face['face_idx']))
        if metrics is not None:
            face['composite_metrics'] = metrics
        if face['face_idx'] in result['rendered']:
            face.update(status='composited')
        elif face.get('model'):
            reason = result.get('face_failures', {}).get(str(face['face_idx']), '缺少预测图或遮罩为空')
            face.update(status='processing_failed',error=reason)
    record['status'] = diag.frame_status(dict(record,status='matched'),record['faces'])
    if record['faces'] and all(f['status']=='composited' for f in record['faces']):
        record['status'] = 'composited'
    if existing is None:
        diag.save_record(jid,idx,record)
    return record


def composites(jid,results,zero_based=False):
    if not jid or not results:return
    indices=[r['frame_idx']-(0 if zero_based else 1) for r in results]
    existing={r['frame_idx']:r for r in diag.records(jid,min(indices),max(indices))}
    changed=[composite(jid,result,zero_based,existing) for result in results]
    diag.save_records(jid,[row for row in changed if row is not None])
