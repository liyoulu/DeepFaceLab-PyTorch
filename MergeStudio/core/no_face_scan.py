"""Face coverage scan with a fast sweep and optional dense absence verification.

The editor can apply verified absence as original footage. Unknown observations
remain reviewable. Cancelled work is resumable from per-source evidence.
"""
import hashlib
import json
import math
import os
import threading
import time
import uuid
from pathlib import Path

import cv2
import numpy as np


class ScanCancelled(Exception):
    pass


class ScanBusy(RuntimeError):
    pass


def video_identity(video):
    path = Path(os.path.abspath(video))
    stat = path.stat()
    return [str(path), stat.st_size, stat.st_mtime_ns]


SCAN_VERSION = 5
MIN_ORIGINAL_SECONDS = 2.0
VERIFY_BLOCK_SECONDS = 8.0      # the sampling scan only
CUT_THRESHOLD = .28             # the shot change rule the identity analysis uses
BATCH = 8                       # frames per light pass; only useful on the graphics card


def iter_frames(video, stop, progress, wanted=None, end=None, checkpoint=None):
    """逐帧扫描的公共内核（人物粗扫与旧无脸扫描共用）。

    统一：打开与帧数/帧率校验、取消检查（stop.is_set + stop.wait(.002)）、
    进度节流（每 10 帧 + 最后一帧）、解码失败语义（image=None，由调用方定夺）。
    yield (frame_idx, image|None, fps, total)；读完自动释放句柄。
    """
    cap = cv2.VideoCapture(str(video))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not cap.isOpened() or not math.isfinite(fps) or fps <= 0 or total <= 0:
            raise ValueError('无法读取视频或帧率')
        for frame in range(total if end is None else min(total, end + 1)):
            if checkpoint:
                checkpoint()
            if stop.is_set():
                raise ScanCancelled()
            if wanted is None or wanted(frame, fps, total):
                ok, image = cap.read()
                yield frame, image if ok else None, fps, total
            elif not cap.grab():
                yield frame, None, fps, total
            else:
                image = None
            if frame % 10 == 0 or frame == total - 1:
                progress(frame + 1, total)
            # Yield between frames so the scan does not monopolize a UI worker.
            if image is not None and stop.wait(.002):
                raise ScanCancelled()
    finally:
        cap.release()


def _decoded(cap, total, first):
    """Yield (index, image or None) from `first` to the end, in order.

    A frame that does not decode is retried once at its position. If it still fails, the
    scan jumps ahead in growing steps until a frame decodes again and then bisects back
    to the first readable one, so readable frames are never declared undecodable by
    approximation. Everything skipped is yielded as None; nothing is guessed for it.
    """
    index, unreadable, seek = first, [], first > 0
    while index < total:
        if seek:
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
        ok, image = cap.read()
        if not ok and not unreadable:
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, image = cap.read()
        seek = False
        if ok:
            for skipped in unreadable:
                yield skipped, None
            unreadable = []
            yield index, image
            index += 1
            continue
        unreadable.append(index)
        index += 1
        step = 1
        while index < total:
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            if cap.read()[0]:
                low = index - step // 2       # the last frame known to be unreadable
                high = index
                while high - low > 1:
                    middle = (low + high) // 2
                    cap.set(cv2.CAP_PROP_POS_FRAMES, middle)
                    if cap.read()[0]:
                        high = middle
                    else:
                        low = middle
                index, seek = high, True      # read it again in order on the next pass
                break
            index = min(total, index + step)
            step *= 2
        # One unreadable block: from the frame that failed up to the first readable one.
        unreadable.extend(range(unreadable[-1] + 1, min(index, total)))
    for skipped in unreadable:
        yield skipped, None


