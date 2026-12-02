"""Measure the face coverage scan against human labels and against two reference scans.

    python MergeStudio/tools/review_eval.py scan   <video> [--modes risk,baseline,legacy]
    python MergeStudio/tools/review_eval.py labels <log.json> --out labels.json
    python MergeStudio/tools/review_eval.py report <log.json> [--labels labels.json]

`scan` runs each mode over the whole clip with a throw-away evidence store, so the timing
is real, and writes one log. `labels` writes the candidates as a template to fill in:

    {"labels": [{"start": 120, "end": 145, "label": "noface"}, {"start": 900, "end": 904, "label": "flash"}]}

Frame numbers are source frames, ends included. A label that is not in the log (a flash
nobody found) is added by hand to the same file. `report` prints the acceptance numbers;
each is counted on source frames:

  suggestion accuracy  of the candidates with a suggestion that you labelled, the share
                       where the suggestion pointed the same way as your label
  missed flashes       "flash" labels no candidate covers
  missed no-face       "noface" labels no candidate covers
  wrong direction      suggestions of "original" on a flash, and of "complete" on real no-face
  boundary error       frames between a candidate's ends and its label's ends
  time                 wall time of each mode, and its share of the clip's length
"""
import argparse
import json
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

COVERS = .5              # a candidate stands for a label when it covers this share of it
SAME = {('original', 'noface'), ('complete', 'flash')}
CODE = {'face': 'F', 'no_face': 'N', 'unknown': 'U'}
BUDGET = {'cuda': .35, 'cpu': .75}


def overlap(a, b):
    return max(0, min(a['end'], b['end']) - max(a['start'], b['start']) + 1)


def encode(statuses):
    """Run-length pairs [code, count], small enough to keep in the log."""
    out = []
    for status in statuses:
        code = CODE[status]
        if out and out[-1][0] == code:
            out[-1][1] += 1
        else:
            out.append([code, 1])
    return out


def decode(pairs):
    return [code for code, count in pairs for _ in range(count)]


def measure(run, labels):
    """The acceptance numbers of one scan against the labels."""
    items = [item for item in run['candidates'] if item['kind'] == 'noface']
    rows = []
    for item in items:
        best, shared = None, 0
        for label in labels:
            common = overlap(item, label)
            if common > shared and common >= COVERS * item['frames']:
                best, shared = label, common
        rows.append(dict(start=item['start'], end=item['end'], frames=item['frames'],
                         suggestion=item['suggestion'], label=best['label'] if best else None, marked=best))
    judged = [row for row in rows if row['label'] and row['suggestion'] in ('original', 'complete')]
    right = [row for row in judged if (row['suggestion'], row['label']) in SAME]
    ends = []
    for row in rows:
        if row['marked']:
            ends += [abs(row['start'] - row['marked']['start']), abs(row['end'] - row['marked']['end'])]

    def missed(kind):
        return [dict(start=label['start'], end=label['end']) for label in labels if label['label'] == kind
                and not any(overlap(item, label) >= COVERS * (label['end'] - label['start'] + 1) for item in items)]

    wrong = dict(original_on_flash=[[row['start'], row['end']] for row in judged
                                    if row['suggestion'] == 'original' and row['label'] == 'flash'],
                 complete_on_noface=[[row['start'], row['end']] for row in judged
                                     if row['suggestion'] == 'complete' and row['label'] == 'noface'])
    timing = run.get('timings') or {}
    return dict(candidates=len(items),
                suggested=sum(1 for row in rows if row['suggestion'] in ('original', 'complete')),
                unlabelled=sum(1 for row in rows if row['suggestion'] in ('original', 'complete') and not row['label']),
                suggestion_accuracy=None if not judged else round(len(right) / len(judged), 4),
                missed_flashes=missed('flash'), missed_noface=missed('noface'),
                wrong_direction=wrong,
                boundary=None if not ends else dict(median=statistics.median(ends), max=max(ends)),
                time=dict(total=timing.get('total'), ratio=timing.get('ratio'),
                          device=run.get('device'), budget=BUDGET.get(run.get('device')),
                          within_budget=None if not timing.get('ratio') or run.get('device') not in BUDGET
                          else timing['ratio'] <= BUDGET[run['device']]))


def disagree(run, other):
    """Frames where two modes of the same clip do not agree on the status."""
    return [index for index, (a, b) in enumerate(zip(decode(run['statuses']), decode(other['statuses']))) if a != b]


def boundary_against(run, reference):
    """Frames between the risk scan's candidate ends and the nearest baseline candidate."""
    base = [item for item in reference['candidates'] if item['kind'] == 'noface']
    ends = []
    for item in run['candidates']:
        if item['kind'] != 'noface':
            continue
        near = max(base, key=lambda other: overlap(item, other), default=None)
        if near is not None and overlap(item, near):
            ends += [abs(item['start'] - near['start']), abs(item['end'] - near['end'])]
    return None if not ends else dict(median=statistics.median(ends), max=max(ends))


