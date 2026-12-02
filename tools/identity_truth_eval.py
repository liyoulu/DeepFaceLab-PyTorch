"""真实样片验收指标：误换、闪断、新增人物、保留原画比例、预览/导出差异。

只读磁盘上的诊断库（`workspace/merge_diagnostics/<jobId>/analysis.sqlite`），
不启动服务、不加载模型，所以可以在任何一步之后单独跑。

用法：

    # 1) 先跑一次分析 + 一次导出，拿到两个 jobId
    #    （预览用计划 jobId；导出 jobId 在 /api/export/progress 的 analysis_job_id 里）
    python tools/identity_truth_eval.py --plan <计划jobId> --export <导出jobId> \
        --truth MergeStudio/tests/real/truth/mixed.json --document <项目.json>

    # 2) 没有真值时先生成模板，人工改 who 字段
    python tools/identity_truth_eval.py --export <导出jobId> --emit-template truth/mixed.json

真值格式（区间级，人工只标"这段应该是谁"）：

    {"people": {"A": "要换的人", "B": "不能换的人"},
     "segments": [{"start": 0, "end": 119, "who": "A"},
                  {"start": 120, "end": 299, "who": "B"},
                  {"start": 300, "end": 359, "who": "none"}]}

`who` 取值：`A` = 目标（应当被换）、`B` = 另一个人（绝不能换）、`none` = 画面里没有目标。

退出码：误换 B > 0、或缺少导出证据、或真值覆盖不全 → 1（可直接当验收闸门）。
"""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIAGNOSTICS = ROOT / 'workspace' / 'merge_diagnostics'

# 与 identity_plan.NORMAL 保持一致：这些状态都算"这一帧不做合成"。
SWAPPED_STATUSES = {'matched', 'composited'}
ORIGINAL_STATUSES = {'original', 'original_person', 'manual_ignored'}


def job_dir(job_id):
    job_id = str(job_id or '')
    if len(job_id) != 32 or any(c not in '0123456789abcdef' for c in job_id):
        raise SystemExit('任务 ID 无效：' + job_id)
    folder = DIAGNOSTICS / job_id
    if not folder.is_dir():
        raise SystemExit('找不到诊断任务：' + str(folder))
    return folder


def load_records(job_id):
    """返回 {源帧(0 基): {'status':..., 'faces':[...]}}。"""
    folder = job_dir(job_id)
    path = folder / 'analysis.sqlite'
    records = {}
    if not path.is_file():
        return records
    with closing(sqlite3.connect(str(path))) as conn:
        try:
            rows = conn.execute('SELECT frame_idx,payload FROM records').fetchall()
        except sqlite3.Error:
            return records
    for frame, payload in rows:
        try:
            value = json.loads(payload)
        except ValueError:
            continue
        records[int(value.get('frame_idx', frame))] = value
    return records


def frame_decision(record):
    """一帧的决定：有没有换、换了谁、用了哪个模型、有几张脸。"""
    faces = record.get('faces') or []
    swapped = [face for face in faces if frame_face_swapped(face)]
    return dict(
        faces=len(faces),
        swapped=bool(swapped),
        swapped_count=len(swapped),
        boxes=[face.get('face_rect') for face in swapped if face.get('face_rect')],
        models=sorted({face.get('model') for face in swapped if face.get('model')}),
        persons=sorted({face.get('person_id') for face in swapped if face.get('person_id')}),
        status=record.get('status') or '',
    )


def box_iou(a, b):
    try:
        a = [float(v) for v in a]
        b = [float(v) for v in b]
    except (TypeError, ValueError):
        return 0.
    if len(a) != 4 or len(b) != 4:
        return 0.
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[2], b[2]), min(a[3], b[3])
    if right <= left or bottom <= top:
        return 0.
    inter = (right - left) * (bottom - top)
    area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / area if area > 0 else 0.


def duplicates(decision, overlap=.5):
    """同一块区域被合成两次才是真 bug；画面里多点同一个人是合法的。"""
    boxes = decision.get('boxes') or []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            if box_iou(boxes[i], boxes[j]) >= overlap:
                return True
    return False


def frame_face_swapped(face):
    identity = face.get('identity') if isinstance(face.get('identity'), dict) else {}
    status = face.get('status') or identity.get('status') or ''
    model = face.get('model') or identity.get('model') or ''
    return status in SWAPPED_STATUSES and bool(model)


def truth_who(truth, frame):
    for segment in truth.get('segments') or []:
        if int(segment['start']) <= frame <= int(segment['end']):
            return str(segment.get('who') or 'A')
    return None