def _sweep(cap, rows, first, fps, stop, progress, checkpoint, detector, verifier, evidence, recheck):
    """Decode from `first` on and fill `rows`. Returns (timings, whether the recheck budget ran out)."""
    from .scan_candidates import RECHECK_BUDGET, Tracker, status
    from .scan_detectors import small
    total = len(rows)
    tracker = Tracker(fps, None if recheck == 'all' else math.ceil(total * RECHECK_BUDGET),
                      every=recheck == 'all')
    start = first
    if first:
        # Resume inside a run: a short one is redone from its start, a long one continues.
        back = first - 1
        while back >= 0 and rows[back] is not None and status(rows[back]) == 'no_face':
            back -= 1
        if first - back - 1 < tracker.minimum:
            start = back + 1
        else:
            tracker.continue_from(back + 1)
    began = time.perf_counter()
    clock = dict(light=0.0, strong=0.0)
    state = dict(written=start - 1, fed=start - 1)
    batch, thumb = [], None

    def strong(work):
        while work:
            frame, image = work.pop(0)
            base = rows[frame]
            if base[4] == -1:
                work.extend(tracker.strong(0))   # a detector failed here: the frame stays unknown
                continue
            known = base[4] if frame < first else None   # a redone frame keeps its earlier result
            if known is None:
                mark = time.perf_counter()
                try:
                    known = int(verifier(image))
                except Exception:
                    known = -1                   # a failed recheck leaves the frame unknown
                clock['strong'] += time.perf_counter() - mark
            rows[frame] = (base[0], base[1], base[2], base[3], known)
            work.extend(tracker.strong(known))

    def store():
        """Write the frames the tracker can no longer change."""
        edge = min(total - 1, state['fed'] - tracker.minimum)
        done = [(frame, *rows[frame]) for frame in range(state['written'] + 1, edge + 1)
                if rows[frame] is not None]
        if done:
            evidence.add(done)
        state['written'] = max(state['written'], edge)

    def flush():
        if not batch:
            return
        mark = time.perf_counter()
        try:
            found = [(int(light), int(weak)) for light, weak in detector([item[1] for item in batch])]
        except Exception:
            found = None
        clock['light'] += time.perf_counter() - mark
        for n, (index, image, cut) in enumerate(batch):
            if found is None:
                rows[index] = (1, 0, 0, cut, -1)
                strong(tracker.feed(index, True, 0, 0, cut, None))
            else:
                light, weak = found[n]
                # A frame fed again after an interruption keeps the recheck it already had.
                kept = rows[index][4] if index < first and rows[index] is not None else None
                rows[index] = (1, light, weak, cut, kept)
                strong(tracker.feed(index, True, light, weak, cut, small(image)))
        batch.clear()
        store()

    try:
        for index, image in _decoded(cap, total, start):
            if image is None:
                flush()
                rows[index] = (0, 0, 0, 0, None)
                strong(tracker.feed(index, False, 0, 0, False, None))
                state['fed'] = index
                continue
            if len(batch) >= BATCH:
                checkpoint()
                flush()
            current = cv2.resize(image, (32, 32)).astype(np.float32) / 255
            cut = thumb is not None and float(np.mean(np.abs(current - thumb))) > CUT_THRESHOLD
            thumb = current
            batch.append((index, image, cut))
            state['fed'] = index
            if index % 10 == 0:
                progress(index + 1, total)
        flush()
        strong(tracker.flush())
    finally:
        # A cancelled scan keeps what it has; the next one continues from the first gap.
        evidence.add([(frame, *row) for frame, row in enumerate(rows)
                      if row is not None and frame > state['written']])
    elapsed = time.perf_counter() - began
    film = total / fps
    return dict(total=round(elapsed, 3), light=round(clock['light'], 3), strong=round(clock['strong'], 3),
                film=round(film, 3), ratio=round(elapsed / film, 4)), tracker.limited


def _verify_long_candidates(cap, rows, fps, verifier, evidence, checkpoint, progress):
    from .scan_candidates import MIN_ORIGINAL_SECONDS, candidates

    spans = [item for item in candidates(rows, fps)
             if item['kind'] == 'noface' and item['seconds'] >= MIN_ORIGINAL_SECONDS
             and any(rows[frame][4] is None for frame in range(item['start'], item['end'] + 1))]
    total = sum(item['frames'] for item in spans)
    if not total:
        return
    done = 0
    for item in spans:
        checkpoint()
        positioned = cap.set(cv2.CAP_PROP_POS_FRAMES, item['start'])
        updates = []
        for frame in range(item['start'], item['end'] + 1):
            checkpoint()
            ok, image = cap.read() if positioned else (False, None)
            if not ok:
                positioned = False
            base = rows[frame]
            if base[4] is None:
                try:
                    count = int(verifier(image)) if ok else -1
                except Exception:
                    count = -1
                rows[frame] = (*base[:4], count)
                updates.append((frame, *rows[frame]))
            done += 1
            if len(updates) >= 64:
                evidence.add(updates)
                updates.clear()
            if done % 10 == 0 or done == total:
                progress(len(rows) + done, len(rows) + total)
        if updates:
            evidence.add(updates)


