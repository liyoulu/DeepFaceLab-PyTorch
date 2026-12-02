"""Project-local ignored observations, shared by preview and export."""
import json
import sqlite3
from contextlib import closing


def excluded(frame,rect,observations):
    from .project_analysis import overlap
    return any(overlap(rect,box)>.35 for box in observations.get(str(frame),[]))


def apply_exclusions(database,observations,zero_based=False):
    if not observations:
        return
    with closing(sqlite3.connect(str(database))) as conn:
        conn.execute('CREATE TABLE IF NOT EXISTS identity_evidence(frame_idx INTEGER,face_idx INTEGER,payload TEXT,PRIMARY KEY(frame_idx,face_idx))')
        for frame,face,rect in conn.execute('SELECT frame_idx,face_idx,face_rect FROM face_data').fetchall():
            if excluded(frame if zero_based else frame-1,json.loads(rect),observations):
                conn.execute("UPDATE face_data SET model='',face_id='' WHERE frame_idx=? AND face_idx=?",(frame,face))
                conn.execute('INSERT OR REPLACE INTO identity_evidence VALUES(?,?,?)',(frame,face,json.dumps(dict(status='manual_ignored',assignment_source='sequence_ignore'))))
        conn.commit()
