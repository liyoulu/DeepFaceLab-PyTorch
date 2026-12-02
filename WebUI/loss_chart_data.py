"""Read-only chart records with actual iterations; never invent historical times."""
import math
import threading
from pathlib import Path

_lock = threading.Lock()
_cache = {}


def history_payload(history, iteration, *, model_key='', source='cache', limit=10000):
    if not isinstance(history, list) or not isinstance(iteration, int) or iteration < len(history):
        return {'records': [], 'source': source, 'model_key': model_key, 'events': []}
    rows = history[-limit:]
    start = iteration - len(rows) + 1
    records = []
    for offset, row in enumerate(rows):
        if not isinstance(row, (list, tuple)):
            continue
        values = [float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None for v in row]
        if any(v is not None for v in values):
            records.append({'step': start + offset, 'loss': values, 'ts': None})
    return {'records': records, 'source': source, 'model_key': model_key, 'events': [],
            'limited': start > 1, 'last_step': iteration}


def anchored_payload(history, iteration, last_row, *, model_key=''):
    """The trainer mutates history before acquiring the UI cache lock.

    Match the row object captured alongside its iteration, rather than assigning
    the cached iteration to a row appended later by the training thread.
    """
    snapshot = history[-10032:] if isinstance(history, list) else []
    for index in range(len(snapshot) - 1, -1, -1):
        if snapshot[index] is last_row:
            return history_payload(snapshot[:index + 1], iteration, model_key=model_key)
    return history_payload([], None, model_key=model_key, source='pending')


def save_events(model_dir):
    from core import train_summary
    def number(value):
        return value if isinstance(value, (int, float)) and math.isfinite(value) else None
    return [{'step': row['iter'], 'ts': number(row.get('ts')), 'kind': 'save',
             'src': number(row['src']), 'dst': number(row['dst']), 'lr': number(row.get('lr'))}
            for row in train_summary.read(model_dir)]


def checkpoint_payload(model_dir):
    from core import checkpoint_stats
    path = checkpoint_stats.find_checkpoint(model_dir)
    if path is None:
        return history_payload([], None, source='unavailable')
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        with _lock:
            if _cache.get('key') != key:
                data = checkpoint_stats.load(model_dir) or {}
                payload = history_payload(data.get('loss_history'), data.get('iter'),
                                          model_key=str(path.absolute()), source='checkpoint')
                _cache.update(key=key, payload=payload)
            result = dict(_cache['payload'])
        # Save timestamps annotate saves only; they are not per-step timestamps.
        result['events'] = save_events(model_dir)
        return result
    except (OSError, ValueError, TypeError):
        return history_payload([], None, source='unavailable')