def scan(video, modes, device):
    from MergeStudio.core import no_face_scan as scan_module
    from MergeStudio.core import no_face_scan_legacy as legacy
    from MergeStudio.core.project_document import fingerprint
    from MergeStudio.core.scan_candidates import status
    from MergeStudio.core.scan_evidence import Evidence
    import cv2
    log = dict(video=str(video), fingerprint=fingerprint(video), generated=time.strftime('%Y-%m-%d %H:%M:%S'), runs={})
    cap = cv2.VideoCapture(str(video))
    log['fps'] = cap.get(cv2.CAP_PROP_FPS)
    log['total_frames'] = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    log['film_seconds'] = round(log['total_frames'] / log['fps'], 3) if log['fps'] else None
    for mode in [name.strip() for name in modes.split(',') if name.strip()]:
        print('scanning', mode, '...', flush=True)
        began = time.perf_counter()
        if mode == 'legacy':
            result = legacy.scan_video(video, threading.Event(), lambda *_: None)
            run = dict(mode=mode, ranges=result['ranges'], unknown=result['unknown'], device='cpu',
                       timings=dict(total=round(time.perf_counter() - began, 3),
                                    ratio=round((time.perf_counter() - began) / log['film_seconds'], 4)))
        elif mode in ('risk', 'baseline'):
            with tempfile.TemporaryDirectory() as store:
                result = scan_module.scan_video(video, threading.Event(), lambda *_: None, store=store,
                                                recheck=mode, prefer_gpu=device != 'cpu')
                with Evidence(log['fingerprint'], store) as evidence:
                    rows = evidence.frames(log['total_frames'])
            run = dict(result, mode=mode, statuses=encode([status(row) for row in rows]))
        else:
            raise SystemExit('unknown mode: ' + mode)
        log['runs'][mode] = run
        shown = run['candidates'] if 'candidates' in run else run['ranges']
        print('  %s: %.1fs, %d stretches' % (mode, time.perf_counter() - began, len(shown)), flush=True)
    return log


def report(log, labels):
    out = {}
    for mode, run in log['runs'].items():
        if mode == 'legacy':
            out[mode] = dict(time=dict(total=run['timings']['total'], ratio=run['timings']['ratio'], device='cpu'),
                             stretches=len(run['ranges']), unknown_frames=run['unknown'])
            continue
        out[mode] = measure(run, labels)
    if 'risk' in log['runs'] and 'baseline' in log['runs']:
        out['comparison'] = dict(frames_disagreeing=len(disagree(log['runs']['risk'], log['runs']['baseline'])),
                                 boundary_risk_vs_baseline=boundary_against(log['runs']['risk'], log['runs']['baseline']))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    scanning = commands.add_parser('scan')
    scanning.add_argument('video')
    scanning.add_argument('--modes', default='risk,baseline,legacy')
    scanning.add_argument('--device', default='auto', choices=('auto', 'cpu'))
    scanning.add_argument('--out')
    reporting = commands.add_parser('report')
    reporting.add_argument('log')
    reporting.add_argument('--labels')
    labelling = commands.add_parser('labels')
    labelling.add_argument('log')
    labelling.add_argument('--out', required=True)
    args = parser.parse_args(argv)

    if args.command == 'scan':
        log = scan(args.video, args.modes, args.device)
        if args.out:
            target = Path(args.out)
        else:
            from MergeStudio.core import merge_diagnostics as diag
            target = diag.ROOT / 'review-evals' / (log['fingerprint'] + '.json')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding='utf-8')
        print('log written to', target)
    elif args.command == 'labels':
        log = json.loads(Path(args.log).read_text('utf-8'))
        run = log['runs'].get('risk') or log['runs'].get('baseline')
        template = dict(video=log['video'], note='Fill "label" with noface or flash; erase rows that are not worth keeping; add stretches nobody found.',
                        labels=[dict(start=item['start'], end=item['end'], machine=item['suggestion'], label='')
                                for item in run['candidates'] if item['kind'] == 'noface'])
        Path(args.out).write_text(json.dumps(template, ensure_ascii=False, indent=1), encoding='utf-8')
        print('%d candidates written to %s' % (len(template['labels']), args.out))
    else:
        log = json.loads(Path(args.log).read_text('utf-8'))
        labels = []
        if args.labels:
            raw = json.loads(Path(args.labels).read_text('utf-8'))['labels']
            labels = [dict(start=row['start'], end=row['end'], frames=row['end'] - row['start'] + 1, label=row['label'])
                      for row in raw if row.get('label')]
        print(json.dumps(report(log, labels), ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
