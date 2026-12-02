"""Real spawn processes, without importing a model or opening CUDA."""
import multiprocessing
import time

import pytest

from MergeStudio.core.export_resources import managed_pool, managed_manager, kill_export_workers


def test_exception_reaps_real_pool_and_manager():
    ctx = multiprocessing.get_context('spawn')
    with pytest.raises(ValueError, match='missing model'):
        with managed_pool(ctx, processes=2) as pool, managed_manager(ctx) as manager:
            workers = list(pool._pool) + [manager._process]
            pool.apply_async(time.sleep, (60,))
            raise ValueError('missing model')
    assert all(not process.is_alive() for process in workers)
    assert kill_export_workers() == []


def test_reset_reaps_only_registered_export_pool():
    ctx = multiprocessing.get_context('spawn')
    unrelated = ctx.Process(target=time.sleep, args=(60,))
    unrelated.start()
    try:
        with managed_pool(ctx, processes=2) as pool:
            workers = list(pool._pool)
            pool.apply_async(time.sleep, (60,))
            killed = kill_export_workers()
            assert set(killed) == {p.pid for p in workers}
            assert all(not p.is_alive() for p in workers)
            assert unrelated.is_alive()
    finally:
        unrelated.kill()
        unrelated.join(timeout=5)
