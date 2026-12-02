"""簇锚定二次判定（恢复阶段的正式一步）：残差脸按「锚定簇」整体提为匹配。

实验依据：work/ceiling-lab/levers/簇锚定二次判定/c2_rescan.py（重扫底座、紧锚
口径：段内 +30、同框双认 0、段外 +8/weak 5；松锚对照证实 track 来源当锚会把
track 自证当增益，已否决）。规则与该实验一致：

- 锚（紧锚）= identity_evidence 里 status ∈ (matched, original_person) 且
  assignment_source ∈ (reference, auto_reference) 的已认回脸。track/
  track_sampled/geometry_recovery/neighbour_reference/continuity 来源一律不当锚；
- 全片 identity_vectors 用 analysis_jobs.auto_person 同款贪心 leader 聚类
  （(frame, face) 键升序、与最近质心的运行均值归一化余弦比大小）；
- 残差脸（status=identity_unmatched 且有特征）所在簇须同时满足：
  ① 簇内紧锚 ≥CLUSTER_MIN_ANCHORS 张、锚占比 ≥CLUSTER_ANCHOR_RATIO，且紧锚
    同属一个人物（实验是单人任务没有这一条；多人同簇时宁可不提，防跨人错换）；
  ② 该帧在 face_data 恰有一张脸（单脸帧）；
  ③ 同帧没有任何已认回脸（不限来源）；
  ④ 对本人物「用户原始参考」的相似度 ≥DRIFT_FLOOR（防漂移下限照旧）；
- 提为匹配的帧各写各的 assignment_source='cluster_anchor' 与自己对锚的分数；
  人物没绑模型时写 original_person（与 identify 的约定一致）。

放在闪断恢复（gaps/geometry）之后跑：此时池子才是全部恢复源处理完的真残差，
同框排除看到的是完整恢复状态——实验正是在完整任务证据上验证的数字。
"""
import json
from collections import Counter, defaultdict

import numpy as np

from . import merge_diagnostics as diag
from .identity_policy import DRIFT_FLOOR

CLUSTER_SIM = .45          # 簇阈值：入簇余弦下限（=analysis_jobs.CLUSTER_SIM，实验主档）
CLUSTER_MIN_ANCHORS = 3    # 簇内紧锚张数下限（实验 MIN_ANCHORS）
CLUSTER_ANCHOR_RATIO = .5  # 簇内紧锚占比下限（实验 RATIO）
SOURCE = 'cluster_anchor'
_TIGHT_SOURCES = ('reference', 'auto_reference')
_MATCHED = ('matched', 'original_person')


def leader_clusters(vectors, sim=CLUSTER_SIM, check=lambda: None):
    """贪心 leader 聚类（analysis_jobs.auto_person 同款）：键升序，与最近质心
    （运行均值归一化）余弦 ≥sim 则入簇并更新质心，否则自立新簇。
    返回 {簇号: [键, ...]}。"""
    keys = sorted(vectors)
    if not keys:
        return {}
    dim = len(vectors[keys[0]])
    cents = np.zeros((len(keys), dim), np.float32)
    sums = np.zeros((len(keys), dim), np.float32)
    counts = np.zeros(len(keys), np.int64)
    labels = {}
    total = 0
    for key in keys:
        vector = vectors[key]
        if total:
            hits = cents[:total] @ vector
            hit = int(np.argmax(hits))
            if float(hits[hit]) >= sim:
                labels[key] = hit
                sums[hit] += vector
                counts[hit] += 1
                centroid = sums[hit] / counts[hit]
                cents[hit] = centroid / np.linalg.norm(centroid)
                continue
        labels[key] = total
        cents[total] = vector
        sums[total] = vector
        counts[total] = 1
        total += 1
        if total % 2048 == 0:
            check()
    members = defaultdict(list)
    for key, label in labels.items():
        members[label].append(key)
    return dict(members)


