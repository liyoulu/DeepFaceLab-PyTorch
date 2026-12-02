"""Recoverable sample moves, scoped to verified training roots and preview batches."""
import json
import os
from pathlib import Path
import secrets
import threading


def move_exclusive(source, destination):
    """Never replace a file, including a file created between check and move."""
    if os.name == 'nt':
        source.rename(destination)  # Windows rename fails if destination exists.
    else:
        os.link(source, destination)
        try:
            source.unlink()
        except OSError:
            destination.unlink()
            raise


class PreviewTrash:
    def __init__(self, roots, journal):
        self.roots = tuple(Path(root).resolve() for root in roots)
        self.journal = Path(journal)
        self.lock = threading.RLock()
        self.operations = []
        if self.journal.is_file():
            data = json.loads(self.journal.read_text(encoding='utf-8'))
            self.operations = data.get('operations', [])

    def _save(self):
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.journal.with_suffix('.tmp')
        temporary.write_text(json.dumps({'operations': self.operations}, ensure_ascii=False), encoding='utf-8')
        os.replace(temporary, self.journal)

    def _root(self, path):
        resolved = Path(path).resolve()
        return next((root for root in self.roots if resolved.parent == root), None)

    def status(self):
        with self.lock:
            pending = [op for op in self.operations if any(x['state'] in ('moved', 'planned') for x in op['files'])]
            paths = [item['display_path'] for operation in pending for item in operation['files']
                     if item['state'] == 'moved' or
                     (item['state'] == 'planned' and Path(item['destination']).is_file())]
            return {'undo_id': pending[-1]['id'] if pending else None, 'undo_count': len(pending),
                    'trashed_paths': paths}

    def trash(self, paths, allowed_paths):
        with self.lock:
            allowed = {os.path.normcase(str(Path(p).resolve())) for p in allowed_paths}
            operation = {'id': secrets.token_hex(16), 'files': []}
            errors, moved = [], []
            for raw in dict.fromkeys(paths):
                path = Path(raw).resolve()
                root = self._root(path)
                if not root or os.path.normcase(str(path)) not in allowed:
                    errors.append({'path': raw, 'error': '文件不属于当前缓存预览或训练目录，请刷新后重新选择'})
                    continue
                if not path.is_file():
                    errors.append({'path': raw, 'error': '原文件不存在，可能已移入回收站'})
                    continue
                destination = root.parent / (root.name + '_trash') / operation['id'] / path.name
                record = {'source': str(path), 'destination': str(destination), 'display_path': raw, 'state': 'planned'}
                operation['files'].append(record)
                if operation not in self.operations:
                    self.operations.append(operation)
                self._save()  # Recovery record exists before the filesystem move.
                try:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    move_exclusive(path, destination)
                    record['state'] = 'moved'
                    moved.append(raw)
                except OSError as error:
                    record['state'] = 'failed'
                    errors.append({'path': raw, 'error': str(error)})
                self._save()
            return {'moved': len(moved), 'moved_paths': moved, 'errors': errors, **self.status()}

    def undo(self, operation_id):
        with self.lock:
            if not operation_id or operation_id != self.status()['undo_id']:
                raise ValueError('只能撤销最近一次未恢复的删除')
            operation = next(op for op in self.operations if op['id'] == operation_id)
            restored, errors = [], []
            for record in operation['files']:
                if record['state'] not in ('moved', 'planned'):
                    continue
                source, destination = Path(record['source']), Path(record['destination'])
                root = self._root(source)
                expected = root.parent / (root.name + '_trash') / operation['id'] / source.name if root else None
                if not root or destination != expected or destination.resolve() != expected:
                    errors.append({'path': record['display_path'], 'error': '恢复记录不属于当前训练目录'})
                    continue
                if record['state'] == 'planned' and source.is_file() and not destination.exists():
                    record['state'] = 'failed'
                    continue
                try:
                    move_exclusive(destination, source)
                    record['state'] = 'restored'
                    restored.append(record['display_path'])
                except OSError as error:
                    errors.append({'path': record['display_path'], 'error': '原位置重名或恢复失败：' + str(error)})
            self._save()
            return {'restored': len(restored), 'restored_paths': restored, 'errors': errors, **self.status()}