def scan_video(video, stop, progress, detector=None, verifier=None, known_faces=None, pause=None,
               gate=None, store=None, recheck='risk', prefer_gpu=True, verify_long=False):
    """See every frame once with the light detector, the risky ones again with the strong one.

    `detector(images)` returns [(accepted faces, weak boxes)] and `verifier(image)` a face
    count; tests pass plain callables. `recheck='all'` shows every light-negative frame to
    the strong detector, the baseline the evaluation compares against. `gate` is polled
    between batches: while it returns True the scan waits for the preview.
    """
    def checkpoint():
        while pause and pause():
            if stop.wait(.25):
                raise ScanCancelled()
        # The preview owns the graphics card: wait for it instead of slowing it down.
        while gate and gate():
            if stop.wait(.02):
                raise ScanCancelled()
        if stop.is_set():
            raise ScanCancelled()

    from .project_document import fingerprint
    from .scan_candidates import candidates, summary
    from .scan_evidence import Evidence
    from .motion_blur import CACHE_KEY, find_ranges
    device = 'injected'
    rig = None
    with Evidence(fingerprint(video), store) as evidence:
        needs_long = verify_long and evidence.note('long_verified') != '1'
        if needs_long:
            evidence.note('long_verified', 'pending')
        cap = cv2.VideoCapture(str(video))
        try:
            fps = cap.get(cv2.CAP_PROP_FPS)
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            if not cap.isOpened() or not math.isfinite(fps) or fps <= 0 or total <= 0:
                raise ValueError('无法读取视频或帧率')
            rows = evidence.frames(total)
            first = next((index for index, row in enumerate(rows) if row is None), None)
            timings, limited = {}, False
            if first is not None:
                if detector is None or verifier is None:
                    from .scan_detectors import build
                    rig = build(prefer_gpu)
                    detector, verifier, device = detector or rig.counts, verifier or rig.count, rig.name
                timings, limited = _sweep(cap, rows, first, fps, stop, progress, checkpoint,
                                          detector, verifier, evidence, recheck)
            if needs_long:
                began = time.perf_counter()

                def verify(image):
                    nonlocal verifier
                    if verifier is None:
                        from .scan_detectors import build
                        verifier = build(prefer_gpu).count
                    return verifier(image)

                _verify_long_candidates(cap, rows, fps, verify, evidence, checkpoint, progress)
                timings['verify_long'] = round(time.perf_counter() - began, 3)
                timings['total'] = round(timings.get('total', 0) + timings['verify_long'], 3)
                evidence.note('long_verified', 1)
            # Reuse the existing detector evidence when upgrading an old scan.
            saved_blur = evidence.note(CACHE_KEY)
            if saved_blur is None or first is not None or needs_long:
                def face_box(image):
                    nonlocal rig
                    if rig is None:
                        from .scan_detectors import build
                        rig = build(prefer_gpu)
                    return rig.single_face_box(image)

                blur_ranges = find_ranges(cap, candidates(rows, fps), fps, checkpoint,
                                          face_box if device != 'injected' or verify_long else None)
                evidence.note(CACHE_KEY, json.dumps(blur_ranges))
            else:
                blur_ranges = json.loads(saved_blur)
        finally:
            cap.release()
        evidence.prune()
    if not any(row[0] for row in rows):
        raise ValueError('这段素材一帧都解不出来，没有得到任何结果')
    result = summary(rows, fps, timings, limited, blur_ranges)
    result.update(cached=first is None, device=device, detector='TinyMog + RetinaFace_500m')
    return result


