"""Explicit people/model bindings, separate from reference clustering."""
import hashlib
import os
import uuid
from pathlib import Path
import numpy as np


def model_id(path):
    return hashlib.sha256(os.path.normcase(os.path.realpath(path)).encode()).hexdigest()[:20]


def model_label(path):
    return Path(path).stem.removesuffix('_model')


def person_id(source, reference):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, str(source) + ':' + str(reference)))


def profiles(face_db, mapping, source=''):
    people = {}
    for key, value in (face_db or {}).items():
        if key not in mapping:
            continue
        if not isinstance(mapping[key], str):
            raise ValueError(f'人物参考 {key} 的模型设置无效')
        record = value if isinstance(value, dict) else {'embedding': value}
        vector = np.asarray(record.get('embedding', []), np.float32)
        if vector.ndim != 1 or not vector.size or not np.isfinite(vector).all() or np.linalg.norm(vector) <= 0:
            raise ValueError(f'人物参考 {key} 无有效特征，请重新准备')
        pid = record.get('person_id') or person_id(source, key)
        item = people.setdefault(pid, {'model': mapping[key], 'references': []})
        if item['model'] != mapping[key]:
            raise ValueError(f'人物 {pid} 的参考绑定了不同模型，请先解决冲突')
        item['references'].append(vector / np.linalg.norm(vector))
    return people


def identify(embedding, people, threshold=.5):
    embedding = np.asarray(embedding,np.float32)
    if embedding.ndim!=1 or not np.isfinite(embedding).all() or np.linalg.norm(embedding)<=0:
        raise ValueError('人物特征无效，不能确认身份')
    embedding = embedding/np.linalg.norm(embedding)
    ranked = sorted(((max(float(embedding @ ref) for ref in row['references']), pid)
                     for pid, row in people.items()), reverse=True)
    if not ranked:
        return {'status': 'identity_unmatched', 'model': '', 'person_id': '', 'score': None, 'candidates': []}
    score, pid = ranked[0]
    margin = score - ranked[1][0] if len(ranked) > 1 else 2.
    status = ('identity_unmatched' if score < threshold else
              'identity_ambiguous' if margin < .08 else
              'matched' if people[pid]['model'] else 'original_person')
    return {'status': status, 'model': people[pid]['model'] if status == 'matched' else '',
            'person_id': pid if status in ('matched', 'original_person') else '', 'score': score, 'margin': margin,
            'candidates': [{'person_id': p, 'score': s} for s, p in ranked[:3]]}


# 阈值自动校准（实验依据：work/ceiling-lab/levers/阈值按已认回脸校准 与
# levers/换ResNet50特征模型/embed_r50.py 的 calibration 规则）：
# 锚点=L1 用文档阈值直认出的脸（assignment_source=reference、清晰度≥60），
# 校准值=它们对用户原始参考脸相似度的 0.5% 分位，夹在 [0.30, 0.50]。
# 只作为仍未匹配脸的二次判定阈值；防漂移下限 0.25 保持不变。
CALIBRATION_QUANTILE = .005
CALIBRATION_LOW, CALIBRATION_HIGH = .30, .50
CALIBRATION_QUALITY = 60      # 清晰度下限（拉普拉斯方差，与 eval_ceiling.SHARP 同一口径）
DRIFT_FLOOR = .25


def calibrate_threshold(similarities, low=CALIBRATION_LOW, high=CALIBRATION_HIGH,
                        quantile=CALIBRATION_QUANTILE):
    """锚点相似度的低分位 → 二次判定阈值。没有可用锚点时返回 None（不启用二次判定）。"""
    values = np.asarray([float(value) for value in similarities
                         if value is not None and np.isfinite(value)], np.float32)
    if not values.size:
        return None
    return float(min(high, max(low, float(np.quantile(values, quantile)))))


def identify_with_floor(embedding, people, threshold, floor_refs=None, floor=DRIFT_FLOOR):
    """阈值判定 + 防漂移下限：认出的脸对「用户原始参考脸」相似度低于 floor 时拦回。

    floor_refs: {person_id: 参考向量矩阵}（未归一也可以，内部归一）。
    被拦的行保留 score 供排查，但不产生 matched/original_person 结论。
    """
    hit = identify(embedding, people, threshold)
    if hit['status'] not in ('matched', 'original_person') or not floor_refs:
        return hit
    refs = floor_refs.get(hit.get('person_id'))
    if refs is None:
        return hit
    vector = np.asarray(embedding, np.float32)
    vector = vector / max(1e-9, float(np.linalg.norm(vector)))
    if float((np.asarray(refs, np.float32) @ vector).max()) < floor:
        return dict(hit, status='identity_unmatched', model='', person_id='', floor_blocked=True)
    return hit
