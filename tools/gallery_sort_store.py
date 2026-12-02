"""Persist the last successful view order beside each album, without changing photos."""
import json
import os
from pathlib import Path
import threading

_lock = threading.Lock()


def load_sort(directory):
    try:
        data = json.loads((Path(directory)/'.gallery-sort.json').read_text(encoding='utf-8'))
        if data.get('version') != 1 or data.get('by') not in ('blur','hist','loss','refcheck'):
            return None
        if not isinstance(data.get('faces'),list) or not all(isinstance(f,str) for f in data['faces']):
            return None
        return data
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def save_sort(directory, state):
    file = Path(directory)/'.gallery-sort.json'
    with _lock:
        if state is None:
            file.unlink(missing_ok=True)
            return
        temp = file.with_suffix('.json.tmp')
        temp.write_text(json.dumps(dict(state,version=1),ensure_ascii=False),encoding='utf-8')
        os.replace(temp,file)
