"""Versioned sequence documents. Source frames are half-open; order is authoritative."""
import copy
import hashlib
import json
import math
import os
import subprocess
import tempfile
import threading
import uuid
from filelock import FileLock
from fractions import Fraction
from pathlib import Path

SCHEMA_VERSION = 3
STORE = Path(__file__).resolve().parents[1] / 'workspace' / 'projects'
_lock = threading.RLock()


class RevisionConflict(ValueError):
    pass


def rate(value):
    try:
        result = Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        raise ValueError('帧率无效')
    if not 1 <= result <= 240:
        raise ValueError('帧率应在 1–240 之间')
    return result


def rounded(value):
    return math.floor(value + Fraction(1, 2))


def fingerprint(path):
    path = Path(path).resolve()
    stat = path.stat()
    return hashlib.sha256(json.dumps([os.path.normcase(str(path)), stat.st_size,
                                     stat.st_mtime_ns]).encode()).hexdigest()


def probe_asset(path, *, include_content_hash=True):
    from .segment_export import video_info
    from . import export_pipeline as ep
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError('素材不存在：' + str(path))
    info = video_info(path)
    fps = rate(info.get('avg_frame_rate', '0'))
    nominal = rate(info.get('r_frame_rate', str(fps)))
    if abs(float(fps - nominal)) > max(.0001, float(fps) * .0001):
        raise ValueError('暂不支持可变帧率素材，请先转为恒定帧率')
    total = int(info.get('nb_frames') or ep.probe_frame_count(path))
    if total <= 0:
        raise ValueError('素材没有可读取的视频帧')
    # Rotation metadata is applied by the decoder/FFmpeg, so the project uses display dimensions.
    rotation = next((int(s.get('rotation', 0)) for s in info.get('side_data_list', [])
                     if 'rotation' in s), int(info.get('tags', {}).get('rotate', 0)))
    width, height = int(info['width']), int(info['height'])
    if abs(rotation) % 180 == 90:
        width, height = height, width
    from . import merge_diagnostics as diag
    return dict(id=uuid.uuid4().hex, path=str(path), name=path.name,
                fingerprint=fingerprint(path), contentHash=diag.content_hash(path) if include_content_hash else None,
                fps=str(fps), totalFrames=total,
                width=width, height=height, analysis=None, assignments={})


def new_document(name='未命名项目'):
    return dict(schemaVersion=SCHEMA_VERSION, id=uuid.uuid4().hex, name=name,
                revision=0, settings=dict(fps='30', width=1920, height=1080),
                assets=[], clips=[], people=[], config={}, detector='TinyMog',
                landmarker='insightface-2d106det', resScale=.5, identityThreshold=.5)


def integer(value, label, minimum=0):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(label + '无效')
    return value


