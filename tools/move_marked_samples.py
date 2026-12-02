# -*- coding: utf-8 -*-
"""把 WebUI 预览里标记（marked）的样本图单独移到 marked 文件夹。

训练 WebUI（6789 监控器）在预览图上单击格子 → 「标记选中 / 标记并刷新」，
标记记录写在 <workspace>\\marked\\marks.json。本工具读取它，把对应文件
从素材目录移到 marked 文件夹，并留一份 moved_<时间>.json 账目。

用法：
    python tools\\move_marked_samples.py                    # 按默认路径移动
    python tools\\move_marked_samples.py --dry-run          # 只看会动哪些，不动文件
    python tools\\move_marked_samples.py --copy             # 复制而不是移动（原图保留）
    python tools\\move_marked_samples.py --dest D:\\x\\bad    # 指定落地目录
    python tools\\move_marked_samples.py --clear            # 移动完清空标记列表

注意：训练进程运行中不要移动（loader 里还握着旧路径），训练退出后再跑。
"""
import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_MARKS = REPO / 'workspace' / 'marked' / 'marks.json'


def load_items(marks_path):
    if not marks_path.exists():
        return []
    data = json.loads(marks_path.read_text(encoding='utf-8'))
    items = data.get('items') if isinstance(data, dict) else data
    return [i for i in items if isinstance(i, dict) and i.get('path')]


def unique_dest(dest_dir, src: Path):
    """同名不覆盖：<父目录>__<文件名>，冲突加 _1/_2。"""
    stem = f'{src.parent.name}__{src.name}'
    target = dest_dir / stem
    n = 1
    while target.exists():
        target = dest_dir / f'{src.parent.name}__{src.stem}_{n}{src.suffix}'
        n += 1
    return target


def main():
    ap = argparse.ArgumentParser(description='把标记的预览样本移到 marked 文件夹')
    ap.add_argument('--marks', default=str(DEFAULT_MARKS), help='marks.json 路径')
    ap.add_argument('--dest', default=None, help='落地目录（默认 marks.json 同目录）')
    ap.add_argument('--dry-run', action='store_true', help='只演练，不动文件')
    ap.add_argument('--copy', action='store_true', help='复制而非移动')
    ap.add_argument('--clear', action='store_true', help='处理完清空标记列表')
    args = ap.parse_args()

    marks_path = Path(args.marks)
    items = load_items(marks_path)
    if not items:
        print(f'没有标记记录：{marks_path}')
        return 0

    dest_dir = Path(args.dest) if args.dest else marks_path.parent
    if not args.dry_run:
        dest_dir.mkdir(parents=True, exist_ok=True)

    moved, missing, failed = [], [], []
    for it in items:
        src = Path(str(it.get('path')))
        if not src.is_file():
            missing.append(str(src))
            continue
        target = unique_dest(dest_dir, src)
        if args.dry_run:
            moved.append({'from': str(src), 'to': str(target), 'dry_run': True})
            continue
        try:
            if args.copy:
                shutil.copy2(src, target)
            else:
                shutil.move(str(src), str(target))
            moved.append({'from': str(src), 'to': str(target), 'op': 'copy' if args.copy else 'move'})
            it['moved_to'] = str(target)
            it['moved_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        except Exception as e:  # noqa: BLE001
            failed.append({'path': str(src), 'error': str(e)})

    stamp = time.strftime('%Y%m%d_%H%M%S')
    if not args.dry_run:
        log_path = dest_dir / f'moved_{stamp}.json'
        log_path.write_text(json.dumps({'ok': moved, 'missing': missing, 'failed': failed},
                                       ensure_ascii=False, indent=1), encoding='utf-8')
        remaining = [i for i in items if not i.get('moved_to')]
        payload = {'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
                   'items': ([] if args.clear else items)}
        marks_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'账目：{log_path}')

    if args.dry_run:
        verb = '演练（未动文件，可复制 ' if args.copy else '演练（未动文件，将移动 '
        print(f'{verb}{len(moved)} 张，缺失 {len(missing)}，目标 {dest_dir}）')
    else:
        verb = '复制' if args.copy else '移动'
        print(f'{verb}成功 {len(moved)}，缺失 {len(missing)}，失败 {len(failed)}（目标 {dest_dir}）')
    for m in missing[:10]:
        print(f'  缺失：{m}')
    for f in failed[:10]:
        print(f'  失败：{f["path"]} -> {f["error"]}')
    if not args.dry_run and not args.clear:
        print(f'marks.json 保留 {len(remaining)} 条（已处理的带 moved_to 字段），需要清空加 --clear')
    return 0 if not failed else 1


if __name__ == '__main__':
    sys.exit(main())
