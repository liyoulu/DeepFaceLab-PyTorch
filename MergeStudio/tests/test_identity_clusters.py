"""簇锚定二次判定的单元测试：聚类、紧锚提升、同帧冲突不提。

实验依据（任务给定）：work/ceiling-lab/levers/簇锚定二次判定/c2_rescan.py
（重扫底座、紧锚口径：段内 +30、同框双认 0、段外 +8/weak 5；松锚把 track
自证当增益，已否决——锚资格只认 reference/auto_reference）。
"""
import json
import math
import sqlite3
import tempfile
import unittest
from pathlib import Path

import numpy as np

from MergeStudio.core import identity_plan as plans
from MergeStudio.core.identity_clusters import (CLUSTER_ANCHOR_RATIO, CLUSTER_MIN_ANCHORS,
                                                CLUSTER_SIM, cluster_anchor_pass, leader_clusters)
from MergeStudio.core.identity_policy import DRIFT_FLOOR

DIM = 8   # 测试向量统一维度（offset 的正交补构造需要多余维度）


def look(*components):
    """DIM 维单位向量，非零分量给在前几位。"""
    vector = np.zeros(DIM, np.float32)
    vector[:len(components)] = components
    return vector / np.linalg.norm(vector)


def offset(base, similarity, plane=1):
    """与 base 余弦恰为 similarity 的 DIM 维单位向量（正交补构造）。
    不同 plane 的偏移互相正交，避免两个偏移意外挤进同一方向。"""
    padded = np.zeros(DIM, np.float32)
    padded[:len(base)] = np.asarray(base, np.float32)
    basis = np.linalg.qr(np.stack([np.asarray(padded, np.float64)]).T, mode='complete')[0]
    return unit_vector(similarity * padded + math.sqrt(1 - similarity * similarity) * basis[:, plane])


def unit_vector(vector):
    vector = np.asarray(vector, np.float32)
    return vector / np.linalg.norm(vector)


class LeaderClusterTests(unittest.TestCase):
    """贪心 leader 聚类（analysis_jobs.auto_person 同款）的成簇/分簇行为。"""

    def setUp(self):
        self.base = look(1.)

    def test_faces_at_or_above_the_threshold_join_and_below_split(self):
        base = self.base
        vectors = {'a': base, 'b': offset(base, CLUSTER_SIM + .01),
                   'c': offset(base, CLUSTER_SIM - .01, plane=2)}
        clusters = leader_clusters(vectors)
        labels = {key: i for i, keys in enumerate(clusters.values()) for key in keys}
        self.assertEqual(labels['a'], labels['b'])       # 过线：入同一簇
        self.assertNotEqual(labels['a'], labels['c'])    # 差一点：另立新簇

    def test_identical_faces_collapse_into_one_cluster(self):
        clusters = leader_clusters({n: self.base.copy() for n in range(5)})
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0]), 5)

    def test_running_centroid_keeps_chained_drift_out_of_one_cluster(self):
        # 质心随成员更新：a→b 恰过线、b→c 恰过线，但 c 离 (a,b) 质心已不足线
        base = self.base
        b = offset(base, .46)
        c = offset(b, .46)
        clusters = leader_clusters({'a': base, 'b': b, 'c': c})
        labels = {key: i for i, keys in enumerate(clusters.values()) for key in keys}
        self.assertEqual(labels['a'], labels['b'])
        self.assertNotEqual(labels['b'], labels['c'])


