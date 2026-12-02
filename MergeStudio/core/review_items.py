"""Everything a person still has to decide before export, from one place.

Two sources, both read-only here:
  - no-face candidates, from the scan evidence kept per source (scan_candidates);
  - identity events, from the review of the identity plan (identity_review).

They are the same footage seen by two passes. Where the identity analysis saw a face the
scan did not, the face wins and the no-face candidate is split around it; where both found
nothing, one item stands for both. Only decisions live in the project document
(`asset.reviewDecisions`), so they undo with everything else and survive a reload.

Reading never fails because something is unfinished: an asset without a scan or without an
identity result simply reports that state, so the review page can always be opened.
"""
import hashlib
import json
import math
import sqlite3
from fractions import Fraction

from . import scan_candidates
from .motion_blur import CACHE_KEY as MOTION_BLUR_CACHE
from .project_document import rate
from .scan_evidence import Evidence, path_for

FACE_REASONS = {'identity_unmatched', 'identity_ambiguous', 'alignment_failed', 'manual_unresolved'}
DECISIONS = ('original', 'complete', 'deferred')
STATES = ('pending', 'deferred', 'queued', 'applied', 'failed', 'stale')
BLOCKING = dict(undecided=('pending', 'stale', 'deferred'), queued=('queued',), failed=('failed',))


def occurrences(document, asset_id, start, end):
    """Timeline positions of a source range, one per clip that uses it.

    The same arithmetic as CutSequence.Model.projectRanges in the editor, so the page and
    the gate count the same places when footage is used more than once.
    """
    out = []
    fps = rate(document['settings']['fps'])
    assets = {asset['id']: asset for asset in document['assets']}
    cursor = 0
    for clip in document['clips']:
        sequence_in, duration = cursor, clip['durationFrames']
        cursor += duration
        if clip['assetId'] != asset_id:
            continue
        step = fps / rate(assets[asset_id]['fps'])
        phase = Fraction(clip.get('sourcePhase', '0'))
        lo, hi = max(clip['sourceIn'], start), min(clip['sourceOut'], end + 1)
        if lo >= hi:
            continue
        first = sequence_in + max(0, math.ceil((lo - clip['sourceIn'] - phase) * step))
        last = min(sequence_in + duration - 1, sequence_in + math.ceil((hi - clip['sourceIn'] - phase) * step) - 1)
        if first <= last:
            out.append(dict(clipId=clip['id'], start=first, end=last, mode=clip['mode']))
    return out


def item_id(asset, kind, start, end):
    key = [asset.get('fingerprint') or asset['id'], kind, start, end]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:20]


def _assets(document, asset_id):
    used = {clip['assetId'] for clip in document['clips']}
    if asset_id is not None:
        used &= {asset_id}
    return [asset for asset in document['assets'] if asset['id'] in used]


def _scan(asset):
    """Return scan state, frame evidence and confirmed blur spans."""
    if not asset.get('fingerprint'):
        return 'absent', None, ()
    path = path_for(asset['fingerprint'])
    if not path.exists():
        return 'absent', None, ()
    with Evidence(asset['fingerprint'], path.parent) as evidence:
        verification_pending = evidence.note('long_verified') == 'pending'
        rows = evidence.frames(asset['totalFrames'])
        saved_blur = evidence.note(MOTION_BLUR_CACHE)
        blur_ranges = json.loads(saved_blur) if saved_blur is not None else None
    done = sum(1 for row in rows if row is not None)
    if not done:
        return 'absent', None, ()
    complete = done == asset['totalFrames'] and not verification_pending
    return ('complete' if complete else 'partial'), rows, blur_ranges


def _identity_events(document, asset):
    from . import identity_review
    try:
        return identity_review.review(document, asset['id'])['events'], None
    except (ValueError, KeyError, OSError, RuntimeError, sqlite3.Error) as error:
        # No usable identity result yet. That is a state to show, not a reason to fail.
        return [], '身份匹配还没有结果（%s）' % error


def _with_identity_faces(rows, events):
    """Frames where the identity analysis saw a face count as faces for the scan too."""
    faced = {frame for event in events if event['reason'] in FACE_REASONS
             for frame in range(event['start'], event['end'] + 1)}
    if not faced:
        return rows
    return [((row[0], row[1], row[2], row[3], 1) if index in faced and scan_candidates.status(row) == 'no_face' else row)
            for index, row in enumerate(rows)]