def _validate(document, check_files=False):
    doc = copy.deepcopy(document)
    if doc.get('schemaVersion') == 2:
        # Read old projects into a new identity; saving never overwrites the v2 file.
        doc['migratedFrom'] = dict(id=doc['id'], schemaVersion=2)
        doc.update(schemaVersion=SCHEMA_VERSION, id=uuid.uuid4().hex, revision=0)
    if doc.get('schemaVersion') != SCHEMA_VERSION:
        raise ValueError('不支持此项目版本')
    if not isinstance(doc.get('id'), str) or len(doc['id']) != 32 or any(c not in '0123456789abcdef' for c in doc['id']):
        raise ValueError('项目 ID 无效')
    integer(doc.get('revision'), '项目版本')
    settings = doc['settings']
    fps = rate(settings['fps'])
    for key in ('width', 'height'):
        size = integer(settings[key], '项目尺寸', 2)
        if size > 8192 or size % 2:
            raise ValueError('项目尺寸必须是 2–8192 的偶数')
    assets = {}
    for asset in doc['assets']:
        if asset['id'] in assets:
            raise ValueError('素材 ID 重复')
        assets[asset['id']] = asset
        rate(asset['fps'])
        integer(asset['totalFrames'], '素材帧数', 1)
        if not isinstance(asset.get('originalRanges', []), list) or not isinstance(asset.get('identityOriginalRanges', []), list):
            raise ValueError('无脸原画区间无效')
        for protection in asset.get('originalRanges', [])+asset.get('identityOriginalRanges', []):
            lo = integer(protection.get('start'), '原画区间入点')
            hi = integer(protection.get('end'), '原画区间出点')
            if lo > hi or hi >= asset['totalFrames']:
                raise ValueError('无脸原画区间超出素材')
        # 人工复核决定：忽略误检 / 确认人物。逐帧存，帧号必须落在素材内。
        for row in asset.get('identityIgnored', []):
            _review_row(asset, row)
        for row in asset.get('identityConfirms', []):
            _review_row(asset, row)
            if not isinstance(row.get('personId'), str) or not row.get('personId'):
                raise ValueError('确认人物缺少人物 ID')
        # 审阅决定：保留原画 / 需要补全 / 稍后。按素材源帧记录，不随剪辑结构变化。
        decided = set()
        for row in asset.get('reviewDecisions', []):
            _review_decision(asset, row)
            if row['id'] in decided:
                raise ValueError('审阅决定重复')
            decided.add(row['id'])
        # 旧版自动扫描留下的待确认建议：只有区间，没有逐帧证据。
        for suggestion in asset.get('reviewSuggestions', []):
            lo = integer(suggestion.get('start'), '审阅建议的入点')
            hi = integer(suggestion.get('end'), '审阅建议的出点')
            if not 0 <= lo <= hi < asset['totalFrames']:
                raise ValueError('审阅建议超出素材')
        if check_files and fingerprint(asset['path']) != asset['fingerprint']:
            raise ValueError('素材已更改，请重新导入：' + asset['name'])
    ids = set()
    if len(doc['clips']) > 4096:
        raise ValueError('项目片段数量超过 4096')
    for clip in doc['clips']:
        if clip['id'] in ids:
            raise ValueError('片段 ID 重复')
        ids.add(clip['id'])
        asset = assets.get(clip['assetId'])
        if not asset:
            raise ValueError('片段引用的素材不存在')
        start, end = integer(clip['sourceIn'], '入点'), integer(clip['sourceOut'], '出点', 1)
        if not 0 <= start < end <= asset['totalFrames']:
            raise ValueError('片段范围超出素材')
        length = integer(clip['durationFrames'], '片段时长', 1)
        phase=Fraction(clip.get('sourcePhase','0'))
        if not 0<=phase<1:
            raise ValueError('素材采样相位无效')
        expected = (Fraction(end - start)-phase) * fps / rate(asset['fps'])
        if abs(length - expected) > 1:
            raise ValueError('片段时长与素材帧率不一致')
        if clip.get('mode') not in ('original', 'swap', 'inherit'):
            raise ValueError('未知的合成模式')
        if clip.get('legacyPersonMode') not in (None, 'single', 'multi', 'unknown'):
            raise ValueError('未知的局部人物设置')
        volume = clip.get('volume', 1)
        if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not math.isfinite(volume) or not 0 <= volume <= 2:
            raise ValueError('音量应在 0–200% 之间')
    candidates = doc.get('candidateModelIds', [])
    if (not isinstance(candidates, list)
            or any(not isinstance(model, str) or not model.strip() for model in candidates)
            or len(set(candidates)) != len(candidates)):
        raise ValueError('备选模型列表无效')
    pids = [p['id'] for p in doc['people']]
    if len(set(pids)) != len(pids):
        raise ValueError('人物 ID 重复')
    for person in doc['people']:
        if not isinstance(person.get('model', ''), str) or not isinstance(person.get('references', []), list):
            raise ValueError('人物参考或模型设置无效')
    for clip in doc['clips']:
        targets = clip.get('targetPersonIds', [])
        if not isinstance(targets, list) or any(not isinstance(pid, str) for pid in targets):
            raise ValueError('片段指定的人物设置无效')
    threshold = doc.get('identityThreshold', .5)
    if not isinstance(threshold, (int, float)) or not .3 <= threshold <= .9:
        raise ValueError('人物匹配阈值无效')
    if doc.get('identityScope', 'selected') not in ('all', 'selected') or not isinstance(doc.get('defaultModel', ''), str):
        raise ValueError('项目人物设置无效')
    return doc


