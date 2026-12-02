"""Frame statuses, online recheck decisions and review candidates of the face coverage scan.

Nothing here touches a file or a detector. Everything works on frame tuples so the rules
can be tested directly. A tuple is (decode, light, weak, cut, strong):

  decode  the frame could be decoded
  light   faces the light detector accepted (score >= FACE_THRESHOLD)
  weak    boxes below that line but above WEAK_THRESHOLD
  cut     the frame is the first of a new shot
  strong  faces the strong detector saw when the frame was rechecked;
          None = not rechecked, -1 = the recheck failed

Every frame ends in exactly one status. "unknown" is never treated as no face.
"""
from collections import deque
import math

FACE_THRESHOLD = .15
WEAK_THRESHOLD = .05
MIN_ORIGINAL_SECONDS = 2.0   # from this length on a run may be suggested as keep-original
EDGE_SECONDS = .3            # both ends of every run are seen by the strong detector
INTERIOR_SECONDS = 1.0       # long runs are spot-checked at this spacing
RECHECK_BUDGET = .10         # share of frames the strong detector may see
RULES_VERSION = 'scan-candidates-1'


def status(frame):
    decode, light, weak, cut, strong = frame
    if not decode:
        return 'unknown'
    if light > 0:
        return 'face'
    if strong is None:
        return 'no_face'
    return 'face' if strong > 0 else 'unknown' if strong < 0 else 'no_face'


def tail_unknown(frames):
    """Trailing frames that could not be decoded at all, as (start, end); None when there are none.

    The end of a file is often shorter than its metadata claims. Those frames cannot be
    swapped, so they become original without asking.
    """
    end = len(frames) - 1
    while end >= 0 and frames[end] is not None and not frames[end][0]:
        end -= 1
    return None if end == len(frames) - 1 else (end + 1, len(frames) - 1)


def coverage(frames, limited=False):
    tail = tail_unknown(frames)
    decoded = sum(1 for frame in frames if frame is not None and frame[0])
    checked = [frame for frame in frames if frame is not None and frame[4] is not None]
    return dict(decoded=decoded, light_checked=decoded, rechecked=len(checked),
                strong_failed=sum(1 for frame in checked if frame[4] < 0),
                decode_failed=len(frames) - decoded,
                unknown=sum(1 for index, frame in enumerate(frames)
                            if status(frame) == 'unknown' and not (tail and tail[0] <= index <= tail[1])),
                tail_unknown=tail, recheck_limited=bool(limited))


def runs(frames):
    """Maximal stretches of consecutive frames with the same non-face status."""
    out = []
    for index, frame in enumerate(frames):
        state = status(frame)
        if state == 'face':
            continue
        if out and out[-1]['status'] == state and out[-1]['end'] == index - 1:
            out[-1]['end'] = index
        else:
            out.append(dict(status=state, start=index, end=index))
    return out


def candidates(frames, fps, blur_ranges=()):
    """Every no-face or unknown stretch with a suggestion. The undecodable tail is left out.

    Suggestions advise unless a separate motion blur pass supplied evidence:
      original  long enough to keep the original picture
      complete  a short dropout between faces inside one shot, likely a missed face
      confirm   no basis for a suggestion (next to a cut, an unknown frame or the file end)
    """
    blurred = {frame for start, end in blur_ranges for frame in range(start, end + 1)}
    tail = tail_unknown(frames)
    states = [status(frame) for frame in frames]
    total = len(frames)
    out = []
    for run in runs(frames):
        start, end = run['start'], run['end']
        if run['status'] == 'unknown' and tail and start >= tail[0]:
            continue
        length = end - start + 1
        checked = [frames[index][4] for index in range(start, end + 1)]
        same_shot = not any(frames[index][3] for index in range(start, min(total, end + 2)))
        item = dict(kind='noface' if run['status'] == 'no_face' else 'unknown',
                    start=start, end=end, frames=length, seconds=round(length / fps, 3),
                    before=states[start - 1] if start else 'start',
                    after=states[end + 1] if end + 1 < total else 'end',
                    same_shot=same_shot, rechecked=sum(1 for value in checked if value is not None))
        if run['status'] == 'unknown':
            failed = any(not frames[index][0] for index in range(start, end + 1))
            item.update(suggestion='original', reason='decode_failed' if failed else 'inference_failed')
        elif item['seconds'] >= MIN_ORIGINAL_SECONDS:
            item.update(suggestion='original', reason='long')
        elif item['before'] == 'face' and item['after'] == 'face' and same_shot:
            item.update(suggestion='complete', reason='dropout')
            if blurred:
                out.extend(split_dropout(item, blurred, frames, fps))
                continue
        else:
            edges = (item['before'], item['after'])
            edge = ('cut_edge' if not same_shot else 'beside_unknown' if 'unknown' in edges
                    else 'clip_edge' if 'start' in edges or 'end' in edges else 'ambiguous')
            item.update(suggestion='confirm', reason=edge)
        out.append(item)
    return out