def declared_persons(truth):
    """真值里声明的所有人物 ID（person_ids 的每个值，字符串或列表）。"""
    out = set()
    for value in (truth.get('person_ids') or {}).values():
        if isinstance(value, str):
            out.add(value)
        elif isinstance(value, (list, tuple)):
            out.update(str(item) for item in value)
    return {item for item in out if item and not item.startswith('<')}


def target_persons(truth):
    """真值里声明的目标人物 ID（person_ids.A 可以是字符串或列表）。"""
    value = (truth.get('person_ids') or {}).get('A')
    if isinstance(value, str):
        return {value} if value and not value.startswith('<') else set()
    if isinstance(value, (list, tuple)):
        return {str(item) for item in value if str(item) and not str(item).startswith('<')}
    return set()


def evaluate(plan_id, export_id, truth, document=None):
    plan = load_records(plan_id) if plan_id else {}
    export = load_records(export_id) if export_id else {}
    frames = sorted(set(plan) | set(export))
    if not frames:
        raise SystemExit('两个任务都没有逐帧证据，先跑分析/导出')

    report = dict(
        frames=len(frames), covered=0, uncovered=[],
        wrong_b=0, swapped_non_target=0, multi_swapped=0, duplicate_swaps=0,
        a_dropout=0, a_missing=0, keep_original=0,
        unexpected_persons=[], preview_export_diff=0, diff_samples=[],
        manual_actions=None, baseline_source=dict(plan=bool(plan), export=bool(export)),
    )
    seen_persons = set()
    targets = target_persons(truth)
    # 分屏/画中画素材一帧里本来就有两张脸；由真值声明这一帧最多允许几处合成。
    swap_limit = int(truth.get('max_swaps_per_frame') or 1)
    report['max_swaps_per_frame'] = swap_limit

    for frame in frames:
        who = truth_who(truth, frame)
        if who is None:
            if len(report['uncovered']) < 50:
                report['uncovered'].append(frame)
            continue
        report['covered'] += 1
        before = frame_decision(plan.get(frame, {}))
        after = frame_decision(export.get(frame, {}))
        decision = after if export else before
        seen_persons.update(decision['persons'])

        if who == 'B' and decision['swapped']:
            report['wrong_b'] += 1
        # 逐脸不变量：换掉的每一张脸都必须是目标人物；一帧里不该出现两处合成。
        # 这条不依赖"这一段是谁"，所以同框镜头也能判。
        if targets and decision['swapped']:
            if set(decision['persons']) - targets:
                report['swapped_non_target'] += 1
        if decision['swapped_count'] > swap_limit:
            report['multi_swapped'] += 1
        if duplicates(decision):
            report['duplicate_swaps'] += 1
        if who == 'A':
            # "有没有脸"看计划侧记录：计划会保留对齐失败的检测（提醒"这里有脸但用不了"），
            # 导出侧只记录真正进入 face_data 的脸。用导出侧判断会把 118 帧误算成"未检出"。
            if before['faces'] and not decision['swapped']:
                # 画面里有脸却没换：这是"闪断"（含被误判成原画/未匹配）。
                report['a_dropout'] += 1
            if not before['faces']:
                report['a_missing'] += 1
        if decision['status'] in ORIGINAL_STATUSES:
            report['keep_original'] += 1
        if plan and export:
            key = lambda row: (row['swapped'], tuple(row['models']), tuple(row['persons']))
            if key(before) != key(after):
                report['preview_export_diff'] += 1
                if len(report['diff_samples']) < 20:
                    report['diff_samples'].append(dict(frame=frame, before=before, after=after))

    declared = declared_persons(truth)
    report['unexpected_persons'] = sorted(seen_persons - declared) if declared else []
    report['per_face_check'] = 'ok' if targets else 'skipped（真值没填 person_ids.A）'
    total = report['covered'] or 1
    report['keep_original_ratio'] = round(report['keep_original'] / total, 4)
    report['wrong_b_ratio'] = round(report['wrong_b'] / total, 4)
    if document:
        report['manual_actions'] = count_manual_actions(document)
    return report


def count_manual_actions(document):
    """人工动作次数：忽略 + 确认 + 整段保留原画（按记录条数，不按帧）。"""
    ignored = confirmed = originals = 0
    for asset in document.get('assets') or []:
        ignored += len(asset.get('identityIgnored') or [])
        confirmed += len(asset.get('identityConfirms') or [])
        originals += len(asset.get('identityOriginalRanges') or [])
    return dict(ignored=ignored, confirmed=confirmed, original_ranges=originals,
                total=ignored + confirmed + originals)