def _review_row(asset, row):
    """人工复核决定的一条记录：帧号在素材内，框是本图坐标。"""
    if not isinstance(row, dict):
        raise ValueError('人工复核决定无效')
    frame = integer(row.get('frame'), '人工复核的源帧')
    if frame >= asset['totalFrames']:
        raise ValueError('人工复核的源帧超出素材')
    rect = row.get('rect')
    if not isinstance(rect, list) or len(rect) != 4:
        raise ValueError('人工复核的人脸框无效')
    for value in rect:
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            raise ValueError('人工复核的人脸框无效')


def _review_decision(asset, row):
    """A person's answer about one stretch: keep the original, complete it, or decide later."""
    if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id']:
        raise ValueError('审阅决定无效')
    if row.get('kind') not in ('noface', 'unknown', 'manual'):
        raise ValueError('审阅决定的类型无效')
    start = integer(row.get('start'), '审阅决定的入点')
    end = integer(row.get('end'), '审阅决定的出点')
    if not 0 <= start <= end < asset['totalFrames']:
        raise ValueError('审阅决定的范围超出素材')
    if (row.get('decision') not in ('original', 'complete', 'deferred')
            or row.get('state') not in ('applied', 'queued', 'deferred', 'failed')):
        raise ValueError('审阅决定的内容无效')


def validate(document,check_files=False):
    try:
        return _validate(document,check_files)
    except (KeyError,TypeError,OverflowError,ZeroDivisionError,AttributeError) as error:
        raise ValueError('项目数据格式无效：'+str(error)) from error


