"""Own only export pools/managers; never discover or kill unrelated processes."""
from contextlib import contextmanager
import threading


_lock = threading.RLock()
_resources = {}


def _processes(resource):
    if hasattr(resource, '_pool'):
        return list(resource._pool)
    proc = getattr(resource, '_process', None)
    return [proc] if proc is not None else []


def _dispose(resource):
    # Pool.terminate() itself joins helper threads. Keep a driver/native-call
    # hang out of the HTTP thread and bound our wait, including on Windows.
    with _lock:
        entry = _resources.get(id(resource))
        if entry is None:
            return []
        processes = _processes(resource)
        done = entry['done']
        if not entry['closing']:
            entry['closing'] = True

            def close():
                try:
                    if hasattr(resource, '_pool'):
                        resource.terminate()
                        resource.join()
                    else:
                        resource.shutdown()
                except Exception as error:
                    entry['error'] = error
                finally:
                    done.set()

            threading.Thread(target=close, daemon=True, name='export-resource-close').start()
    if not done.wait(1):
        # Only Process objects belonging to this registered export resource.
        for proc in processes + _processes(resource):
            if proc.is_alive():
                proc.kill()
        done.wait(2)
    alive = [proc.pid for proc in processes + _processes(resource) if proc.is_alive()]
    if not done.is_set() or alive:
        raise RuntimeError(f'导出子进程尚未退出，暂不能开始新任务: {sorted(set(alive))}')
    if entry.get('error'):
        raise RuntimeError('导出进程池回收失败') from entry['error']
    with _lock:
        _resources.pop(id(resource), None)
    return sorted({proc.pid for proc in processes if proc.pid})


@contextmanager
def _owned(resource):
    with _lock:
        _resources[id(resource)] = {'resource': resource, 'done': threading.Event(), 'closing': False}
    try:
        yield resource
    finally:
        _dispose(resource)


@contextmanager
def managed_pool(context, *args, **kwargs):
    with _owned(context.Pool(*args, **kwargs)) as pool:
        yield pool


@contextmanager
def managed_manager(context):
    with _owned(context.Manager()) as manager:
        yield manager


def kill_export_workers():
    with _lock:
        # Keep references independent of concurrent context exits.
        objects = [entry['resource'] for entry in _resources.values()]
    killed = []
    errors = []
    for resource in objects:
        try:
            killed.extend(_dispose(resource))
        except Exception as error:
            errors.append(str(error))
    if errors:
        raise RuntimeError('; '.join(errors))
    return sorted(set(killed))