class ClusterAnchorPassTests(unittest.TestCase):
    """cluster_anchor_pass 的接线：紧锚→整簇提升、同帧冲突、防漂移下限。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.conn = sqlite3.connect(Path(tmp.name) / 'analysis.sqlite')
        self.addCleanup(self.conn.close)
        self.conn.execute('CREATE TABLE identity_vectors(frame_idx,face_idx,embedding,quality)')
        self.conn.execute('CREATE TABLE identity_evidence(frame_idx,face_idx,payload,'
                          'PRIMARY KEY(frame_idx,face_idx))')
        self.conn.execute('CREATE TABLE face_data(frame_idx,face_idx,model,face_id)')
        self.original = {'A': [look(1.)]}
        self.people = {'A': {'model': 'model-A', 'references': [look(1.)]}}
        self.same_look = offset(look(1.), CLUSTER_SIM + .05)   # 与锚过线同簇的残差长相

    def add_face(self, frame, vector, evidence=None, face=0, faces=1):
        vector = unit_vector(vector)
        self.conn.execute('INSERT INTO identity_vectors VALUES(?,?,?,?)',
                          (frame, face, json.dumps([float(v) for v in vector]), 100.))
        for index in range(faces):   # 该帧共 faces 张脸（face_data 计数口径）
            self.conn.execute('INSERT INTO face_data VALUES(?,?,?,?)', (frame, index, '', ''))
        row = dict(status='identity_unmatched', assignment_source='reference')
        row.update(evidence or {})
        self.conn.execute('INSERT INTO identity_evidence VALUES(?,?,?)', (frame, face, json.dumps(row)))

    def anchor(self, frame, person='A', source='reference', status='matched', face=0, vector=None):
        model = self.people[person]['model']
        self.conn.execute('INSERT INTO face_data VALUES(?,?,?,?)', (frame, face, model, person))
        row = dict(status=status, assignment_source=source, person_id=person, model=model, score=.9)
        self.conn.execute('INSERT INTO identity_evidence VALUES(?,?,?)',
                          (frame, face, json.dumps(row)))
        self.conn.execute('INSERT INTO identity_vectors VALUES(?,?,?,?)',
                          (frame, face, json.dumps([float(v) for v in
                                                    unit_vector(vector if vector is not None else look(1.))]),
                           100.))

    def evidence_of(self, frame, face=0):
        row = self.conn.execute('SELECT payload FROM identity_evidence WHERE frame_idx=? AND face_idx=?',
                                (frame, face)).fetchone()
        return json.loads(row[0])

    def test_anchored_cluster_lifts_residual_faces_with_their_own_scores(self):
        for frame in (0, 1, 2):                       # 三张紧锚（reference 来源）
            self.anchor(frame)
        self.add_face(10, self.same_look)             # 与锚同簇的残差
        self.add_face(11, look(0., 1.))               # 别的长相：无锚簇，不动
        lifted = cluster_anchor_pass(self.conn, self.people, self.original)
        self.assertEqual(lifted, 1)
        row = self.evidence_of(10)
        self.assertEqual((row['status'], row['person_id'], row['model'],
                          row['assignment_source']), ('matched', 'A', 'model-A', 'cluster_anchor'))
        self.assertEqual(row['score'], round(float(np.asarray(self.same_look) @ look(1.)), 4))  # 各帧写自己的分数
        self.assertEqual(row['cluster_anchors'], 3)
        self.assertEqual(self.conn.execute('SELECT model,face_id FROM face_data WHERE frame_idx=10')
                         .fetchone(), ('model-A', 'A'))
        self.assertEqual(self.evidence_of(11)['status'], 'identity_unmatched')
        self.assertEqual(self.conn.execute('SELECT model FROM face_data WHERE frame_idx=11')
                         .fetchone(), ('',))

    def test_cluster_below_the_anchor_count_or_ratio_stays_unmatched(self):
        self.anchor(0)
        self.anchor(1)                                # 只有两张锚：< CLUSTER_MIN_ANCHORS
        self.add_face(10, self.same_look)
        self.assertLess(2, CLUSTER_MIN_ANCHORS)
        self.assertEqual(cluster_anchor_pass(self.conn, self.people, self.original), 0)
        self.assertEqual(self.evidence_of(10)['status'], 'identity_unmatched')

    def test_track_anchors_never_lift_a_cluster(self):
        for frame in (0, 1, 2):
            self.anchor(frame, source='track')        # 松锚：实验否决的口径
        self.add_face(10, self.same_look)
        self.assertEqual(cluster_anchor_pass(self.conn, self.people, self.original), 0)
        self.assertEqual(self.evidence_of(10)['assignment_source'], 'reference')

    def test_mixed_person_anchors_never_lift(self):
        self.people['B'] = {'model': '', 'references': [look(0., 1.)]}
        self.original['B'] = [look(0., 1.)]
        self.anchor(0, person='A')
        self.anchor(1, person='A')
        self.anchor(2, person='B', vector=look(1.))   # 同一簇里混进另一人物的锚
        self.add_face(10, self.same_look)
        self.assertEqual(cluster_anchor_pass(self.conn, self.people, self.original), 0)

    def test_original_person_cluster_lifts_without_a_model(self):
        self.people = {'B': {'model': '', 'references': [look(1.)]}}
        self.original = {'B': [look(1.)]}
        for frame in (0, 1, 2):
            self.anchor(frame, person='B', status='original_person')
        self.add_face(10, self.same_look)
        self.assertEqual(cluster_anchor_pass(self.conn, self.people, self.original), 1)
        row = self.evidence_of(10)
        self.assertEqual((row['status'], row['model'], row['assignment_source']),
                         ('original_person', '', 'cluster_anchor'))

    def test_multi_face_frames_are_never_lifted(self):
        for frame in (0, 1, 2):
            self.anchor(frame)
        self.add_face(10, self.same_look, faces=2)    # 同帧两张脸（门②）
        self.assertEqual(cluster_anchor_pass(self.conn, self.people, self.original), 0)
        self.assertEqual(self.evidence_of(10)['status'], 'identity_unmatched')

    def test_a_matched_face_in_the_same_frame_blocks_the_lift_regardless_of_source(self):
        for frame in (0, 1, 2):
            self.anchor(frame)
        self.add_face(10, self.same_look, faces=1)
        # 同框另一张脸已被 track 认回（门③不限来源）；此处 face_data 只有残差一行，
        # 用于单独钉住门③的代码路径。
        self.conn.execute('INSERT INTO identity_evidence VALUES(?,?,?)',
                          (10, 1, json.dumps(dict(status='matched', assignment_source='track',
                                                  person_id='A', model='model-A'))))
        self.assertEqual(cluster_anchor_pass(self.conn, self.people, self.original), 0)
        self.assertEqual(self.evidence_of(10)['status'], 'identity_unmatched')

    def test_drift_floor_blocks_faces_that_do_not_look_like_the_original_reference(self):
        other = look(.05, .998)                       # 簇的长相：对用户原始参考只有 .05
        for frame in (0, 1, 2):
            self.anchor(frame, vector=other)
        self.add_face(10, offset(other, CLUSTER_SIM + .05))   # 对锚过线，对原始参考 <DRIFT_FLOOR
        self.assertLess(float(np.asarray(offset(other, CLUSTER_SIM + .05)) @ look(1.)), DRIFT_FLOOR)
        self.assertEqual(cluster_anchor_pass(self.conn, self.people, self.original), 0)
        row = self.evidence_of(10)
        self.assertEqual((row['status'], row['assignment_source']),
                         ('identity_unmatched', 'reference'))

    def test_without_anchors_or_without_residuals_the_pass_is_a_no_op(self):
        self.add_face(10, look(1.))
        self.assertEqual(cluster_anchor_pass(self.conn, self.people, self.original), 0)
        for table in ('identity_vectors', 'identity_evidence', 'face_data'):
            self.conn.execute('DELETE FROM %s WHERE frame_idx=10' % table)   # 残差已被别的来源认回
        for frame in (0, 1, 2):
            self.anchor(frame)
        self.assertEqual(cluster_anchor_pass(self.conn, self.people, self.original), 0)


class WiringTests(unittest.TestCase):
    """簇锚定提线算一次正式的自动恢复：计数与消费期策略失效都要认这个来源。"""

    def test_cluster_anchor_counts_as_recovery_and_policy_derived(self):
        self.assertIn('cluster_anchor', plans._AUTO_RECOVERY_SOURCES)
        self.assertIn('cluster_anchor', plans._DERIVED_SOURCES)
        self.assertNotIn('cluster_anchor', plans._PRESERVED_SOURCES)


if __name__ == '__main__':
    unittest.main()