def split_dropout(item, blurred, frames, fps):
    """Keep the unclassified remainder of a dropout available for review."""
    start, end = item['start'], item['end']
    first = start
    while first <= end:
        motion = first in blurred
        last = first
        while last < end and ((last + 1 in blurred) == motion):
            last += 1
        length = last - first + 1
        part = dict(item, start=first, end=last, frames=length, seconds=round(length / fps, 3),
                    rechecked=sum(frames[index][4] is not None for index in range(first, last + 1)))
        if motion:
            part.update(suggestion='original', reason='motion_blur')
        yield part
        first = last + 1


def summary(frames, fps, timings=None, limited=False, blur_ranges=()):
    """The public result of one completed scan."""
    return dict(scan_version=5, rules_version=RULES_VERSION, total=len(frames), fps=fps,
                coverage=coverage(frames, limited), candidates=candidates(frames, fps, blur_ranges),
                timings=timings or {}, min_frames=math.ceil(fps * MIN_ORIGINAL_SECONDS), origin='auto_scan')


class Tracker:
    """Decides while scanning which light-negative frames the strong detector must see.

    Everything is settled from the frames seen so far or from a bounded buffer of small
    copies: a run shorter than `minimum` is checked in full once it ends, a longer one at
    both ends and at a spot every `step` frames, and weak or cut-adjacent frames at once.
    The caller reports each result through strong(); a found face ends the run there.
    """

    def __init__(self, fps, budget=None, every=False):
        self.minimum = max(3, math.ceil(fps * MIN_ORIGINAL_SECONDS))
        self.guard = max(2, math.ceil(fps * EDGE_SECONDS))
        self.step = max(1, round(fps * INTERIOR_SECONDS))
        self.budget = budget
        self.every = every
        self.used = 0
        self.limited = False
        self._start = None
        self._pending = []      # [index, image, checked] of a run still shorter than minimum
        self._tail = deque()    # the last `guard` negatives of any run

    def _allow(self, essential):
        if self.budget is None or self.used < self.budget:
            return True
        if not essential:
            self.limited = True
        return essential

    def _check(self, entry, due, essential):
        if not entry[2] and self._allow(essential):
            entry[2] = True
            self.used += 1
            due.append((entry[0], entry[1]))

    def _finish(self, due):
        if self._start is not None:
            # The end of a long run is a boundary and always checked; the rest of a short
            # run is what the budget gives up first.
            for entry in self._tail:
                self._check(entry, due, True)
            for entry in self._pending:
                self._check(entry, due, False)
        self._start, self._pending, self._tail = None, [], deque()

    def continue_from(self, start):
        """Resume inside a run that began earlier; its frames cannot be buffered again."""
        self._start = start

    def feed(self, index, decode, light, weak, cut, image):
        """Register one frame; return [(frame, image)] that need a strong result now."""
        due = []
        if not decode or light:
            self._finish(due)
            return due
        if self._start is None:
            self._start, self._pending, self._tail = index, [], deque()
        length = index - self._start + 1
        entry = [index, image, False]
        if length <= self.minimum:
            self._pending.append(entry)
        elif self._pending:
            self._pending = []
        self._tail.append(entry)
        while len(self._tail) > self.guard:
            self._tail.popleft()
        if self.every or weak or cut or length <= self.guard:
            self._check(entry, due, True)
        elif length > self.minimum and (length - self.minimum) % self.step == 0:
            self._check(entry, due, False)
        return due

    def strong(self, count):
        """Report a strong result; a found face ends the run before that frame."""
        due = []
        if count > 0:
            self._finish(due)
        return due

    def flush(self):
        due = []
        self._finish(due)
        return due
