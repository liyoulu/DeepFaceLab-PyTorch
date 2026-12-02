"""Read-only MergeStudio diagnostics. No apply/export/process-control commands."""
import argparse
import json
from pathlib import Path
import sys
import urllib.error
import urllib.request


def main():
    if hasattr(sys.stdout,'reconfigure'):
        sys.stdout.reconfigure(encoding='utf8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',help='MergeStudio URL; defaults to service registry')
    commands = parser.add_subparsers(dest='command',required=True)
    analyze = commands.add_parser('analyze',help='Create analysis only; never alter project/video')
    analyze.add_argument('--settings',required=True,help='AnalysisRequest JSON file')
    people = commands.add_parser('people-scan',help='Scan people segments on CPU; return ranges without applying edits')
    people.add_argument('video_path')
    for name in ('people-status','people-cancel'):
        commands.add_parser(name).add_argument('job_id')
    for name in ('status','intervals','frame','preview','plan','cancel'):
        cmd = commands.add_parser(name)
        cmd.add_argument('job_id')
        if name=='frame':cmd.add_argument('frame',type=int)
        if name=='preview':cmd.add_argument('--settings',required=True,help='RepairPreview JSON; dry-run only')
        if name=='plan':cmd.add_argument('plan_id')
        if name=='intervals':cmd.add_argument('--reason',default='')
    args = parser.parse_args()
    url = args.url
    if not url:
        registry = Path(__file__).resolve().parents[1]/'logs/ui-services/registry.json'
        url = json.loads(registry.read_text('utf8')).get('merge',{}).get('url')
    if not url:parser.error('MergeStudio is not registered; pass --url')
    path,body = '/api/analysis/jobs',None
    if args.command=='people-scan':path='/api/timeline/people-scan';body={'video_path':args.video_path}
    elif args.command in ('people-status','people-cancel'):
        path='/api/timeline/people-scan/'+args.job_id
        if args.command=='people-cancel':path+='/cancel';body={}
    elif args.command=='analyze':body=json.loads(Path(args.settings).read_text('utf8'))
    else:
        path += '/'+args.job_id
        if args.command=='intervals':path+='/intervals'+('?reason='+args.reason if args.reason else '')
        if args.command=='frame':path+='/frames/'+str(args.frame)
        if args.command=='preview':path+='/repair-preview';body=json.loads(Path(args.settings).read_text('utf8'))
        if args.command=='plan':path+='/plans/'+args.plan_id
        if args.command=='cancel':path+='/cancel';body={}
    request=urllib.request.Request(url.rstrip('/')+path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(request,timeout=15) as response:
            result=json.load(response)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except urllib.error.HTTPError as error:
        print(error.read().decode('utf8'),file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