def cluster_anchor_pass(conn, people, original_refs, check=lambda: None):
    """残差脸的簇锚定二次判定（analyze 与 _replay 共用）。

    conn：已含 identity_vectors/identity_evidence/face_data 的分析库连接；
    people：{person_id: {model, references}}（当前策略的扩充后参考集）；
    original_refs：{person_id: 用户原始参考矩阵}（防漂移下限的比对基准）。

    返回提为匹配的脸数；没有紧锚或没有残差时返回 0（不做任何写入）。
    """
    diag.ensure_vectors_index(conn)
    vectors = {}
    dim = None
    for index, (frame, face, encoded) in enumerate(conn.execute(
            'SELECT frame_idx,face_idx,embedding FROM identity_vectors')):
        if index % 4096 == 0:
            check()
        vector = np.asarray(json.loads(encoded), np.float32)
        norm = float(np.linalg.norm(vector))
        if vector.ndim != 1 or not np.isfinite(vector).all() or norm <= 0 or \
                (dim is not None and len(vector) != dim):
            continue
        dim = len(vector)
        vectors[(frame, face)] = vector / norm
    anchors = {}            # 键 -> 人物（紧锚资格，实验口径）
    pool = {}               # 残差脸键 -> 现有 evidence（提线时在它基础上补字段）
    matched_frames = Counter()   # 门③：帧内有任何已认回脸（不限来源）
    for index, (frame, face, payload) in enumerate(conn.execute(
            'SELECT frame_idx,face_idx,payload FROM identity_evidence')):
        if index % 4096 == 0:
            check()
        row = json.loads(payload)
        status = row.get('status')
        if status in _MATCHED:
            matched_frames[frame] += 1
            if row.get('assignment_source') in _TIGHT_SOURCES and row.get('person_id') in people \
                    and (frame, face) in vectors:
                anchors[(frame, face)] = row['person_id']
        elif status == 'identity_unmatched' and (frame, face) in vectors:
            pool[(frame, face)] = row
    if not anchors or not pool:
        return 0
    face_counts = Counter()
    for frame, count in conn.execute('SELECT frame_idx,COUNT(*) FROM face_data GROUP BY frame_idx'):
        face_counts[frame] = count
    members = leader_clusters(vectors, check=check)
    # 门①逐簇判定一次：紧锚同属一人、张数与占比达标；记下该簇的锚矩阵供逐脸打分。
    verdict = {}
    cluster_of = {}
    for label, keys in members.items():
        for key in keys:
            cluster_of[key] = label
        persons = {anchors[key] for key in keys if key in anchors}
        if len(persons) != 1:
            continue
        cluster_anchors = [key for key in keys if key in anchors]
        if len(cluster_anchors) < CLUSTER_MIN_ANCHORS or \
                len(cluster_anchors) / len(keys) < CLUSTER_ANCHOR_RATIO:
            continue
        person = next(iter(persons))
        verdict[label] = (person, np.stack([vectors[key] for key in cluster_anchors]),
                          len(cluster_anchors))
    floor_refs = {pid: np.asarray(refs, np.float32) for pid, refs in original_refs.items()}
    lifted = []
    blocked = 0
    for key, row in pool.items():
        verdict_key = verdict.get(cluster_of.get(key))
        if verdict_key is None:
            continue
        frame, face = key
        if face_counts.get(frame, 0) != 1:      # 门②：非单脸帧不提
            continue
        if matched_frames.get(frame, 0) > 0:    # 门③：同框有已认回（不限来源）不提
            continue
        vector = vectors[key]
        if float((floor_refs[verdict_key[0]] @ vector).max()) < DRIFT_FLOOR:
            blocked += 1                        # 门④：防漂移下限照旧
            continue
        person, anchor_matrix, anchor_count = verdict_key
        model = people[person]['model']
        evidence = dict(row, status='matched' if model else 'original_person',
                        assignment_source=SOURCE, model=model, person_id=person,
                        score=round(float((anchor_matrix @ vector).max()), 4),
                        cluster_anchors=anchor_count)
        lifted.append((json.dumps(evidence), model, person, frame, face))
    with conn:
        conn.executemany('UPDATE identity_evidence SET payload=? WHERE frame_idx=? AND face_idx=?',
                         ((row[0], row[3], row[4]) for row in lifted))
        conn.executemany('UPDATE face_data SET model=?,face_id=? WHERE frame_idx=? AND face_idx=?',
                         ((row[1], row[2], row[3], row[4]) for row in lifted))
    return len(lifted)