def compile_plan(document, check_files=True):
    doc = validate(document, check_files)
    fps = rate(doc['settings']['fps'])
    assets = {a['id']: a for a in doc['assets']}
    rows, cursor, prepared = [], 0, {}
    from .identity_decisions import normalize as normalize_decisions
    for clip in doc['clips']:
        asset = assets[clip['assetId']]
        references, mapping = {}, {}
        exclusions={}
        # 人工复核决定（忽略误检 / 确认人物）按源帧生效，不属于剪辑结构；
        # 修剪、重排、复制片段都不会改变它，预览与导出读的是同一份。
        decisions = normalize_decisions(asset)
        for track in (asset.get('analysis') or {}).get('tracks',[]):
            if asset.get('assignments',{}).get(track['id'])=='ignore':
                for observation in track.get('observations',[]):
                    if clip['sourceIn']<=observation['frame']<clip['sourceOut']:
                        exclusions.setdefault(str(observation['frame']),[]).append(observation['rect'])
        targets = clip.get('targetPersonIds') or ([asset['singlePersonId']] if asset.get('singlePerson') and asset.get('singlePersonId') else [])
        if any(pid not in {p['id'] for p in doc['people']} for pid in targets):
            raise ValueError('片段指定的人物已不存在，请检查局部设置')
        # 人物参考在文档里存的是创建当时的特征空间；face_db 一律换成当前空间
        # （带缓存的重提，失败会明确报错让用户重新选参考，绝不混空间判定）。
        space = None
        for person in doc['people']:
            for i, reference in enumerate(person.get('references', [])):
                if not reference.get('embedding'):
                    continue
                if space is None:
                    from .reference_vectors import document_reference_vectors
                    space = document_reference_vectors(doc)
                key = person['id'] + ':' + str(i)
                references[key] = dict(embedding=[float(v) for v in space[key]], person_id=person['id'])
                # Non-target people still compete for identity, but never swap.
                mapping[key] = person.get('model', '') if not targets or person['id'] in targets else ''
        person_mode = None if targets else clip.get('legacyPersonMode')
        scope = 'selected' if targets or person_mode in ('multi', 'unknown') else 'all' if person_mode == 'single' else doc.get('identityScope', 'selected')
        if scope == 'selected' and clip['mode'] != 'original' and any(p.get('bindingUnresolved') and (not targets or p['id'] in targets) for p in doc['people']):
            raise ValueError('旧项目中有未确定的人物处理，请选择模型或忽略该人物')
        if scope == 'selected' and clip['mode'] != 'original' and any(p.get('model') and (not targets or p['id'] in targets) and p.get('references') and all(r.get('invalid') for r in p['references']) for p in doc['people']):
            raise ValueError('人物参考已失效，请重新确认参考或忽略该人物')
        default_model = doc.get('defaultModel', '') if scope == 'all' else ''
        mode = clip['mode']
        if mode == 'inherit':
            mode = 'swap' if any(mapping.values()) or default_model else 'original'
        if mode == 'swap' and not any(mapping.values()) and not default_model:
            raise ValueError('“' + clip.get('name', asset['name']) + '”需要已确认的人物参考和模型')
        row = dict(clipId=clip['id'], assetId=asset['id'], video_path=asset['path'],
                         fingerprint=asset['fingerprint'],
                         sourceIn=clip['sourceIn'], sourceOut=clip['sourceOut'], sourceFps=asset['fps'],
                         sourcePhase=clip.get('sourcePhase','0'),
                         sequenceIn=cursor, durationFrames=clip['durationFrames'],
                         mode=mode, volume=0 if clip.get('muted') else clip.get('volume', 1),
                         face_db=references, face_model_map=mapping,
                         default_model=default_model, person_mode=person_mode, identity_scope=scope,
                         angle_segments=asset.get('angleSegments',doc.get('angleSegments', []) if len(doc['assets'])==1 else []),
                         identity_threshold_ranges=asset.get('identityThresholdRanges',doc.get('identityThresholdRanges', []) if len(doc['assets'])==1 else []),
                         identity_exclusions=exclusions,
                         identity_decisions=decisions,
                         identity_auto=doc.get('automaticIdentity',True),
                         config={**doc.get('config', {}), **clip.get('config', {})})
        # Processing intervals are compiled below the editing model. They cannot
        # become user clips or alter sequence time, including mixed-rate phases.
        protections = (asset.get('originalRanges', []) if clip['mode'] == 'inherit' else [])+asset.get('identityOriginalRanges', [])
        edges = {0, clip['durationFrames']}
        phase = Fraction(clip.get('sourcePhase', '0'))
        step = rate(asset['fps']) / fps
        for protection in protections:
            lo, hi = protection.get('start'), protection.get('end')
            if (isinstance(lo, bool) or isinstance(hi, bool) or not isinstance(lo, int)
                    or not isinstance(hi, int) or not 0 <= lo <= hi < asset['totalFrames']):
                raise ValueError('无脸原画区间无效')
            for edge in (lo, hi + 1):
                edges.add(max(0, min(clip['durationFrames'], math.ceil((edge-clip['sourceIn']-phase)/step))))
        points = sorted(edges)
        for begin, end in zip(points, points[1:]):
            position = phase + begin * step
            source_in = clip['sourceIn'] + math.floor(position)
            source_out = min(clip['sourceOut'], clip['sourceIn'] + math.floor(phase+(end-1)*step)+1)
            part = dict(row, sourceIn=source_in, sourceOut=source_out,
                        sourcePhase=str(position-math.floor(position)),
                        sequenceIn=cursor+begin, durationFrames=end-begin)
            if any(p['start'] <= source_in <= p['end'] for p in protections):
                part['mode'] = 'original'
            if part['mode']=='swap' and asset.get('identityPlan') and doc.get('automaticIdentity',True):
                from .identity_plan import validate as validate_identity_plan, policy_for as identity_policy_for
                if asset['id'] not in prepared: prepared[asset['id']]=validate_identity_plan(doc,asset)
                part['identity_plan']=prepared[asset['id']]
                # 判定层的当前策略（参考/映射/阈值/签名）。references 与 mapping 已按本片段的
                # targetPersonIds 过滤过，所以"这一段只换 A"仍然生效。
                policy_key=('policy',asset['id'],tuple(targets))
                if policy_key not in prepared: prepared[policy_key]=identity_policy_for(doc,asset,references,mapping)
                part['identity_policy']=prepared[policy_key]
            elif part['mode']=='original' and asset.get('identityPlan') and doc.get('automaticIdentity',True):
                # 原画行也带上分析结果：预览的检测面板直接读体检结论，不必逐帧活检测。
                # 分析失效（签名变化等）时静默回退到旧行为。
                try:
                    from .identity_plan import validate as validate_identity_plan, policy_for as identity_policy_for
                    if asset['id'] not in prepared: prepared[asset['id']]=validate_identity_plan(doc,asset)
                    part['identity_plan']=prepared[asset['id']]
                    part['identity_policy']=identity_policy_for(doc,asset,references,mapping)
                except (ValueError,KeyError,OSError):
                    pass
            rows.append(part)
        cursor += clip['durationFrames']
    if not rows:
        raise ValueError('请先向时间轴添加片段')
    return dict(projectId=doc['id'], revision=doc['revision'], settings=doc['settings'],
                detector=doc.get('detector', 'TinyMog'), landmarker=doc.get('landmarker', 'insightface-2d106det'),
                resScale=doc.get('resScale', .5), identityThreshold=doc.get('identityThreshold', .5),
                rows=rows, totalFrames=cursor)


