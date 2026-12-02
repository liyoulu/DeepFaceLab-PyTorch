"""Real CPU-only media checks for frame edits; no model or training required."""
import json
import subprocess
from pathlib import Path
import numpy as np
import pytest
from MergeStudio.core.edit_segments import normalize_segments, intersect_chunks, audio_trim_filter
from MergeStudio.core import export_pipeline as ep
from MergeStudio.core.chunked_export import concat_chunks, encode_chunk


def test_ranges_and_chunk_boundaries():
    assert normalize_segments(None) is None
    for rows in [[],[{}],[{'start':4,'end':3}],[{'start':True,'end':3}],[{'start':0,'end':10}]]:
        with pytest.raises(ValueError):normalize_segments(rows,10)
    assert normalize_segments([{'start':5,'end':9},{'start':0,'end':4}],10)==[{'start':0,'end':9}]
    rows=[{'start':2,'end':6},{'start':12,'end':17}]
    assert intersect_chunks([(0,4),(5,9),(10,14),(15,19)],rows)==[(2,4),(5,6),(12,14),(15,17)]


def run(*args):
    result=subprocess.run([str(a) for a in args],capture_output=True,timeout=30)
    assert result.returncode==0,result.stderr.decode(errors='replace')[-2000:]
    return result.stdout


def probe(path):
    return json.loads(run(ep._FFPROBE,'-v','error','-show_streams','-of','json',path))['streams']


def test_real_full_and_chunked_encode_share_frame_and_audio_edits(tmp_path,monkeypatch):
    # Frames 0..9 and 20..29 are kept. Each second has a distinct audio tone.
    source=tmp_path/'source.mp4'
    run(ep._FFMPEG,'-y','-f','lavfi','-i','testsrc2=size=64x64:rate=10:duration=4',
        '-f','lavfi','-i',r'aevalsrc=sin(2*PI*(220+220*floor(t))*t):s=48000:d=4',
        '-c:v','libx264','-c:a','aac','-shortest',source)
    ranges=[{'start':0,'end':9},{'start':20,'end':29}]
    frames=tmp_path/'frames';frames.mkdir()
    run(ep._FFMPEG,'-y','-i',source,'-vf',r'select=lt(n\,10)+between(n\,20\,29)',
        '-vsync','0',frames/'%08d.png')
    monkeypatch.setattr(ep,'_cut_keep_set',None)
    full=tmp_path/'full.mp4'
    ep._stage5_encode_video(frames,str(full),str(source),'libx264','png',lambda *a:None,cut_segments=ranges)
    silent=tmp_path/'silent.mp4'
    run(ep._FFMPEG,'-y','-r','10','-i',frames/'%08d.png','-c:v','libx264',silent)
    chunked=tmp_path/'chunked.mp4'
    concat_chunks([silent],chunked,source,cut_segments=ranges,fps=10)
    parts=[]
    import shutil
    kept=sorted(frames.glob('*.png'))
    for i in range(2):
        part=tmp_path/f'part-{i}.mp4'
        part_frames=tmp_path/f'part-frames-{i}';part_frames.mkdir()
        for frame in kept[i*10:(i+1)*10]:shutil.copyfile(frame,part_frames/frame.name)
        encode_chunk(part_frames,part,source,'libx264',10)
        parts.append(part)
    multi=tmp_path/'chunked-multi.mp4'
    concat_chunks(parts,multi,source,cut_segments=ranges,fps=10)
    for path in [full,chunked,multi]:
        streams=probe(path);video=next(s for s in streams if s['codec_type']=='video')
        assert int(video['nb_frames'])==20
        assert float(video['duration'])==pytest.approx(2,abs=.03)
        audio=next(s for s in streams if s['codec_type']=='audio')
        assert float(audio['duration'])==pytest.approx(2,abs=.06)
        pcm=run(ep._FFMPEG,'-v','error','-i',path,'-map','0:a:0','-f','f32le','-ac','1','-ar','48000','-')
        samples=np.frombuffer(pcm,dtype='<f4')
        # The second retained second comes from source t=2 (660 Hz), not t=1.
        for offset,hz in [(.2,220),(1.2,660)]:
            part=samples[int(offset*48000):int((offset+.3)*48000)]
            peak=np.fft.rfftfreq(len(part),1/48000)[np.argmax(abs(np.fft.rfft(part)))]
            assert peak==pytest.approx(hz,abs=10)
    # Silent media remains exportable through the same chunk concatenation path.
    no_audio=tmp_path/'no-audio.mp4'
    concat_chunks([silent],no_audio,silent,cut_segments=ranges,fps=10)
    assert not any(s['codec_type']=='audio' for s in probe(no_audio))


def test_audio_filter_uses_frame_exclusive_end():
    assert 'end=1.000000000' in audio_trim_filter([{'start':0,'end':29}],30)


def test_chunk_runner_delegates_edits_to_shared_frame_pipeline(tmp_path,monkeypatch):
    from MergeStudio.core import chunked_runner as runner
    from MergeStudio.core import segment_export
    video=tmp_path/'clip.mp4';video.write_bytes(b'fixture')
    monkeypatch.setattr(runner,'_check_ffmpeg',lambda:None)
    monkeypatch.setattr(runner,'probe_frame_count',lambda *a:40)
    monkeypatch.setattr(ep,'verified_frame_count',lambda *a:40)
    calls=[]
    monkeypatch.setattr(segment_export,'run_segment_export',lambda *a,**k:calls.append((a,k)))
    ranges=[{'start':0,'end':9},{'start':20,'end':29}]
    runner.run_chunked_export(str(video),str(tmp_path/'result.mp4'),cut_segments=ranges)
    assert calls[0][1]['cut_segments']==ranges and calls[0][1]['export_mode']=='chunked'
    assert video.read_bytes()==b'fixture'
