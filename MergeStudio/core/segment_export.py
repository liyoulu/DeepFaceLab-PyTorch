"""Mixed swap/original exports. Original ranges never become image sequences."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

from MergeStudio.core import export_pipeline as ep
from MergeStudio.core.edit_segments import normalize_edit_segments, normalize_segments


def run_ffmpeg(command, stop_event=None):
    """Cancellable subprocess, also visible to the existing export reset action."""
    with tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=errors,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        name = 'segment-' + str(proc.pid)
        ep.register_child(name, proc)
        try:
            while proc.poll() is None:
                if stop_event and stop_event.is_set():
                    raise ep.StopRequested('Export cancelled')
                try:
                    proc.wait(timeout=.2)
                except subprocess.TimeoutExpired:
                    pass
            if stop_event and stop_event.is_set():
                raise ep.StopRequested('Export cancelled')
            if proc.returncode:
                errors.seek(max(0, errors.tell() - 3000))
                raise RuntimeError('片段编码失败：' + errors.read().decode('utf-8', errors='replace'))
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            ep.unregister_child(name, proc)


def extract_swap_range(video, folder, row, fmt, stop_event=None):
    """Temporary files keep the existing FFmpeg global 1-based frame identity."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    count = row['end'] - row['start'] + 1
    ext = 'png' if fmt == 'png' else 'jpg'
    command = [ep._FFMPEG, '-v', 'error', '-y', '-i', str(video), '-map', '0:v:0',
               '-vf', f"trim=start_frame={row['start']}:end_frame={row['end'] + 1}",
               '-frames:v', str(count), '-an', '-fps_mode', 'passthrough',
               '-start_number', str(row['start'] + 1), '-pix_fmt', 'rgb24']
    if ext == 'jpg':
        command += ['-q:v', '2']
    run_ffmpeg(command + [str(folder / ('%08d.' + ext))], stop_event)
    if len(list(folder.glob('*.' + ext))) != count:
        raise RuntimeError('换脸片段切帧数量不匹配，请检查源视频时间轴')