def _protected(asset, item):
    """Already kept as original by a protection range, so there is nothing left to decide."""
    ranges = (asset.get('originalRanges') or []) + (asset.get('identityOriginalRanges') or [])
    return any(ranges) and all(any(r['start'] <= frame <= r['end'] for r in ranges)
                               for frame in range(item['start'], item['end'] + 1))


def _decision(asset, item):
    """The stored decision for an item: the same one, or an overlapping one that is now stale."""
    rows = asset.get('reviewDecisions') or []
    for row in rows:
        if row['id'] == item['id']:
            stale = bool(row.get('fingerprint')) and bool(asset.get('fingerprint')) and row['fingerprint'] != asset.get('fingerprint')
            return dict(row, stale=stale)
    size = item['end'] - item['start'] + 1
    for row in rows:
        shared = min(row['end'], item['end']) - max(row['start'], item['start']) + 1
        if row['kind'] == item['kind'] and shared >= .5 * min(size, row['end'] - row['start'] + 1):
            return dict(row, stale=True)      # the stretch moved since it was decided
    return None


def _state(item, decision, asset):
    if decision:
        return 'stale' if decision.get('stale') else decision['state']
    return 'applied' if _protected(asset, item) else 'pending'


def _finish(document, asset, item, decision):
    item.update(assetId=asset['id'], assetName=asset['name'],
                occurrences=occurrences(document, asset['id'], item['start'], item['end']))
    item['places'] = sum(1 for place in item['occurrences'] if place['mode'] != 'original')
    item.update(decision=decision, state=_state(item, decision, asset))
    for key in ('before', 'after', 'same_shot'):
        item.pop(key, None)
    return item


def _gate(scans, items):
    blockers = []
    absent = [scan['name'] for scan in scans.values() if scan['needed'] and scan['state'] == 'absent']
    running = [scan['name'] for scan in scans.values() if scan['needed'] and scan['state'] == 'partial']
    if absent:
        blockers.append(dict(code='scan_absent', message='还没有做无脸扫描', assets=absent))
    if running:
        blockers.append(dict(code='scan_running', message='无脸扫描还没有完成', assets=running))
    for code, states in BLOCKING.items():
        stuck = [item for item in items if item['places'] and item['state'] in states]
        if stuck:
            blockers.append(dict(code=code, count=len(stuck), items=[item['id'] for item in stuck],
                                 message={'undecided': '还有 %d 处没有确认' % len(stuck),
                                          'queued': '%d 处等着自动补全' % len(stuck),
                                          'failed': '%d 处补全没有成功' % len(stuck)}[code]))
    return dict(ok=not blockers, blockers=blockers)


def _applied_repair_frames(asset):
    from . import alignment_corrections, repair_store
    try:
        frames = set(repair_store.read(asset['path'])['frames'])
        frames.update(alignment_corrections.read(asset['path']))
    except OSError:
        return set()
    return {int(frame) for frame in frames}


def _confirmed_repair(item, decision, repaired, events):
    if not decision or decision.get('stale') or decision['state'] not in ('queued', 'failed'):
        return decision
    start, end = item['start'], item['end']
    if (all(frame in repaired for frame in range(start, end + 1))
            and not any(event['state'] != 'resolved' and event['start'] <= end and start <= event['end']
                        for event in events)):
        return dict(decision, state='applied')
    return decision


