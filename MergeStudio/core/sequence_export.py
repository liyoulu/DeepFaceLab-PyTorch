"""Render an ordered sequence, preserving repeated sources and linked audio."""
import json
import os
import tempfile
import shutil
import math
from fractions import Fraction
from pathlib import Path
from . import export_pipeline as ep
from .segment_export import run_ffmpeg, run_segment_export, video_info


def _media_rate(value):
    """Drop ffprobe's fractional noise before choosing an MP4 track timescale."""
    rate = Fraction(value)
    simple = rate.limit_denominator(100_000)
    return simple if simple > 0 and abs(rate - simple) < Fraction(1, 10_000_000) else rate


def _coalesce(rows):
    """Export rows of one clip go back together into a single pass.

    compile_plan splits a clip at every keep-original range so preview and review
    can treat the stretches separately. Export must not: every split row would
    decode the source from frame 0 and restart the swap pipeline on its own.
    The merged row is exactly the unsplit clip row plus `original_ranges`, the
    protected source stretches that must skip the swap and stay as extracted.
    """
    groups = []
    for row in rows:
        if (groups and groups[-1][0]['clipId'] == row['clipId']
                and groups[-1][0]['assetId'] == row['assetId']
                and groups[-1][-1]['sequenceIn'] + groups[-1][-1]['durationFrames'] == row['sequenceIn']):
            groups[-1].append(row)
        else:
            groups.append([row])
    out = []
    for group in groups:
        if len(group) == 1:
            out.append(dict(group[0]))
            continue
        merged = dict(group[0], sourceOut=group[-1]['sourceOut'],
                      durationFrames=sum(row['durationFrames'] for row in group))
        if all(row['mode'] == 'original' for row in group):
            merged['mode'] = 'original'
        else:
            merged['mode'] = 'swap'
            protected = [[row['sourceIn'], row['sourceOut'] - 1] for row in group if row['mode'] == 'original']
            if protected:
                merged['original_ranges'] = protected
        out.append(merged)
    return out


