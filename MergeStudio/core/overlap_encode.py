"""Experimental ordered PNG input for isolated video-only export."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import contextmanager
import multiprocessing
from pathlib import Path
import shutil
import subprocess
import tempfile


def merged_batches(pool, worker, frames, output_dir, send, stop_event, batch_size=16, stalled=None):
    """Wait for each bounded group, then feed its PNGs in source order."""
    from .export_pipeline import StopRequested

    for start in range(0, len(frames), batch_size):
        batch = [Path(frame) for frame in frames[start:start + batch_size]]
        expected = {int(frame.stem) for frame in batch}
        results = pool.imap_unordered(worker, [str(frame) for frame in batch], chunksize=1)
        for _ in batch:
            while True:
                if stop_event and stop_event.is_set():
                    raise StopRequested('Export cancelled')
                if stalled and stalled():
                    raise RuntimeError('合成阶段长时间无进展，已停止并行编码')
                try:
                    result = results.next(timeout=.2)
                except multiprocessing.TimeoutError:
                    continue
                break
            if not isinstance(result, dict) or result.get('frame_idx') not in expected or result.get('done') != 1:
                raise RuntimeError('并行编码收到了缺失或重复的合成帧')
            expected.remove(result['frame_idx'])
            yield result
        send([output_dir / (frame.stem + '.png') for frame in batch])


@contextmanager
def encode_png_batches(command, stop_event, stalled=None):
    from .export_pipeline import StopRequested, register_child, unregister_child

    def check_stop():
        if stop_event and stop_event.is_set():
            raise StopRequested('Export cancelled')
        if stalled and stalled():
            raise RuntimeError('并行编码长时间无进展')

    check_stop()
    label = 'overlap-encode'
    with tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=errors, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        register_child(label, proc)
        try:
            with ThreadPoolExecutor(max_workers=1) as writer:
                pending = None

                def write(paths):
                    for path in paths:
                        check_stop()
                        with path.open('rb') as frame:
                            shutil.copyfileobj(frame, proc.stdin)
                    proc.stdin.flush()

                def drain():
                    if pending is None:
                        return
                    while True:
                        check_stop()
                        try:
                            pending.result(timeout=.2)
                            return
                        except TimeoutError:
                            if pending.done():
                                pending.result()

                def send(paths):
                    nonlocal pending
                    drain()
                    pending = writer.submit(write, tuple(paths))

                try:
                    yield send
                    drain()
                    proc.stdin.close()
                    while proc.poll() is None:
                        check_stop()
                        try:
                            proc.wait(timeout=.2)
                        except subprocess.TimeoutExpired:
                            pass
                    check_stop()
                    if proc.returncode:
                        raise BrokenPipeError('FFmpeg exited with an error')
                finally:
                    # Stop the reader before joining the writer. A full pipe may
                    # otherwise keep the thread blocked during cancellation.
                    if proc.poll() is None:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                        proc.wait()
        except BrokenPipeError as error:
            errors.seek(max(0, errors.tell() - 4000))
            detail = errors.read().decode(errors='replace').strip()
            raise RuntimeError(f'并行编码失败：{detail or error}') from error
        finally:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
            finally:
                unregister_child(label, proc)