def items(document, asset_id=None, identity=None):
    """Review items of the project (or of one asset), each with its state; plus what blocks export."""
    custom_identity = identity is not None
    identity = identity or _identity_events
    out, scans, notices = [], {}, []
    for asset in _assets(document, asset_id):
        state, rows, blur_ranges = _scan(asset)
        swaps = [clip for clip in document['clips'] if clip['assetId'] == asset['id'] and clip['mode'] != 'original']
        scans[asset['id']] = dict(name=asset['name'], state=state, needed=bool(swaps),
                                  motionBlurChecked=state == 'complete' and blur_ranges is not None,
                                  done=0 if rows is None else sum(1 for row in rows if row is not None),
                                  total=asset['totalFrames'])
        events, notice = identity(document, asset) if custom_identity or asset.get('identityPlan') else ([], None)
        if notice:
            notices.append('%s：%s' % (asset['name'], notice))
        fps = float(rate(asset['fps']))
        found = []
        scan_items = []
        decisions = asset.get('reviewDecisions') or []
        decided_ids = {decision['id'] for decision in decisions}
        if state == 'complete':      # a half-finished scan says nothing yet
            effective_rows = _with_identity_faces(rows, events)
            blurred = {frame for start, end in blur_ranges or () for frame in range(start, end + 1)}
            scan_items = scan_candidates.candidates(effective_rows, fps)
            for candidate in scan_items:
                candidate['id'] = item_id(asset, candidate['kind'], candidate['start'], candidate['end'])
                # An existing decision for the whole dropout takes precedence over a new split.
                if candidate['reason'] == 'dropout' and blurred:
                    parts = list(scan_candidates.split_dropout(candidate, blurred, effective_rows, fps))
                    if len(parts) == 1 or candidate['id'] not in decided_ids:
                        found.extend(parts)
                        continue
                found.append(candidate)
        repaired = (_applied_repair_frames(asset)
                    if not notice and any(row['state'] in ('queued', 'failed') for row in decisions)
                    else set())
        for candidate in found:
            candidate['id'] = item_id(asset, candidate['kind'], candidate['start'], candidate['end'])
            decision = _confirmed_repair(candidate, _decision(asset, candidate), repaired, events)
            if decision is None and candidate['reason'] == 'motion_blur':
                decision = dict(state='applied', source='motion_blur')
            if candidate['reason'] == 'dropout' and not (
                    decision and decision.get('decision') == 'complete' and not decision.get('stale')):
                candidate['suggestion'] = 'confirm'
            out.append(_finish(document, asset, candidate, decision))
        for row in decisions:
            if row['kind'] == 'manual':
                decision = _confirmed_repair(row, _decision(asset, row), repaired, events)
                length = row['end'] - row['start'] + 1
                out.append(_finish(document, asset, dict(id=row['id'], kind='manual', reason='marked', label=row.get('label', ''),
                                                         start=row['start'], end=row['end'], frames=length,
                                                         seconds=round(length / fps, 3), suggestion=None), decision))
        inside = [candidate for candidate in scan_items if candidate['kind'] == 'noface']
        for event in events:
            if event['state'] == 'resolved':
                continue
            if event['reason'] == 'not_detected' and any(c['start'] <= event['start'] and c['end'] >= event['end'] for c in inside):
                continue      # the same stretch, already one no-face item
            length = event['end'] - event['start'] + 1
            out.append(_finish(document, asset, dict(id=event['id'], kind='identity', reason=event['reason'],
                                                     start=event['start'], end=event['end'], frames=length,
                                                     seconds=round(length / fps, 3),
                                                     suggestion='complete' if event.get('flashPersonId') else None,
                                                     actions=event.get('actions'),
                                                     personIds=event.get('personIds'),
                                                     members=event.get('members')), None))
            out[-1]['partial'] = event['state'] == 'partial'
        if state != 'complete':
            # Ranges the old sampling scan applied on its own wait for a person now.
            for suggestion in asset.get('reviewSuggestions') or []:
                length = suggestion['end'] - suggestion['start'] + 1
                legacy = dict(id=item_id(asset, 'legacy', suggestion['start'], suggestion['end']), kind='noface',
                              reason='legacy', start=suggestion['start'], end=suggestion['end'], frames=length,
                              seconds=round(length / fps, 3), suggestion='original', source='legacy_scan', rechecked=0)
                out.append(_finish(document, asset, legacy, _decision(asset, legacy)))
    out.sort(key=lambda item: (item['occurrences'][0]['start'] if item['occurrences'] else math.inf,
                               item['assetId'], item['start']))
    count = dict.fromkeys(STATES, 0)
    for item in out:
        if item['places']:
            count[item['state']] += 1
    count['total'] = sum(count.values())
    return dict(items=out, summary=count, scans=scans, gate=_gate(scans, out), notices=notices)
