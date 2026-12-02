"""Review the decisions consumed by export, without running detection or inference."""
import copy
import json
import math
import sqlite3
from bisect import bisect_left, bisect_right
from contextlib import closing
from fractions import Fraction

from . import identity_plan as plans, merge_diagnostics as diag


def _candidate(face, frame, usable=True, include_embedding=False):
    identity = face.get('identity', face)
    out = dict(frame=frame, rect=list(face.get('face_rect') or []),
               faceIdx=face.get('face_idx', 0), status=identity.get('status', ''),
               personId=identity.get('person_id', ''),
               trackId=identity.get('track_id'),
               source=identity.get('assignment_source', ''),
               canConfirm=usable and face.get('alignment_quality', {}).get('ok', True))
    if include_embedding and face.get('embedding'):
        out['embedding'] = face['embedding']
    return out


def _flash_person(values, before, after, swap_people):
    """Find one swap target whose motion track crosses every pending frame."""
    def anchors(value):
        return {(face['trackId'], face['personId']) for face in value['faces']
                if face['trackId'] and face['personId'] in swap_people and face['canConfirm']
                and face['status'] == 'matched'}

    possible = anchors(before) & anchors(after)
    for value in values:
        if value['pending']:
            tracks = {face['trackId'] for face in value['faces'] if face['canConfirm']
                      and face['status'] in ('identity_unmatched', 'identity_ambiguous')}
            possible = {(track, person) for track, person in possible if track in tracks}
    return next(iter(possible))[1] if len(possible) == 1 else None


def _group(intervals, shots, fps, total, max_gap=2, span_seconds=1.):
    """Group neighbouring anomalies of one shot into a single review item.

    Same reason, at most `max_gap` normal frames between the stretches, no shot
    boundary inside the gap and the whole group within one second — anything
    else stays its own item. Members carry the actual abnormal stretches, so a
    decision on the group never touches the normal frames in between.
    """
    max_span = max(1, round(fps * span_seconds))
    cuts = set(shots)
    out = []
    for event in sorted(intervals, key=lambda row: row['start']):
        prev = out[-1] if out else None
        gap = event['start'] - prev['end'] - 1 if prev else None
        if (prev and prev['reason'] == event['reason'] and 0 <= gap <= max_gap
                and event['end'] - prev['start'] + 1 <= max_span
                and not any(prev['end'] < cut <= event['start'] for cut in cuts)):
            members = prev.setdefault('members', [[prev['start'], prev['end']]])
            prev['end'] = event['end']
            members.append([event['start'], event['end']])
            prev['id'] = plans.digest({'start': prev['start'], 'end': prev['end'],
                                       'reason': prev['reason']})[:20]
            prev['previewFrames'] = [max(0, prev['start'] - 1), (prev['start'] + prev['end']) // 2,
                                     min(total, prev['end'] + 1)]
        else:
            out.append(dict(event))
    return out


