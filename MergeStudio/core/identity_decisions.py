"""人工复核决定的消费期叠加层。

规矩只有一条：**分析结果只读，人的决定盖在上面**。

所以"忽略这个误检框""这一帧就是 A"不会改写体检报告，而是作为 asset 上的记录
（`identityIgnored` / `identityConfirms`）在 `faces_at` 里叠加。这样：

- 重新分析不会抹掉人的决定（决定不在分析结果里）；
- 点一次确认不需要重跑分析（改的是 policy 层，不是 analysis 层）；
- 预览和导出调用**同一个** `apply()`，所以两边不可能得出不同结论。

记录是**逐帧**的：`{frame, rect}`。跨多帧的批量确认由界面展开成多条，
好处是这里不需要猜"这个人下一帧还在不在"，确定性优先。
"""
import numpy as np

IOU_MIN = .5        # 与候选框的最小重叠；低于它视为"不是同一张脸"
IOU_MARGIN = .2     # 与次优候选的最小差距；差距太小视为分不清，不套用


def _rect(value):
    try:
        rect = [float(v) for v in value]
    except (TypeError, ValueError):
        return None
    return rect if len(rect) == 4 and all(np.isfinite(rect)) else None


def _iou(a, b):
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[2], b[2]), min(a[3], b[3])
    if right <= left or bottom <= top:
        return 0.
    intersection = (right - left) * (bottom - top)
    area = max(0., a[2] - a[0]) * max(0., a[3] - a[1]) + \
        max(0., b[2] - b[0]) * max(0., b[3] - b[1]) - intersection
    return float(intersection / area) if area > 0 else 0.


def match(rect, faces):
    """按框找唯一对应的脸；分不清就返回 None（宁可不套用，也不认错人）。"""
    rect = _rect(rect)
    if rect is None:
        return None
    scored = []
    for index, face in enumerate(faces):
        other = _rect(face.get('face_rect') or [])
        if other is None:
            continue
        overlap = _iou(rect, other)
        if overlap >= IOU_MIN:
            scored.append((overlap, index))
    scored.sort(reverse=True)
    if not scored:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < IOU_MARGIN:
        return None
    return scored[0][1]


def normalize(asset):
    """把 asset 上的决定压成按帧索引的紧凑结构（可直接 JSON 存进计划行）。"""
    frames = {}

    def bucket(frame):
        return frames.setdefault(str(int(frame)), {'ignore': [], 'confirm': []})

    def current(row):
        # A relink preserves old decisions for recovery, not for automatic
        # application to a different source. Newly reviewed boxes carry the
        # current fingerprint and can be used without reviving old rows.
        return not (asset or {}).get('identityDecisionsStale') or (
            bool((asset or {}).get('fingerprint')) and row.get('fingerprint') == asset['fingerprint'])

    for row in (asset or {}).get('identityIgnored') or []:
        if not current(row):
            continue
        frame, rect = row.get('frame'), _rect(row.get('rect') or [])
        if isinstance(frame, bool) or not isinstance(frame, int) or frame < 0 or rect is None:
            continue
        bucket(frame)['ignore'].append(rect)

    for row in (asset or {}).get('identityConfirms') or []:
        if not current(row):
            continue
        frame, rect = row.get('frame'), _rect(row.get('rect') or [])
        person = str(row.get('personId') or '')
        if isinstance(frame, bool) or not isinstance(frame, int) or frame < 0 or rect is None or not person:
            continue
        bucket(frame)['confirm'].append([rect, person, str(row.get('model') or '')])

    return frames


def apply(faces, decisions, frame):
    """把某一帧的人工决定盖到 faces 上；返回 (faces, 报告)。

    - 忽略：状态记为 manual_ignored，不参与合成，但**不等于这一帧没有人脸**；
    - 确认：状态记为 matched/manual；该人物没有模型时退化为 original_person；
    - 同一张脸同时被忽略和确认时，确认优先（人明确指定了是谁）；
    - 分不清对应哪张脸时不套用，并记进报告，交给用户再看一眼。
    """
    report = {'confirmed': 0, 'ignored': 0, 'unresolved': []}
    if not decisions:
        return faces, report
    rows = decisions.get(str(int(frame))) if isinstance(decisions, dict) else None
    if not rows:
        return faces, report
    result = [dict(face) for face in faces]

    for rect in rows.get('ignore') or []:
        index = match(rect, result)
        if index is None:
            report['unresolved'].append([int(frame), rect, 'ignore'])
            continue
        result[index]['identity'] = dict(status='manual_ignored', assignment_source='manual',
                                        model='', person_id='')
        report['ignored'] += 1

    for rect, person, model in rows.get('confirm') or []:
        index = match(rect, result)
        if index is None:
            report['unresolved'].append([int(frame), rect, 'confirm'])
            continue
        identity = dict(status='matched' if model else 'original_person', assignment_source='manual',
                        model=model, person_id=person, score=1.0)
        result[index]['identity'] = identity
        report['confirmed'] += 1

    return result, report


def decide(status, model):
    """把"人物 + 模型"翻译成导出侧认识的状态，避免两处各写一套判断。"""
    if model:
        return 'matched', model
    if status == 'manual_ignored':
        return 'manual_ignored', ''
    return 'original_person', ''