def preload_bindings(plan):
    """A local exclusion must not hide a model required by another clip."""
    references, mapping = {}, {}
    for row in plan['rows']:
        if row['mode'] != 'swap':
            continue
        references.update(row['face_db'])
        for key, model in row['face_model_map'].items():
            if model or key not in mapping:
                mapping[key] = model
        if row.get('default_model'):
            mapping['sequence-default:' + row['clipId']] = row['default_model']
    return references, mapping


def project_path(project_id):
    if len(project_id) != 32 or any(c not in '0123456789abcdef' for c in project_id):
        raise ValueError('项目 ID 无效')
    return STORE / (project_id + '.merge.json')


def _recycle_project(path):
    if os.name != 'nt':
        raise OSError('当前系统无法使用 Windows 回收站')
    powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    command = (
        "$ErrorActionPreference = 'Stop'; "
        "Add-Type -AssemblyName Microsoft.VisualBasic; "
        "[Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile("
        "$env:MERGESTUDIO_RECYCLE_PROJECT_PATH, 'OnlyErrorDialogs', 'SendToRecycleBin', 'ThrowException')"
    )
    try:
        result = subprocess.run(
            [str(powershell), '-NoProfile', '-NonInteractive', '-Command', command],
            env={**os.environ, 'MERGESTUDIO_RECYCLE_PROJECT_PATH': str(path.absolute())},
            capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as error:
        if path.exists():
            raise OSError('移到 Windows 回收站超时，请重试') from error
        return
    if result.returncode or path.exists():
        raise OSError('无法移到 Windows 回收站')


def _restore_recycled(path):
    if os.name != 'nt':
        raise OSError('当前系统无法从 Windows 回收站还原')
    target = Path(path).absolute()
    if target.exists():
        return
    powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    command = (
        "$ErrorActionPreference = 'Stop'; "
        "$target = [System.IO.Path]::GetFullPath($env:MERGESTUDIO_RESTORE_PATH); "
        "$dir = [System.IO.Path]::GetDirectoryName($target).TrimEnd('\\'); "
        "$name = [System.IO.Path]::GetFileName($target); "
        "$shell = New-Object -ComObject Shell.Application; "
        "$bin = $shell.NameSpace(0xA); "
        "$best = $null; $bestTicks = [int64]-1; "
        "foreach ($item in $bin.Items()) { "
        "  $origDir = ($bin.GetDetailsOf($item, 1)).TrimEnd('\\'); "
        "  $origName = $bin.GetDetailsOf($item, 0); "
        "  if ($origDir.Equals($dir, [System.StringComparison]::OrdinalIgnoreCase) -and "
        "      $origName.Equals($name, [System.StringComparison]::OrdinalIgnoreCase)) { "
        "    $rPath = $item.Path; "
        "    $iPath = Join-Path ([System.IO.Path]::GetDirectoryName($rPath)) ('$I' + ([System.IO.Path]::GetFileName($rPath)).Substring(2)); "
        "    $ticks = if (Test-Path -LiteralPath $iPath) { [System.IO.File]::GetLastWriteTimeUtc($iPath).Ticks } else { [System.IO.File]::GetLastWriteTimeUtc($rPath).Ticks }; "
        "    if ($ticks -ge $bestTicks) { $best = $item; $bestTicks = $ticks; } "
        "  } "
        "} "
        "if ($null -eq $best) { throw 'NOT_FOUND' } "
        "$rPath = $best.Path; "
        "$iPath = Join-Path ([System.IO.Path]::GetDirectoryName($rPath)) ('$I' + ([System.IO.Path]::GetFileName($rPath)).Substring(2)); "
        "[System.IO.Directory]::CreateDirectory($dir) | Out-Null; "
        "[System.IO.File]::Move($rPath, $target); "
        "if (Test-Path -LiteralPath $iPath) { Remove-Item -LiteralPath $iPath -Force -ErrorAction SilentlyContinue }"
    )
    try:
        result = subprocess.run(
            [str(powershell), '-NoProfile', '-NonInteractive', '-Command', command],
            env={**os.environ, 'MERGESTUDIO_RESTORE_PATH': str(target)},
            capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as error:
        if not target.exists():
            raise OSError('从 Windows 回收站还原超时，请重试') from error
        return
    if result.returncode or not target.is_file():
        raise OSError('回收站中找不到原文件或无法还原')


def delete(project_id, preserve_assets):
    target = project_path(project_id)
    marker = target.with_suffix('.recycled')
    if not target.parent.is_dir():
        raise FileNotFoundError('项目不存在')
    with _lock, FileLock(str(target) + '.lock', timeout=10):
        if not target.is_file():
            if marker.is_file():
                return
            raise FileNotFoundError('项目不存在')
        preserve_assets(json.loads(target.read_text('utf-8')))
        # Write before recycling so an interrupted request cannot allow an old draft to resurrect the project.
        marker.touch()
        _recycle_project(target)


def save(document, base_revision):
    doc = validate(document)
    target = project_path(doc['id'])
    target.parent.mkdir(parents=True, exist_ok=True)
    with _lock, FileLock(str(target)+'.lock', timeout=10):
        if not target.is_file() and target.with_suffix('.recycled').is_file():
            raise RevisionConflict('此项目已删除，可将当前修改另存为副本')
        previous = json.loads(target.read_text('utf-8')) if target.exists() else None
        current = previous['revision'] if previous else 0
        if current != base_revision:
            raise RevisionConflict('项目已在其他窗口更新，请重新打开；本窗口的修改仍然保留')
        doc['revision'] = current + 1
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix='.saving-', dir=target.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as file:
                json.dump(doc, file, ensure_ascii=False, allow_nan=False)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)
    return doc
