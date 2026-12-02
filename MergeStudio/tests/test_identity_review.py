"""Review state must agree with consumed evidence, including partial decisions."""
import copy
import json
import sqlite3
import unittest
from contextlib import closing

from MergeStudio.core import identity_review, identity_decisions
from MergeStudio.tests import test_identity_plan as fixtures


class ReviewTests(unittest.TestCase):
    setUp = fixtures.IdentityPlanTests.setUp
    tearDown = fixtures.IdentityPlanTests.tearDown
    run_plan = fixtures.IdentityPlanTests.run_plan

    def pending_plan(self):
        result = self.run_plan(motion=False)
        self.assertTrue(result['events'])
        return result

    def review(self, frame=None, include_events=True):
        return identity_review.review(self.doc, self.doc['assets'][0]['id'], frame, include_events)

    def decide(self, frame=1, rect=None, person=None):
        asset = self.doc['assets'][0]
        row = dict(frame=frame, rect=rect or [8, 8, 58, 58])
        if person:
            row.update(personId=person, model='model-A' if person == 'A' else '')
        asset.setdefault('identityConfirms' if person else 'identityIgnored', []).append(row)

    def add_faces(self, result, count=2, normal=False):
        job = result['plan']['jobId']
        with closing(sqlite3.connect(fixtures.diag.job_path(job) / 'analysis.sqlite')) as conn:
            record = json.loads(conn.execute('SELECT payload FROM records WHERE frame_idx=1').fetchone()[0])
            face_data = conn.execute('SELECT * FROM face_data WHERE frame_idx=1 AND face_idx=0').fetchone()
            vector = conn.execute('SELECT embedding,quality FROM identity_vectors WHERE frame_idx=1 AND face_idx=0').fetchone()
            for idx in range(1, count):
                face = copy.deepcopy(record['faces'][0])
                rect = [100 * idx, 8, 100 * idx + 50, 58]
                face.update(face_idx=idx, face_rect=rect)
                if normal:
                    face.update(status='original_person', person_id='B', assignment_source='reference', model='')
                record['faces'].append(face)
                row = list(face_data)
                row[1], row[2] = idx, json.dumps(rect)
                conn.execute('INSERT INTO face_data VALUES(' + ','.join('?' for _ in row) + ')', row)
                conn.execute('INSERT INTO identity_vectors VALUES(?,?,?,?)',
                             (1, idx, json.dumps([0., 0., 1.]) if normal else vector[0], vector[1]))
            conn.execute('UPDATE records SET payload=? WHERE frame_idx=1', (json.dumps(record),))
            conn.commit()

    def test_ignore_resolves_event_without_mutating_analysis(self):
        result = self.pending_plan()
        before = list(fixtures.diag.iter_records(result['plan']['jobId']))
        self.assertEqual(self.review()['events'][0]['state'], 'pending')
        self.decide()
        self.assertEqual(self.review()['events'][0]['state'], 'resolved')
        self.assertEqual(list(fixtures.diag.iter_records(result['plan']['jobId'])), before)

    def test_short_identity_gap_requires_the_same_target_track_on_both_sides(self):
        result = self.pending_plan()
        job = result['plan']['jobId']
        self.assertIsNone(self.review()['events'][0]['flashPersonId'])
        records = list(fixtures.diag.iter_records(job))
        for record in records:
            record['faces'][0]['track_id'] = '0:0'
            fixtures.diag.save_record(job, record['frame_idx'], record)
        event = self.review()['events'][0]
        self.assertEqual((event['flashPersonId'], event['personIds']), ('A', ['A']))

        records[-1]['faces'][0]['track_id'] = '2:0'
        fixtures.diag.save_record(job, records[-1]['frame_idx'], records[-1])
        self.assertIsNone(self.review()['events'][0]['flashPersonId'])

    def test_confirm_and_restore_decisions_change_effective_state(self):
        self.pending_plan()
        self.decide(person='A')
        self.assertEqual(self.review()['events'][0]['state'], 'resolved')
        self.doc['assets'][0]['identityConfirms'] = []
        self.assertEqual(self.review()['events'][0]['state'], 'pending')

    def test_one_of_two_faces_is_only_partially_processed(self):
        result = self.pending_plan()
        self.add_faces(result)
        self.decide(person='A')
        event = self.review()['events'][0]
        self.assertEqual((event['state'], event['pendingCount']), ('partial', 1))
        self.decide(rect=[100, 8, 150, 58])
        self.assertEqual(self.review()['events'][0]['state'], 'resolved')

    def test_unrelated_original_person_does_not_make_an_event_partially_processed(self):
        result = self.pending_plan()
        self.add_faces(result, normal=True)
        event = self.review()['events'][0]
        self.assertEqual((event['state'], event['pendingCount']), ('pending', 1))
        self.assertNotIn('B', event['personIds'], 'a normal bystander is not the subject of the problem')
        self.decide()
        faces = self.review(1, False)['facesByClip']['c']
        self.assertEqual([f['status'] for f in faces], ['manual_ignored', 'original_person'])

    def test_more_than_twelve_faces_are_available_and_all_count(self):
        result = self.pending_plan()
        self.add_faces(result, count=14)
        self.assertEqual(self.review()['events'][0]['pendingCount'], 14)
        self.assertEqual(len(self.review(1, False)['facesByClip']['c']), 14)
        for i in range(12):
            self.decide(rect=[8, 8, 58, 58] if not i else [100*i, 8, 100*i+50, 58])
        self.assertEqual(self.review()['events'][0]['pendingCount'], 2)

    def test_unmatched_manual_decision_does_not_claim_resolution(self):
        self.pending_plan()
        self.decide(rect=[500, 500, 550, 550], person='A')
        self.assertEqual(self.review()['events'][0]['state'], 'pending')

    def test_unmatched_decision_on_a_normal_frame_is_visible_as_a_problem(self):
        self.run_plan()
        self.decide(frame=0, rect=[500, 500, 550, 550], person='A')
        result = self.review(0)
        self.assertEqual(result['events'][0]['reason'], 'manual_unresolved')
        self.assertTrue(result['warningsByClip']['c'])

    def test_alignment_failure_cannot_be_repaired_by_confirming_identity(self):
        self.run_plan(bad_alignment=True)
        self.decide(person='A')
        result = self.review(1)
        self.assertNotEqual(result['events'][0]['state'], 'resolved')
        self.assertFalse(result['facesByClip']['c'][0]['canConfirm'])

    def test_original_interval_resolves_all_repeated_occurrences(self):
        self.pending_plan()
        repeat = copy.deepcopy(self.doc['clips'][0]); repeat['id'] = 'repeat'
        self.doc['clips'].append(repeat)
        events = self.review()['events']
        self.assertEqual(len(events), 2)
        self.assertEqual(len({e['sourceEventId'] for e in events}), 1)
        self.doc['assets'][0]['identityOriginalRanges'] = [dict(start=1, end=1)]
        self.assertTrue(all(e['state'] == 'resolved' for e in self.review()['events']))

    def test_a_trimmed_out_problem_is_not_counted(self):
        self.pending_plan()
        self.doc['clips'][0].update(sourceIn=2, sourceOut=3, durationFrames=1)
        self.assertEqual(self.review()['events'], [])

    def test_frame_only_query_does_not_return_truncated_event_samples(self):
        self.pending_plan()
        result = self.review(1, False)
        self.assertEqual(result['events'], [])
        self.assertEqual(result['facesByClip']['c'][0]['frame'], 1)

    def test_a_policy_change_can_introduce_new_review_events(self):
        self.run_plan()
        self.doc['people'][0]['references'][0]['embedding'] = [0., 1., 0.]
        self.assertTrue(self.review()['events'])

    def test_review_faces_match_the_shared_consumer(self):
        self.pending_plan();self.decide(person='B')
        row = fixtures.projects.compile_plan(self.doc)['rows'][0]
        faces = fixtures.plans.faces_at(row['identity_plan'], 1, row['face_model_map'],
                                       row['identity_decisions'], row['identity_policy'])
        self.assertEqual(self.review(1, False)['facesByClip']['c'][0]['status'], faces[0]['identity']['status'])

    def test_manual_decision_does_not_invalidate_unrelated_temporal_recovery(self):
        self.run_plan()
        self.decide(frame=0, person='A')
        row = fixtures.projects.compile_plan(self.doc)['rows'][0]
        faces = fixtures.plans.faces_at(row['identity_plan'], 1, row['face_model_map'],
                                       row['identity_decisions'], row['identity_policy'])
        self.assertEqual(faces[0]['identity']['assignment_source'], 'continuity')
        self.assertEqual(faces[0]['identity']['status'], 'matched')
        self.assertEqual(self.review()['events'], [])

    def test_nearby_same_reason_events_are_reviewed_as_one_group(self):
        weak = fixtures.np.float32([.46, (1 - .46 ** 2) ** .5, 0])
        self.run_plan(vectors=[weak, fixtures.np.float32([1, 0, 0]), weak])
        events = self.review()['events']
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]['start'], events[0]['end']), (0, 2))
        self.assertEqual(events[0]['members'], [[0, 0], [2, 2]])
        from MergeStudio.core import review_items
        items = review_items.items(self.doc)
        identity = [row for row in items['items'] if row['kind'] == 'identity']
        self.assertEqual(identity[0].get('members'), [[0, 0], [2, 2]])

    def test_grouping_rules_unit(self):
        group = identity_review._group
        merged = group([dict(start=0, end=0, reason='identity_unmatched'),
                        dict(start=3, end=3, reason='identity_unmatched')], [], 10., 20)
        self.assertEqual((merged[0]['start'], merged[0]['end'], merged[0]['members']), (0, 3, [[0, 0], [3, 3]]))
        far = [dict(start=0, end=0, reason='identity_unmatched'), dict(start=11, end=11, reason='identity_unmatched')]
        self.assertEqual(len(group(far, [], 10., 20)), 2)          # 整组超过一秒就不合并
        cut = [dict(start=0, end=0, reason='identity_unmatched'), dict(start=3, end=3, reason='identity_unmatched')]
        self.assertEqual(len(group(cut, [3], 10., 20)), 2)         # 跨过切镜不合并
        mixed = [dict(start=0, end=0, reason='identity_unmatched'), dict(start=2, end=2, reason='not_detected')]
        self.assertEqual(len(group(mixed, [], 10., 20)), 2)        # 原因不同不合并


if __name__ == '__main__':
    unittest.main()