def run_sequence_export(plan, output_path, encoder='libx264', progress_callback=None,
                        stop_event=None, **options):
    target = Path(output_path).resolve()
    if any(target == Path(row['video_path']).resolve() for row in plan['rows']):
        raise ValueError('导出路径不能覆盖任何原素材')
    target.parent.mkdir(parents=True, exist_ok=True)
    settings = plan['settings']
    fps = _media_rate(settings['fps'])
    total = plan['totalFrames']
    done = 0
    overall = 0.
    def emit(stage, pct, message):
        nonlocal overall
        if stop_event and stop_event.is_set():
            raise ep.StopRequested('Export cancelled')
        if progress_callback:
            overall=max(overall,pct)
            progress_callback(stage, ep.STAGE_NAMES[stage], overall, message)
    with tempfile.TemporaryDirectory(prefix='.sequence-', dir=target.parent) as directory:
        root = Path(directory)
        parts = []
        audio_file=root/'sequence.pcm'
        rows = _coalesce(plan['rows'])
        for index, row in enumerate(rows):
            prefix = f'片段 {index+1}/{len(rows)}'
            emit(0, .9*done / total, prefix + ' · 准备')
            source = row['video_path']
            from .project_document import fingerprint
            if fingerprint(source)!=row['fingerprint']:
                raise ValueError('导出期间素材已更改，未替换成片')
            source_rate = _media_rate(row['sourceFps'])
            phase=Fraction(row.get('sourcePhase','0'))/source_rate
            start = float(Fraction(row['sourceIn'], 1) / source_rate+phase)
            seconds = float(Fraction(row['durationFrames'], 1) / fps)
            raw = source
            if row['mode'] == 'swap':
                raw = str(root / f'swap-{index}.mp4')
                run_segment_export(source, raw,
                    cut_segments=[dict(start=row['sourceIn'], end=row['sourceOut']-1,
                                       **({'person_mode': row['person_mode']} if row.get('person_mode') else {}))],
                    export_mode=options.get('export_mode', 'full'), encoder=encoder,
                    face_db=row['face_db'], face_model_map=row['face_model_map'], default_model=row.get('default_model', ''),
                    config=row['config'], detector=plan['detector'], landmarker=plan['landmarker'],
                    identity_exclusions=row.get('identity_exclusions',{}),
                    identity_plan=row.get('identity_plan'),identity_auto=row.get('identity_auto',True),
                    identity_decisions=row.get('identity_decisions'),
                    identity_policy=row.get('identity_policy'),
                    # 导出自己也是"一次诊断"：把逐帧决定落到它自己的任务里，
                    # 否则"导出的决定"无从审计，也没法和预览比对。
                    diagnostic_job_id=options.get('diagnostic_job_id', ''),
                    angle_segments=row.get('angle_segments', []),
                    identity_threshold_ranges=row.get('identity_threshold_ranges', []),
                    res_scale=plan['resScale'], identity_threshold=plan['identityThreshold'],
                    num_workers=options.get('num_workers', 1), image_format=options.get('image_format', 'png'),
                    buffer_dir=options.get('buffer_dir', ''), free_frac=options.get('free_frac', .25),
                    max_chunk_gb=options.get('max_chunk_gb', 20), stop_event=stop_event,
                    **({'keep_original_frames': row['original_ranges']} if row.get('original_ranges') else {}),
                    progress_callback=lambda stage, name, pct, msg: emit(stage, .9*(done+row['durationFrames']*.9*(stage+min(1.,pct))/7)/total, prefix+' · '+msg))
            # Audio is always read from the original asset, never sorted/unioned.
            import subprocess
            audio = subprocess.run([ep._FFPROBE, '-v', 'error', '-select_streams', 'a:0',
                                    '-show_entries', 'stream=index', '-of', 'json', source],
                                   capture_output=True, timeout=30)
            if audio.returncode:
                raise ValueError('无法读取素材音轨：' + source)
            has_audio = bool(json.loads(audio.stdout).get('streams'))
            part = root / f'clip-{index:04d}.mp4'
            timebase=math.lcm(source_rate.numerator,fps.numerator,phase.denominator)
            ticks=timebase*source_rate.denominator//source_rate.numerator
            phase_ticks=int(phase*timebase)
            vf = (f'trim=start_frame={row["sourceIn"]}:end_frame={row["sourceOut"]},'
                  if row['mode'] == 'original' else '')
            vf += (f'settb=1/{timebase},setpts=N*{ticks}-{phase_ticks},fps={fps}:start_time=0:round=up,scale={settings["width"]}:{settings["height"]}:force_original_aspect_ratio=decrease,'
                   f'pad={settings["width"]}:{settings["height"]}:(ow-iw)/2:(oh-ih)/2,setsar=1,'
                   f'tpad=stop_mode=clone:stop_duration=1,trim=end_frame={row["durationFrames"]},'
                   f'setpts=N/({fps}*TB),format=yuv420p')
            command = [ep._FFMPEG, '-v', 'error', '-y', '-i', str(raw)]
            if has_audio:
                command += ['-i', source]
                af = f'[1:a:0]atrim=start={start}:duration={seconds},asetpts=PTS-STARTPTS,volume={row["volume"]},aresample=48000,apad'
            else:
                command += ['-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo']
                af = ' [1:a:0]asetpts=PTS-STARTPTS,apad'
            # Rounded cumulative sample positions prevent audio rounding drift over many edits.
            from .project_document import rounded
            samples=rounded(Fraction(row['sequenceIn']+row['durationFrames'])*48000/fps)-rounded(Fraction(row['sequenceIn'])*48000/fps)
            af+=f',atrim=end_sample={samples}[audio]'
            pcm=root/'clip.pcm'
            command += ['-filter_complex', f'[0:v:0]{vf}[video];{af}',
                        '-map', '[video]', '-frames:v', str(row['durationFrames']),
                        '-r', str(fps), '-c:v', encoder, '-pix_fmt', 'yuv420p',
                        '-t', str(seconds), str(part), '-map','[audio]','-c:a','pcm_s16le',
                        '-ar','48000','-ac','2','-f','s16le',str(pcm)]
            emit(6, .9*(done+row['durationFrames']*.9)/total, prefix + (' · 保留原画（跳过换脸）' if row['mode']=='original' else ' · 整理画面与原声'))
            run_ffmpeg(command, stop_event)
            if pcm.stat().st_size != samples*4:
                raise ValueError(prefix+' 原声音频采样数量不匹配')
            with audio_file.open('ab') as destination,pcm.open('rb') as source_audio:
                shutil.copyfileobj(source_audio,destination)
            pcm.unlink()
            actual = int(video_info(part).get('nb_frames') or ep.probe_frame_count(part))
            if actual != row['durationFrames']:
                raise ValueError(prefix + ' 输出帧数不匹配')
            parts.append(part)
            done += row['durationFrames']
        # Video is stream-copied; audio is encoded once, with no AAC priming gap per edit.
        listing = root / 'parts.txt'
        listing.write_text(''.join("file '"+p.name+"'\n" for p in parts), encoding='utf-8')
        video = root / 'video.mp4'
        run_ffmpeg([ep._FFMPEG,'-v','error','-y','-f','concat','-safe','0','-i',str(listing),
                    '-an','-c:v','copy','-video_track_timescale',str(fps.numerator),str(video)],stop_event)
        assembled = root / 'assembled.mp4'
        # ★ 导出前清掉上次被中断留下的同名残留（上游 ce1035b）：留着的话用户
        #   看到一个旧的 assembled.mp4 不知道能不能删。
        if assembled.exists():
            try:
                assembled.unlink()
            except OSError:
                pass
        command = [ep._FFMPEG,'-v','error','-y','-i',str(video),'-f','s16le','-ar','48000','-ac','2','-i',str(audio_file)]
        command += ['-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac',
                    '-t',str(float(Fraction(total,1)/fps)),'-movflags','+faststart',str(assembled)]
        # faststart 会把整份文件重写一遍，进度条却已到 99%——文案里分清「收尾中」，
        # 免得用户以为完成就关应用，留下半截文件。
        emit(6,.99,'拼接成片并验证原声（faststart 收尾要重写整份文件，请勿中途关闭）…')
        run_ffmpeg(command,stop_event)
        if int(video_info(assembled).get('nb_frames') or ep.probe_frame_count(assembled)) != total:
            raise ValueError('成片帧数不匹配，未替换导出文件')
        emit(6,.99,'验证完成')
        if any(fingerprint(row['video_path'])!=row['fingerprint'] for row in plan['rows']):
            raise ValueError('导出期间素材已更改，未替换成片')
        os.replace(assembled,target)
    emit(6,1.,'Complete')
