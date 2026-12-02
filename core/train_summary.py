"""保存摘要的旁路记录（给看板用）。

背景：看板的「保存均值 / 漂移 Δ/H」原来只从训练进程的 stdout 日志里解析
（`WebUI/training_output.py`：psutil 打开文件 + 正则）。从控制台直接 `python main.py train`
启动时 stdout 不落盘，看板就一个字节都读不到 —— ITER/SPEED 正常，而
LR、SRC/DST MEAN、SRC/DST Δ/H 全显示「—」（用户 2026-10-21 遇到的就是这个）。

训练每次保存时顺手往 `<model_dir>/.train_summary.jsonl` 追加一行，
看板在没有日志文件时回退读它，和启动方式无关。

记录格式（一行一条 JSON）：
    {"iter": 4026559, "time": "19:25:20", "ts": 1792580720.5, "lr": 1e-05, "src": 0.0831, "dst": 0.1042}
`ts` 是 Unix 时间戳（算 Δ/H 用），`lr` 可能缺省。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

FILENAME = '.train_summary.jsonl'
MAX_BYTES = 256 * 1024
KEEP_RECORDS = 200

_LOCK = threading.Lock()


def path_for(model_dir) -> Path:
    """模型目录下那份摘要文件（调用方给 workspace/model_xxx 这类目录）。"""
    return Path(model_dir) / FILENAME


def append(model_dir, record: dict) -> Path:
    """追加一条保存摘要。文件超过上限就瘦身到最近 KEEP_RECORDS 条。

    只做"整份原子替换"（tmp + os.replace），不会留下写了一半的行。
    任何 IO 失败都吞掉：训练不能因为看板的数据源出问题而中断。
    """
    path = path_for(model_dir)
    line = (json.dumps(record, ensure_ascii=False, sort_keys=True) + '\n').encode('utf-8')
    with _LOCK:
        try:
            data = path.read_bytes() if path.exists() else b''
        except OSError:
            data = b''
        data += line
        if len(data) > MAX_BYTES:
            keep = data.split(b'\n')[-KEEP_RECORDS - 1:]
            data = b'\n'.join(part for part in keep if part)
            data = data + b'\n' if data else b''
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            staging = path.with_name(path.name + '.tmp')
            staging.write_bytes(data)
            os.replace(staging, path)
        except OSError:
            pass
    return path


def read(model_dir, limit: int = KEEP_RECORDS) -> list[dict]:
    """读回记录（坏行/坏字段跳过），按迭代升序。"""
    try:
        text = path_for(model_dir).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return []
    records = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        try:
            record = {'iter': int(item['iter']), 'time': str(item['time']),
                      'src': float(item['src']), 'dst': float(item['dst'])}
        except (KeyError, TypeError, ValueError):
            continue
        for key in ('ts', 'lr'):
            if item.get(key) is not None:
                try:
                    record[key] = float(item[key])
                except (TypeError, ValueError):
                    pass
        records.append(record)
    records.sort(key=lambda record: record['iter'])
    return records[-limit:] if limit else records