def emit_template(export_id, destination):
    """把导出结果压成待填真值：先按"换没换"切段，人工只需改 who。"""
    records = load_records(export_id)
    segments, current = [], None
    for frame in sorted(records):
        decision = frame_decision(records[frame])
        if decision['faces'] == 0:
            who = 'none'
        else:
            who = 'A' if decision['swapped'] else '?'
        if current and current['who'] == who and current['end'] + 1 == frame:
            current['end'] = frame
            continue
        current = dict(start=frame, end=frame, who=who)
        segments.append(current)
    payload = dict(
        note='人工把 who 改成 A / B / none；? 表示脚本不确定，必须人工判断',
        source=dict(export=export_id),
        people=dict(A='要换的人', B='不能换的人'),
        segments=segments,
    )
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf8')
    return target, len(segments)


def gate(report, require_export=True):
    """验收闸门：返回失败原因列表（空 = 通过）。"""
    failures = []
    if require_export and not report['baseline_source']['export']:
        failures.append('缺少导出逐帧证据（导出 jobId 没传，或导出没写完就中断）')
    if report['wrong_b'] > 0:
        failures.append('误换 B：%d 帧（必须为 0）' % report['wrong_b'])
    if report['swapped_non_target'] > 0:
        failures.append('换掉了非目标人物：%d 帧（必须为 0）' % report['swapped_non_target'])
    if report['duplicate_swaps'] > 0:
        failures.append('同一块区域被合成两次：%d 帧（必须为 0）' % report['duplicate_swaps'])
    if report['covered'] == 0:
        failures.append('真值没有覆盖任何一帧')
    elif report['uncovered']:
        failures.append('真值覆盖不全：%d 帧未标注（例：%s）'
                        % (len(report['uncovered']), report['uncovered'][:8]))
    if report['unexpected_persons']:
        failures.append('出现了真值未声明的人物：%s' % report['unexpected_persons'])
    return failures


def show(report, failures):
    print('帧数 %d · 真值覆盖 %d · 保留原画 %.1f%%'
          % (report['frames'], report['covered'], 100 * report['keep_original_ratio']))
    print('误换 B %d 帧 · 换掉非目标 %d 帧 · 重复合成 %d 帧 · 多处合成 %d 帧（信息项）· A 闪断 %d 帧 · A 未检出 %d 帧 · 错误新增人物 %s'
          % (report['wrong_b'], report['swapped_non_target'], report['duplicate_swaps'],
             report['multi_swapped'], report['a_dropout'], report['a_missing'],
             report['unexpected_persons'] or '无'))
    if report['baseline_source']['export']:
        print('预览/导出决定差异 %d 帧' % report['preview_export_diff'])
    if report.get('per_face_check', 'ok') != 'ok':
        print('逐脸不变量：%s（"换掉非目标"不判）' % report['per_face_check'])
    if report['manual_actions']:
        print('人工动作 %s' % json.dumps(report['manual_actions'], ensure_ascii=False))
    for sample in report['diff_samples'][:5]:
        print('  差异样例 %s' % json.dumps(sample, ensure_ascii=False))
    print('结果：' + ('通过' if not failures else '未通过'))
    for reason in failures:
        print('  [x] ' + reason)


def main(argv=None):
    # Windows 控制台默认 GBK：中文和符号会直接抛 UnicodeEncodeError。
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description='真实样片身份验收指标')
    parser.add_argument('--plan', help='自动处理（预览）的诊断任务 ID')
    parser.add_argument('--export', help='导出作业写入的诊断任务 ID')
    parser.add_argument('--truth', help='人工真值 JSON')
    parser.add_argument('--document', help='项目 JSON（用于统计人工动作次数）')
    parser.add_argument('--emit-template', help='生成待填真值到这个路径（需要 --export）')
    parser.add_argument('--json-out', help='把完整报告写到这个文件')
    parser.add_argument('--diagnostics', help='诊断库根目录（隔离实例用它，默认 workspace/merge_diagnostics）')
    parser.add_argument('--allow-missing-export', action='store_true',
                        help='只看预览计划（不作出门禁判定）')
    args = parser.parse_args(argv)

    global DIAGNOSTICS
    if args.diagnostics:
        DIAGNOSTICS = Path(args.diagnostics).resolve()

    if args.emit_template:
        if not args.export:
            parser.error('--emit-template 需要 --export')
        target, count = emit_template(args.export, args.emit_template)
        print('已生成 %d 段待填真值：%s' % (count, target))
        return 0

    if not args.truth:
        parser.error('需要 --truth（或先用 --emit-template 生成）')
    truth = json.loads(Path(args.truth).read_text('utf8'))
    document = json.loads(Path(args.document).read_text('utf8')) if args.document else None
    report = evaluate(args.plan, args.export, truth, document)
    failures = [] if args.allow_missing_export and not args.export else gate(report, bool(args.export))
    show(report, failures)
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(
            json.dumps(dict(report=report, failures=failures), ensure_ascii=False, indent=1),
            encoding='utf8')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