def video_info(path):
    # 网络盘（\NAS）上 ffprobe 可能长时间卡在 IO：subprocess 的 timeout 只在
    # 进程无法结束时生效，卡在内核 IO 等待时进程仍存活，超时不会触发。
    # 因此这里显式限时并给出可读错误，避免导出预检永久停在"正在核对…"。
    try:
        result = subprocess.run([ep._FFPROBE, '-v', 'error', '-select_streams', 'v:0',
                                 '-show_streams', '-of', 'json', str(path)],
                                capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise RuntimeError('读取视频信息超时（素材可能位于网络盘且响应缓慢）：'+str(path))
    except OSError as error:
        raise RuntimeError('无法调用 ffprobe：'+str(error))
    if result.returncode:
        raise RuntimeError('无法读取片段视频信息')
    streams = json.loads(result.stdout).get('streams', [])
    if not streams:
        raise RuntimeError('片段没有视频流')
    return streams[0]


def encode_original(video, output, row, encoder, fps, bitrate='', stop_event=None):
    count = row['end'] - row['start'] + 1
    # Same output encoder, frame rate and pixel format as the swap export.
    # Decode/encode stays inside FFmpeg; no detector, model or image files.
    command = [ep._FFMPEG, '-v', 'error', '-y', '-i', str(video), '-map', '0:v:0',
               '-vf', f"trim=start_frame={row['start']}:end_frame={row['end'] + 1},setpts=N/({fps}*TB),scale=in_range=auto:out_range=tv,format=yuv420p",
               '-frames:v', str(count), '-an', '-r', str(fps), '-c:v', encoder, '-pix_fmt', 'yuv420p', '-color_range', 'tv']
    if bitrate:
        command += ['-b:v', str(bitrate)]
    run_ffmpeg(command + [str(output)], stop_event)


def run_segment_export(video_path, output_path, *, cut_segments, export_mode='full',
                       encoder='h264_nvenc', progress_callback=None, stop_event=None, **options):
    """Use existing swap engines for swap ranges and direct video for originals."""
    from MergeStudio.core.chunked_export import concat_chunks, plan_chunks
    from MergeStudio.core.chunked_runner import _probe_fps_bitrate
    total = ep.verified_frame_count(video_path)
    plan = normalize_edit_segments(cut_segments, total)
    from .segment_people import validate_export
    validate_export(plan, options.get('face_db'), options.get('face_model_map'), options.get('default_model'))
    kept = normalize_segments(plan, total)
    expected = sum(row['end'] - row['start'] + 1 for row in plan)
    target = Path(output_path)
    if target.resolve() == Path(video_path).resolve():
        raise ValueError('导出路径不能覆盖原视频')
    target.parent.mkdir(parents=True, exist_ok=True)
    fps, bitrate = _probe_fps_bitrate(video_path)
    source_info = video_info(video_path)
    from fractions import Fraction
    try:
        nominal = float(Fraction(source_info.get('r_frame_rate', '0')))
        average = float(Fraction(source_info.get('avg_frame_rate', '0')))
    except (ValueError, ZeroDivisionError):
        nominal = average = 0
    if nominal > 0 and average > 0 and abs(nominal - average) > max(1e-5, nominal * .0001):
        raise ValueError('检测到可变帧率视频：请先转为恒定帧率，再进行逐帧剪辑与换脸导出')
    done = 0
    # 分阶段计时：没有它，"优化"只能靠猜。同一行的多次 emit 累加到当前阶段。
    import time as _time
    _clock = {'stage': None, 'since': _time.perf_counter(), 'total': {}}

    def _tick(stage):
        now = _time.perf_counter()
        current = _clock['stage']
        if current != stage:
            if current is not None:
                _clock['total'][current] = _clock['total'].get(current, 0.) + (now - _clock['since'])
            _clock['stage'] = stage
            _clock['since'] = now

    def _report_timings():
        _tick(None)
        def _name(stage):
            try:
                return ep.STAGE_NAMES[stage]
            except (IndexError, TypeError):
                return str(stage)
        rows = sorted(_clock['total'].items(), key=lambda item: -item[1])
        text = ' · '.join('%s %.1fs' % (_name(stage), seconds)
                          for stage, seconds in rows if seconds >= .05)
        print('[Export] 阶段耗时：%s' % (text or '无'), flush=True)

    def emit(stage, amount, message):
        if stop_event and stop_event.is_set():
            raise ep.StopRequested('Export cancelled')
        _tick(stage)
        if progress_callback:
            progress_callback(stage, ep.STAGE_NAMES[stage], min(.99, amount), message)

    # Own a unique directory; never rename or remove the user's project frames.
    buffer = Path(options.get('buffer_dir') or target.parent)
    buffer.mkdir(parents=True, exist_ok=True)
    if export_mode == 'chunked':
        chunks = plan_chunks(total, buffer, free_frac=options.get('free_frac', .25),
                             max_chunk_gb=options.get('max_chunk_gb', 20))
        bounded = []
        for row in plan:
            if row.get('mode') == 'original':
                bounded.append(row)  # No image buffer to budget for originals.
            else:
                bounded.extend({**row, 'start': max(start, row['start']), 'end': min(end, row['end'])}
                               for start, end in chunks if max(start, row['start']) <= min(end, row['end']))
        plan = bounded
    old_output, old_keep = ep._phase_merge_out_dir, ep._cut_keep_set
    try:
        with tempfile.TemporaryDirectory(prefix='.segments_', dir=buffer) as directory:
            parts, first_info = [], None
            for index, row in enumerate(plan):
                count = row['end'] - row['start'] + 1
                prefix = f'片段 {index + 1}/{len(plan)}'
                part = Path(directory) / f'part-{index:04d}.mp4'
                emit(0, done / expected, prefix)
                if row.get('mode') == 'original':
                    if options.get('diagnostic_job_id'):
                        from MergeStudio.core import merge_diagnostics as diag
                        for batch in range(row['start'],row['end']+1,128):
                            diag.save_records(options['diagnostic_job_id'],[
                                dict(frame_idx=frame,status='original',faces=[],reason='edit_decision')
                                for frame in range(batch,min(batch+128,row['end']+1))])
                    emit(6, done / expected, prefix + ' · 保留原画（跳过换脸）')
                    encode_original(video_path, part, row, encoder, fps, bitrate, stop_event)
                else:
                    def child_progress(stage, name, pct, message=''):
                        # The UI has one bar per stage, so report this stage's
                        # fraction rather than an overall seven-stage fraction.
                        emit(stage, pct, prefix + ' · ' + message)
                    common = {key: options[key] for key in ('config', 'face_db', 'face_model_map', 'hwaccel', 'num_workers', 'default_model', 'identity_threshold', 'identity_threshold_ranges', 'diagnostic_job_id', 'identity_decisions', 'identity_policy', 'keep_original_frames') if key in options}
                    common.update(video_path=video_path, output_path=str(part), encoder=encoder,
                                  cut_segments=[{'start': row['start'], 'end': row['end']}],
                                  progress_callback=child_progress, stop_event=stop_event)
                    if options.get('identity_exclusions'):
                        common['identity_exclusions']=options['identity_exclusions']
                    if options.get('identity_plan'):
                        common['identity_plan']=options['identity_plan']
                    if 'identity_auto' in options: common['identity_auto']=options['identity_auto']
                    person_mode = row.get('person_mode')
                    if person_mode:
                        common['person_mode'] = person_mode
                    if person_mode in ('multi', 'unknown'):
                        common['default_model'] = ''
                    elif person_mode == 'single':
                        common['face_model_map'] = {}
                    ep._phase_merge_out_dir, ep._cut_keep_set = None, None
                    for key in ('image_format', 'angle_segments', 'detector', 'landmarker', 'res_scale'):
                        if key in options:
                            common[key] = options[key]
                    ep.run_export_pipeline(**common, _isolated_segment=True)
                info = video_info(part)
                if int(info.get('nb_frames') or ep.probe_frame_count(part)) != count:
                    raise RuntimeError(prefix + ' · 输出帧数不匹配，已停止拼接')
                signature = tuple(info.get(key) for key in ('codec_name', 'width', 'height', 'pix_fmt', 'time_base'))
                if first_info is not None and signature != first_info:
                    print(f'[Segments] incompatible streams: {first_info} / {signature}', flush=True)
                    raise RuntimeError('片段编码参数不一致，无法安全拼接')
                first_info = signature
                parts.append(part)
                done += count
            emit(6, .99, '拼接原画与换脸片段，合入原音轨…')
            # No cuts: keep one continuous source audio track, without re-encoding.
            audio_ranges = None if kept == [{'start': 0, 'end': total - 1}] else kept
            # Assembly sits on the output volume even when the image buffer is
            # on another disk, so replacement is atomic and never crosses disks.
            with tempfile.TemporaryDirectory(prefix='.assembled_', dir=target.parent) as assembly:
                staged = Path(assembly) / 'assembled.mp4'
                concat_chunks(parts, staged, video_path, cut_segments=audio_ranges, fps=fps, stop_event=stop_event,
                              frame_counts=[row['end'] - row['start'] + 1 for row in plan])
                actual = int(video_info(staged).get('nb_frames') or ep.probe_frame_count(staged))
                if actual != expected:
                    print(f'[Segments] assembled frame count: expected={expected}, actual={actual}', flush=True)
                    raise RuntimeError('拼接后的总帧数不匹配，未替换导出文件')
                emit(6, .99, '验证完成')
                os.replace(staged, target)
    finally:
        ep._phase_merge_out_dir, ep._cut_keep_set = old_output, old_keep
        _report_timings()
    if progress_callback:
        progress_callback(6, ep.STAGE_NAMES[6], 1.0, 'Complete')
