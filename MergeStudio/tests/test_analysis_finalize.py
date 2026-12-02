"""Compare finalization paths using only temporary, synthetic SQLite databases."""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from MergeStudio.core import analysis_jobs as jobs, identity_plan, merge_diagnostics as diag


def _legacy_finalize(jid, conn, *, reapply):
    for record in diag.iter_records(jid):
        for face in record['faces']:
            row = conn.execute('SELECT payload FROM identity_evidence WHERE frame_idx=? AND face_idx=?',
                               (record['frame_idx'], face['face_idx'])).fetchone()
            if row:
                evidence = json.loads(row[0])
                if reapply:
                    for field in ('model', 'person_id', 'score', 'margin', 'candidates', 'threshold',
                                  'continuity_score', 'anchors', 'track_id', 'neighbour_anchors'):
                        if field not in evidence:
                            face.pop(field, None)
                face.update(evidence)
        record['status'] = diag.frame_status(record, record['faces'])
        diag.save_record(jid, record['frame_idx'], record)
    return dict(Counter(record['status'] for record in diag.iter_records(jid)))


class _CountingCursor(sqlite3.Cursor):
    def execute(self, sql, parameters=()):
        if sql.startswith('SELECT'):
            self.connection.counts['selects'] += 1
        return super().execute(sql, parameters)

    def executemany(self, sql, parameters):
        self.connection.counts['writes'] += 1
        return super().executemany(sql, parameters)


class _CountingConnection(sqlite3.Connection):
    def cursor(self):
        return super().cursor(factory=_CountingCursor)

    def execute(self, sql, parameters=()):
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql, parameters):
        return self.cursor().executemany(sql, parameters)

    def commit(self):
        self.counts['commits'] += 1
        return super().commit()


def _count_io(counts):
    connect = sqlite3.connect

    def counted_connect(*args, **kwargs):
        counts['connections'] += 1
        conn = connect(*args, **kwargs, factory=_CountingConnection)
        conn.counts = counts
        return conn

    return patch.object(sqlite3, 'connect', side_effect=counted_connect)


class AnalysisFinalizeTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = patch.object(diag, 'ROOT', Path(folder.name))
        root.start()
        self.addCleanup(root.stop)
        self.jid = 'a' * 32
        self.legacy_jid = 'b' * 32

    def _database(self, jid, *, empty=False):
        folder = diag.job_path(jid)
        folder.mkdir()
        db = folder / 'analysis.sqlite'
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute('PRAGMA journal_mode=WAL').close()
            conn.execute('CREATE TABLE records(frame_idx INTEGER PRIMARY KEY,payload TEXT NOT NULL)')
            conn.execute('CREATE TABLE identity_evidence(frame_idx INTEGER,face_idx INTEGER,payload TEXT,'
                         'PRIMARY KEY(frame_idx,face_idx))')
            if empty:
                return db
            stale = dict(face_idx=7, status='matched', model='旧模型', person_id='旧人物', score=.82,
                         margin=.2, candidates=['旧人物'], threshold=.5, continuity_score=.7,
                         anchors=[2], track_id=10, neighbour_anchors=[3], track_anchor_count=4)
            missing = dict(stale, face_idx=2, status='identity_unmatched')
            frames = [
                (-3, 'matched', [stale, missing]),
                (0, 'original', []),
                (11, 'matched', [dict(face_idx=3, status='matched')]),
                (29, 'not_detected', []),
                (100_000, 'matched', [dict(face_idx=1, status='identity_unmatched')]),
                (100_005, 'original', [dict(face_idx=0, status='matched')]),
                (900_000, 'processing_failed', []),
            ]
            conn.executemany('INSERT INTO records VALUES (?,?)', [
                (frame, json.dumps(dict(frame_idx=str(frame) if frame == -3 else frame,
                                        status=status, faces=faces, note='逐帧记录'), ensure_ascii=False))
                for frame, status, faces in reversed(frames)
            ])
            conn.executemany('INSERT INTO identity_evidence VALUES (?,?,?)', [
                (-3, 7, '{"status":"identity_ambiguous","model":"","score":null}'),
                (-3, 8, 'unused invalid JSON'),
                (0, 0, 'unused invalid JSON'),
                (11, 3, '{"status":"manual_ignored"}'),
                (12, 0, 'unused invalid JSON'),
                (100_000, 1, '{"status":"matched","model":"新模型"}'),
                (100_005, 0, '{"status":"processing_failed"}'),
            ])
        return db

    @staticmethod
    def _rows(conn):
        return conn.execute('SELECT frame_idx,payload FROM records ORDER BY frame_idx').fetchall()

    def _compare(self, reapply):
        db = self._database(self.jid)
        legacy_db = self._database(self.legacy_jid)
        old_counts, new_counts = Counter(), Counter()
        with _count_io(old_counts), closing(sqlite3.connect(legacy_db)) as legacy:
            expected_summary = _legacy_finalize(self.legacy_jid, legacy, reapply=reapply)
            self.assertEqual(old_counts, dict(connections=10, selects=7, writes=7, commits=7))
            expected_rows = self._rows(legacy)

        with closing(sqlite3.connect(db)) as observer:
            before = self._rows(observer)
            with _count_io(new_counts), closing(sqlite3.connect(db)) as conn:
                def validate():
                    self.assertEqual(self._rows(observer), before)
                    self.assertEqual(new_counts['commits'], 0)

                summary = jobs.merge_evidence_into_records(conn, Event(), reapply=reapply,
                                                           validate=validate, batch_size=2)
                self.assertEqual(new_counts, dict(connections=1, selects=9, writes=4, commits=1))
                self.assertEqual(conn.total_changes, len(before))
            after = self._rows(observer)

        self.assertEqual(after, expected_rows)
        self.assertEqual(summary, expected_summary)
        self.assertEqual(summary, dict(identity_ambiguous=1, original=2, manual_ignored=1,
                                       not_detected=1, matched=1, processing_failed=1))
        first = json.loads(after[0][1])
        matched_face, missing_face = first['faces']
        self.assertEqual(first['frame_idx'], -3)
        self.assertEqual([matched_face['face_idx'], missing_face['face_idx']], [7, 2])
        self.assertEqual(missing_face, json.loads(before[0][1])['faces'][1])
        self.assertEqual(matched_face['model'], '')
        self.assertIsNone(matched_face['score'])
        self.assertEqual(matched_face['track_anchor_count'], 4)
        self.assertEqual('person_id' in matched_face, not reapply)

    def test_normal_matches_legacy(self):
        self._compare(reapply=False)

    def test_reapply_matches_legacy(self):
        self._compare(reapply=True)

    def test_empty_records_return_empty_summary(self):
        db = self._database(self.jid, empty=True)
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(jobs.merge_evidence_into_records(conn, Event(), batch_size=2), {})
            self.assertFalse(conn.in_transaction)

    def test_cancel_between_batches_rolls_back(self):
        db = self._database(self.jid)
        stop = Event()
        with closing(sqlite3.connect(db)) as conn, closing(sqlite3.connect(db)) as observer:
            before = self._rows(observer)

            def stop_on_write(sql):
                if sql.startswith('UPDATE records'):
                    stop.set()

            conn.set_trace_callback(stop_on_write)
            with self.assertRaises(jobs.Cancelled):
                jobs.merge_evidence_into_records(conn, stop, batch_size=2)
            self.assertEqual(conn.total_changes, 2)
            self.assertEqual(self._rows(observer), before)
            self.assertFalse(conn.in_transaction)

    def test_cancel_at_commit_or_validation_error_rolls_back(self):
        db = self._database(self.jid)
        with closing(sqlite3.connect(db)) as conn, closing(sqlite3.connect(db)) as observer:
            before = self._rows(observer)
            for error in (jobs.Cancelled, ValueError):
                with self.subTest(error=error):
                    stop = Event()

                    def validate():
                        self.assertNotEqual(self._rows(conn), before)
                        self.assertEqual(self._rows(observer), before)
                        if error is ValueError:
                            raise ValueError('fixture source changed')
                        stop.set()

                    with self.assertRaises(error):
                        jobs.merge_evidence_into_records(conn, stop, validate=validate, batch_size=2)
                    self.assertEqual(self._rows(observer), before)
                    self.assertFalse(conn.in_transaction)

    def test_replay_source_change_rolls_back_records_and_does_not_complete(self):
        db = self._database(self.jid, empty=True)
        source = db.parent / 'source.mp4'
        source.write_bytes(b'original fixture')
        diag.dump(db.parent / 'job.json', dict(identity=diag.source_identity(source), status='running'))
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute('CREATE TABLE face_data(frame_idx INTEGER,face_idx INTEGER,model TEXT,face_id TEXT)')
            conn.execute('CREATE TABLE identity_vectors(frame_idx INTEGER,face_idx INTEGER,embedding TEXT)')
            conn.execute('INSERT INTO records VALUES(?,?)', (0, json.dumps(dict(
                frame_idx=0, status='matched', faces=[dict(face_idx=0, status='matched', model='old')]))))
            conn.execute('INSERT INTO identity_evidence VALUES(?,?,?)',
                         (0, 0, '{"status":"manual_ignored"}'))
            before = self._rows(conn)

        update = diag.update_job

        def update_and_change_source(job_id, **changes):
            if changes.get('phase') == 'finalize':
                source.write_bytes(b'fixture changed during replay')
            return update(job_id, **changes)

        with patch.object(diag, 'update_job', side_effect=update_and_change_source) as updates:
            with self.assertRaisesRegex(ValueError, '源素材已改变'):
                identity_plan._replay(self.jid, {}, Event())
        self.assertFalse(any(call.kwargs.get('status') == 'complete' for call in updates.call_args_list))
        self.assertNotIn('summary', diag.read_job(self.jid))
        with closing(sqlite3.connect(db)) as conn:
            self.assertEqual(self._rows(conn), before)

    def test_existing_transaction_stays_owned_by_caller(self):
        db = self._database(self.jid)
        with closing(sqlite3.connect(db)) as conn, closing(sqlite3.connect(db)) as observer:
            conn.execute('DELETE FROM identity_evidence')
            with self.assertRaises(RuntimeError):
                jobs.merge_evidence_into_records(conn, Event())
            self.assertTrue(conn.in_transaction)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM identity_evidence').fetchone(), (0,))
            self.assertEqual(observer.execute('SELECT COUNT(*) FROM identity_evidence').fetchone(), (7,))
            conn.rollback()