class NoFaceScanner:
    def __init__(self, scan=None, version=SCAN_VERSION, pause=None, gate=None):
        self.lock = threading.Lock()
        self.job = None
        self.scan = scan
        self.version = version
        self.pause = pause
        self.gate = gate

    def start(self, video, cache_dir):
        identity = video_identity(video)
        with self.lock:
            if self.job and self.job['status'] == 'running':
                if self.job['identity'] == identity and not self.job['stop'].is_set():
                    return self._public(self.job)
                raise ScanBusy('已有无脸扫描正在运行')
            job = {'id': uuid.uuid4().hex, 'video_path': identity[0], 'status': 'running',
                   'done': 0, 'total': 0, 'identity': identity, 'stop': threading.Event(), 'result': None, 'error': ''}
            self.job = job
        threading.Thread(target=self._run, args=(job, identity, Path(cache_dir)), daemon=True).start()
        return self.status(job['id'])

    def _run(self, job, identity, cache):
        try:
            # The editor's scan keeps its own evidence per source. Other scans built on this
            # class (people observations) keep the result cache they always had.
            own = self.scan is None
            key = hashlib.sha256(json.dumps([self.version, identity, []]).encode()).hexdigest()
            saved = cache / (key + '.json')
            result = None
            if not own:
                try:
                    candidate = json.loads(saved.read_text(encoding='utf-8'))
                    if candidate.get('identity') == identity and candidate.get('version') == self.version:
                        result = candidate['result']
                except (OSError, ValueError, KeyError):
                    pass
            cached = result is not None

            def progress(done, total):
                with self.lock:
                    job.update(done=done, total=total)

            if result is None:
                options = {'pause': self.pause} if self.pause else {}
                if self.gate:
                    options['gate'] = self.gate
                if own:
                    options['verify_long'] = True
                result = (self.scan or scan_video)(identity[0], job['stop'], progress, **options)
                cached = bool(result.get('cached'))
            if job['stop'].is_set():
                raise ScanCancelled()
            if video_identity(identity[0]) != identity:
                raise ValueError('扫描期间源视频已改变，结果未应用')
            if own:
                from .sequence_preview import invalidate_scan_results
                invalidate_scan_results()
            if not own and not cached and not result['unknown']:
                cache.mkdir(parents=True, exist_ok=True)
                temporary = saved.with_suffix('.tmp')
                try:
                    temporary.write_text(json.dumps({'version': self.version, 'identity': identity, 'result': result}), encoding='utf-8')
                    temporary.replace(saved)
                    # Keep a bounded set of completed scans.
                    for old in sorted(cache.glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True)[8:]:
                        old.unlink(missing_ok=True)
                except OSError:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        pass
            with self.lock:
                job.update(status='complete', done=result['total'], total=result['total'],
                           result={**result, 'cached': cached})
        except ScanCancelled:
            with self.lock:
                job['status'] = 'cancelled'
        except Exception as error:
            with self.lock:
                job.update(status='error', error=str(error))

    def status(self, job_id):
        with self.lock:
            if not self.job or self.job['id'] != job_id:
                raise KeyError('扫描任务已失效，请重试')
            return self._public(self.job)

    def active_status(self):
        with self.lock:
            if self.job and self.job['status'] == 'running' and not self.job['stop'].is_set():
                return self._public(self.job)
        return None

    def running(self):
        with self.lock:
            return bool(self.job and self.job['status'] == 'running' and not self.job['stop'].is_set())

    @staticmethod
    def _public(job):
        return {k: v for k, v in job.items() if k not in ('stop', 'identity')}

    def cancel(self, job_id):
        with self.lock:
            if not self.job or self.job['id'] != job_id:
                raise KeyError('扫描任务已失效')
            self.job['stop'].set()


def _export_running():
    from MergeStudio.api.routes_export import _job_alive
    return _job_alive()


def _preview_busy():
    from .sequence_preview import preview_busy
    return preview_busy()


scanner = NoFaceScanner(pause=_export_running, gate=_preview_busy)


def wait_for_no_face_scan(stop):
    while scanner.running() and not stop.wait(.25):
        pass
