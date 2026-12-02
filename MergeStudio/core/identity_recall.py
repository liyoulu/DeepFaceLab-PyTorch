"""断裂帧召回判定：用 identify() 的分数 + 邻居一致性，分三档。

设计约束（2026-10-25 与用户确认）：
- 尺子只有一把：identify()（参考集最大值）+ person['match'] 阈值；
- 不全局降阈值，只对"被邻居证据包围"的帧做有界局部放宽；
- 输出要能直接喂给导出的 identity_threshold_ranges（局部区间覆盖）。

判定规则：
  1. 该帧 status 为 identity_unmatched / identity_ambiguous（即断裂）；
  2. 前后各 span 帧里至少 min_neighbors 帧被判成同一个人 P；
  3. 该帧对 P 的分数 >= threshold - tolerance。
三项全满足 → auto（可自动接回）
满足 1、2 但分数不够 → review（需人工确认）
其余 → unresolved
"""
from __future__ import annotations

BREAK_STATUSES = ('identity_unmatched', 'identity_ambiguous')


def _frames(records):
    """\u628a\u8bb0\u5f55\u6574\u7406\u6210 {frame: record}\uff0c\u5e76\u4fdd\u8bc1\u5e27\u53f7\u8fde\u7eed\u53ef\u6bd4\u3002"""
    out = {}
    for row in records or []:
        if not isinstance(row, dict):
            continue
        try:
            frame = int(row.get('frame'))
        except (TypeError, ValueError):
            continue
        out[frame] = row
    return out


def _person_of(record):
    """\u5df2\u7ecf\u88ab\u5224\u4e3a\u67d0\u4eba\u7684\u5e27\uff0c\u8fd4\u56de person_id\uff1b\u5426\u5219 None\u3002"""
    if not record or record.get('status') != 'matched':
        return None
    return record.get('person_id') or None


def _score_of(record):
    try:
        value = float(record.get('score'))
    except (TypeError, ValueError):
        return None
    return value if value == value else None       # \u6392\u9664 NaN


def classify(records, threshold=0.5, tolerance=0.08, span=2, min_neighbors=3):
    """\u628a\u65ad\u88c2\u5e27\u5206\u6210 auto / review / unresolved \u4e09\u6863\u3002

    records: [{'frame', 'status', 'score', 'person_id'}, ...]
    """
    table = _frames(records)
    frames = sorted(table)
    try:
        threshold = float(threshold)
    except (TypeError, ValueError):
        threshold = 0.5
    try:
        tolerance = float(tolerance)
    except (TypeError, ValueError):
        tolerance = 0.08
    floor = threshold - tolerance

    auto, review, unresolved = [], [], []
    for frame in frames:
        record = table[frame]
        if record.get('status') not in BREAK_STATUSES:
            continue
        neighbours = {}
        for delta in range(-span, span + 1):
            if delta == 0:
                continue
            other = table.get(frame + delta)
            person = _person_of(other)
            if person:
                neighbours[person] = neighbours.get(person, 0) + 1
        if not neighbours:
            unresolved.append({'frame': frame, 'reason': 'no-neighbours'})
            continue
        person, votes = max(neighbours.items(), key=lambda item: item[1])
        if votes < min_neighbors:
            unresolved.append({'frame': frame, 'reason': 'few-neighbours',
                               'person_id': person, 'votes': votes})
            continue
        score = _score_of(record)
        entry = {'frame': frame, 'person_id': person, 'votes': votes, 'score': score}
        if score is not None and score >= floor:
            flag = 'identity_unmatched' if record.get('status') == 'identity_unmatched' else None
            entry['reason'] = 'score-within-tolerance'
            entry['threshold'] = round(min(threshold, max(floor, score)), 4)
            entry['status'] = flag
            auto.append(entry)
        else:
            entry['reason'] = 'score-too-low' if score is not None else 'no-score'
            review.append(entry)

    return {
        'threshold': threshold,
        'tolerance': tolerance,
        'floor': round(floor, 4),
        'auto': auto,
        'review': review,
        'unresolved': unresolved,
        'ranges': ranges_for(auto, threshold),
    }


def ranges_for(entries, threshold):
    """\u628a\u81ea\u52a8\u63a5\u56de\u7684\u5e27\u5408\u5e76\u6210\u5bfc\u51fa\u9700\u8981\u7684\u5c40\u90e8\u533a\u95f4\u3002"""
    out = []
    for entry in sorted(entries, key=lambda row: row['frame']):
        frame = entry['frame']
        value = float(entry.get('threshold') or threshold)
        if out and out[-1]['end'] + 1 == frame and abs(out[-1]['threshold'] - value) < 1e-9:
            out[-1]['end'] = frame
        else:
            out.append({'start': frame, 'end': frame, 'threshold': round(value, 4)})
    return out


def reference_count(frames):
    """片段越长，角度越多，参考张数才跟着加。
    短片段角度几乎不变，多取只是浪费。
    """
    try:
        frames = int(frames)
    except (TypeError, ValueError):
        return 1
    if frames < 150:
        return 1
    if frames < 600:
        return 3
    return 5


def pick_references(vectors, count, min_sim=0.45, max_sim=0.95):
    """从候选向量里挑出「同一人但角度不同」的参考。

    - min_sim: 太不像的不要（不是同一人）
    - max_sim: 太像的也不要（重复角度，对覆盖没帮助）
    策略：先选与均值最接近的一张作为锚点，再贪心地挑「与已选集合最不相似但仍够像」的。
    """
    import numpy as np
    rows = []
    for vector in vectors or []:
        arr = np.asarray(vector, np.float32).ravel()
        norm = float(np.linalg.norm(arr))
        if arr.size and norm > 0 and np.isfinite(arr).all():
            rows.append(arr / norm)
    if not rows:
        return []
    # 先去重：完全一样的参考（同一帧/重复帧）对角度覆盖没帮助
    unique = []
    for vec in rows:
        if any(float(vec @ other) > 0.999 for other in unique):
            continue
        unique.append(vec)
    rows = unique
    limit = max(1, int(count))
    if len(rows) <= limit:
        return rows
    centroid = np.mean(rows, axis=0)
    centroid = centroid / (np.linalg.norm(centroid) + 1e-8)
    chosen = [max(rows, key=lambda v: float(v @ centroid))]
    while len(chosen) < limit:
        best, best_score = None, -2.0
        for candidate in rows:
            if any(float(candidate @ c) > 0.999 for c in chosen):
                continue
            sims = [float(candidate @ c) for c in chosen]
            if min(sims) < min_sim:            # 不够像，不是同一人
                continue
            score = 1.0 - max(sims)            # 越不像越好（角度越分散）
            if max(sims) > max_sim:            # 重复角度，没价值
                continue
            if score > best_score:
                best, best_score = candidate, score
        if best is None:
            break
        chosen.append(best)
    return chosen