def review(document, asset_id, frame=None, include_events=True, include_completed=False):
    """Return complete event state, and all faces of an optional selected source frame.

    Events are occurrences (clip + source event), so local targets, mixed rates and
    repeated media use the same policy and sampled frames as the compiled export.
    Candidate samples are never used to decide whether an event is resolved.
    """
    from .project_document import compile_plan, validate
    from .sequence_identity import excluded
    doc = validate(document)
    asset = next((a for a in doc['assets'] if a['id'] == asset_id), None)
    if asset is None:
        raise ValueError('素材不属于当前项目')
    if frame is not None and not 0 <= frame < asset['totalFrames']:
        raise ValueError('检查帧超出素材范围')
    token = plans.validate(doc, asset)
    # Other assets may still be awaiting analysis. Do not validate their tokens
    # just to inspect this one; retain their durations and therefore time offsets.
    compiled_doc = copy.deepcopy(doc)
    for other in compiled_doc['assets']:
        if other['id'] != asset_id:
            other.pop('identityPlan', None)
    compiled = compile_plan(compiled_doc)
    rows = [r for r in compiled['rows'] if r['assetId'] == asset_id]
    records = (list(diag.iter_records(token['jobId'])) if include_events else
               diag.records(token['jobId'], frame, frame) if frame is not None else [])
    by_frame = {r['frame_idx']: r for r in records}
    shots = diag.read_job(token['jobId']).get('shots', [])
    originals = plans.events(records, asset['totalFrames'] - 1, shots)
    output, frame_faces, frame_warnings, sampled = [], {}, {}, {}
    settings = plans._job_meta(token['jobId'])['settings']
    max_flash_frames = max(1, int(Fraction(asset['fps']) * Fraction(4, 5)))
    from . import alignment_corrections, repair_store
    from .identity_signatures import reference_policy_from_settings
    basis = settings.get('reference_signature') or reference_policy_from_settings(settings)
    try:
        repair_state = repair_store.read(asset['path'])
    except OSError:
        repair_state = {'revision': 0, 'frames': {}}
    try:
        corrections = alignment_corrections.read(asset['path'])
    except OSError:
        corrections = {}
    repaired_keys = set(repair_state['frames']) | set(corrections)
    with closing(sqlite3.connect(diag.job_path(token['jobId']) / 'analysis.sqlite')) as conn:
        for row in rows:
            clip = row['clipId']
            step = Fraction(row['sourceFps']) / Fraction(compiled['settings']['fps'])
            phase = Fraction(row.get('sourcePhase', '0'))
            offsets = range(row['durationFrames'])
            if not include_events:
                offset = math.ceil((frame - row['sourceIn'] - phase) / step)
                offsets = [offset] if 0 <= offset < row['durationFrames'] else []
            for offset in offsets:
                source = min(row['sourceOut'] - 1, row['sourceIn'] + int(
                    Fraction(row.get('sourcePhase', '0')) + offset *
                    Fraction(row['sourceFps']) / Fraction(compiled['settings']['fps'])))
                if include_events or source == frame:
                    sampled.setdefault(clip, {})[source] = row
        for clip, frames in sampled.items():
            cache = {}
            clip_row = next(iter(frames.values()))
            swap_people = {ref['person_id'] for key, ref in clip_row['face_db'].items()
                           if clip_row['face_model_map'].get(key)}

            def effective(source):
                if source in cache:
                    return cache[source]
                row = frames[source]
                raw = by_frame.get(source)
                if raw is None:
                    raise ValueError('此源帧缺少分析证据，请重新分析')
                if row['mode'] == 'original':
                    result = dict(faces=[], pending=0, resolved=1, reason='', original=True, warnings=[])
                elif source != frame and str(source) not in repaired_keys and raw['status'] in plans.NORMAL and not row.get('identity_decisions', {}).get(str(source)) and not row.get('identity_exclusions', {}).get(str(source)) and row.get('identity_policy', {}).get('reference_signature') == basis:
                    # A normal, untouched observation under the same reference
                    # policy cannot become a problem. Avoid rebuilding landmarks
                    # and ArcFace profiles for every normal frame on each edit.
                    result = dict(faces=[_candidate(f, source) for f in raw.get('faces', [])],
                                  pending=0, resolved=0, reason='', original=False, warnings=[])
                else:
                    faces = plans.faces_at(token, source, row['face_model_map'],
                                           row.get('identity_decisions'), row.get('identity_policy'),
                                           record=raw, conn=conn,
                                           repair_state=repair_state, corrections=corrections)
                    from .identity_decisions import apply as check_decisions
                    _, report = check_decisions(faces, row.get('identity_decisions'), source)
                    tracks = {f['face_idx']: f.get('track_id') for f in raw.get('faces', [])}
                    candidates = [dict(_candidate(f, source, include_embedding=(source == frame)),
                                       trackId=tracks.get(f['face_idx'])) for f in faces]
                    present = {f['face_idx'] for f in faces}
                    # Alignment failures are evidence too, but a person label
                    # cannot repair their geometry. Never offer confirm for them.
                    candidates.extend(_candidate(f, source, False) for f in raw.get('faces', [])
                                      if f.get('face_idx') not in present)
                    for candidate in candidates:
                        if excluded(source, candidate['rect'], row.get('identity_exclusions', {})):
                            candidate['status'] = 'manual_ignored'
                    pending = [f for f in candidates if f['status'] not in plans.NORMAL]
                    reason = pending[0]['status'] if pending else ''
                    # A detection/processing failure without a usable face must
                    # not disappear merely because the candidate list is empty.
                    if not candidates and raw['status'] not in plans.NORMAL:
                        reason = raw['status']
                    if report['unresolved'] and not reason:
                        reason = 'manual_unresolved'
                    previous = {f.get('face_idx'): f.get('status') for f in raw.get('faces', [])}
                    result = dict(faces=candidates, pending=max(len(pending) or int(bool(reason)), len(report['unresolved'])),
                                  resolved=sum(f['status'] in plans.NORMAL and
                                               previous.get(f['faceIdx']) not in plans.NORMAL
                                               for f in candidates),
                                  reason=reason, original=False, warnings=report['unresolved'])
                cache[source] = result
                return result

            # Keep the original event identity stable while its effective state
            # changes. A reference-policy change may introduce new problems too.
            if not include_events:
                if frame in frames:
                    value = effective(frame)
                    frame_faces[clip] = value['faces']
                    frame_warnings[clip] = value['warnings']
                continue
            intervals = list(originals)
            covered = {f for e in originals for f in range(e['start'], e['end'] + 1)}
            changed, recovered, unresolved_tracks = [], [], {}
            ordered_sources = sorted(frames)
            for source in ordered_sources:
                value = effective(source)
                if frame == source:
                    frame_faces[clip] = value['faces']
                    frame_warnings[clip] = value['warnings']
                if source not in covered and value['pending']:
                    changed.append(dict(frame_idx=source, status=value['reason'], faces=[]))
                for face in value['faces']:
                    if face.get('trackId') and face['canConfirm'] and face['status'] not in plans.NORMAL:
                        unresolved_tracks.setdefault(face['trackId'], []).append(face)
                if include_completed and not value['pending'] and any(
                        face['source'] in ('track', 'geometry_recovery', 'continuity')
                        for face in value['faces']):
                    recovered.append(dict(frame_idx=source, status='auto_completed', faces=[]))
            intervals.extend(plans.events(changed, asset['totalFrames'] - 1))
            intervals.extend(plans.events(recovered, asset['totalFrames'] - 1))
            intervals = _group(intervals, shots, float(asset['fps']), asset['totalFrames'] - 1)
            for event in intervals:
                first = bisect_left(ordered_sources, event['start'])
                stop = bisect_right(ordered_sources, event['end'])
                sources = ordered_sources[first:stop]
                if not sources:
                    continue
                values = [effective(f) for f in sources]
                pending = sum(v['pending'] for v in values)
                resolved = sum(v['resolved'] for v in values)
                state = 'partial' if pending and resolved else 'pending' if pending else 'resolved'
                people = sorted({f['personId'] for v in values for f in v['faces']
                                 if f['personId'] and (not pending or f['status'] not in plans.NORMAL)})
                flash_person = None
                if (pending and swap_people and first > 0 and stop < len(ordered_sources)
                        and sources[-1] - sources[0] + 1 <= max_flash_frames):
                    flash_person = _flash_person(values, effective(ordered_sources[first - 1]),
                                                 effective(ordered_sources[stop]), swap_people)
                if flash_person and flash_person not in people:
                    people = sorted([*people, flash_person])
                track_boxes = {}
                for value in values:
                    for face in value['faces']:
                        if face.get('trackId') and face['canConfirm'] and face['status'] not in plans.NORMAL:
                            track_boxes[face['trackId']] = unresolved_tracks[face['trackId']]
                output.append(dict(event, id=event['id'] + ':' + clip,
                                   sourceEventId=event['id'], assetId=asset_id, clipId=clip,
                                   start=sources[0], end=sources[-1], state=state,
                                   pendingCount=pending, resolvedCount=resolved, personIds=people,
                                   flashPersonId=flash_person,
                                   # All candidates are available per frame, not a
                                   # truncated list of the first twelve boxes.
                                   candidates=[], trackBoxes=track_boxes,
                                   previewFrames=sorted({sources[0], sources[len(sources)//2], sources[-1]})))
    stale = asset.get('identityDecisionsStale') and any(
        r.get('fingerprint') != asset['fingerprint']
        for r in asset.get('identityIgnored', []) + asset.get('identityConfirms', []))
    return dict(assetId=asset_id, events=output, frame=frame, facesByClip=frame_faces,
                warningsByClip=frame_warnings,
                notices=['素材已重新链接，旧素材的人工决定未应用，请按当前画面重新确认。'] if stale else [])
