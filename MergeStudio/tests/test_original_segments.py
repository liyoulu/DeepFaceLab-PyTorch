"""CPU-only media verification: original spans bypass images, edits keep sync."""
import hashlib
import json
import subprocess
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from MergeStudio.core import export_pipeline as ep
from MergeStudio.core import segment_export as se
from MergeStudio.core.edit_segments import normalize_edit_segments


def command(*args):
    result = subprocess.run(list(map(str, args)), capture_output=True, timeout=30)
    if result.returncode:
        raise AssertionError(result.stderr.decode(errors='replace')[-2000:])
    return result.stdout


class OriginalSegmentsTests(unittest.TestCase):
    def test_fractional_rates_keep_exact_frames_and_continuous_pts(self):
        # One focused seam check: visible frame IDs survive the real FFmpeg
        # extraction/encode/concat path, including single-frame segments.
        from fractions import Fraction
        for rate in ('30000/1001', '24000/1001'):
            with self.subTest(rate=rate), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, output = root / 'numbered.mp4', root / 'result.mp4'
                pictures = np.zeros((48, 64, 96, 3), dtype=np.uint8)
                for frame in range(48):
                    for bit in range(6):
                        pictures[frame, :, bit * 16:(bit + 1) * 16] = 220 if frame & (1 << bit) else 32
                encoded = subprocess.run([ep._FFMPEG, '-v', 'error', '-y', '-f', 'rawvideo',
                                          '-pix_fmt', 'rgb24', '-s', '96x64', '-r', rate, '-i', 'pipe:0',
                                          '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(source)],
                                         input=pictures.tobytes(), capture_output=True, timeout=30)
                self.assertEqual(encoded.returncode, 0, encoded.stderr)
                edits = [{'start': 0, 'end': 0, 'mode': 'original'}, {'start': 1, 'end': 10},
                         {'start': 11, 'end': 23, 'mode': 'original'}, {'start': 24, 'end': 24},
                         {'start': 40, 'end': 47, 'mode': 'original'}]
                if rate == '24000/1001':
                    # Plain CUT must share the same precise assembly path.
                    edits = [{'start': row['start'], 'end': row['end']} for row in edits]
                with patch.object(ep, '_stage2_detect_frames_mp'), patch.object(ep, '_stage4_swap_faces_mp'):
                    ep.run_export_pipeline(str(source), str(output), encoder='libx264', cut_segments=edits)
                video = cv2.VideoCapture(str(output))
                identities = []
                try:
                    while True:
                        ok, image = video.read()
                        if not ok:
                            break
                        identities.append(sum(1 << bit for bit in range(6)
                                              if image[16:48, bit * 16 + 4:bit * 16 + 12].mean() > 128))
                finally:
                    video.release()
                self.assertEqual(identities, list(range(25)) + list(range(40, 48)))
                info = se.video_info(output)
                records = json.loads(command(ep._FFPROBE, '-v', 'error', '-select_streams', 'v:0',
                                              '-show_frames', '-show_entries', 'frame=best_effort_timestamp',
                                              '-of', 'json', output))['frames']
                timestamps = [int(row['best_effort_timestamp']) for row in records]
                tick = Fraction(info['time_base'])
                frame_ticks = 1 / Fraction(rate) / tick
                self.assertEqual(len(timestamps), 33)
                self.assertEqual(timestamps[0], 0)
                for index, timestamp in enumerate(timestamps):
                    self.assertLessEqual(abs(Fraction(timestamp) - index * frame_ticks), 1,
                                         'seams must stay within one output timebase tick')

    def test_modes_survive_normalization_and_protection_wins(self):
        rows = [{'start': 0, 'end': 29}, {'start': 10, 'end': 19, 'mode': 'original'}]
        self.assertEqual(normalize_edit_segments(rows, 40), [
            {'start': 0, 'end': 9}, {'start': 10, 'end': 19, 'mode': 'original'}, {'start': 20, 'end': 29}])
        for mode in ('typo', None, 0, {}):
            with self.assertRaises(ValueError):
                normalize_edit_segments([{'start': 0, 'end': 1, 'mode': mode}], 40)

    def source(self, directory, audio=True):
        path = directory / 'source.mp4'
        args = [ep._FFMPEG, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=10:duration=4']
        if audio:
            args += ['-f', 'lavfi', '-i', 'aevalsrc=sin(2*PI*(220+220*floor(t))*t):s=48000:d=4', '-c:a', 'aac']
        command(*args, '-c:v', 'libx264', '-shortest', path)
        return path

    def test_real_mixed_full_and_chunked_order_frames_and_audio(self):
        for mode in ('full', 'chunked'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = self.source(root)
                original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
                edits = [{'start': 0, 'end': 9}, {'start': 10, 'end': 19, 'mode': 'original'}, {'start': 30, 'end': 39}]
                rendered, progress = [], []

                def fake_swap(frames, *args, **kwargs):
                    for frame in sorted(frames.glob('*.jpg')):
                        rendered.append(int(frame.stem) - 1)
                        image = cv2.imread(str(frame))
                        image[:] = (200, 0, 200)
                        cv2.imwrite(str(frame), image)

                output = root / 'result.mp4'
                with patch.dict('sys.modules', {'MergeStudio.api.routes_preview': SimpleNamespace(_get_cache_dir=lambda: root / 'preview-cache')}), \
                     patch.object(ep, '_stage2_detect_frames_mp'), patch.object(ep, '_stage4_swap_faces_mp', side_effect=fake_swap), \
                     patch('MergeStudio.core.chunked_export.plan_chunks', return_value=[(0, 4), (5, 24), (25, 39)]):
                    entry = ep.run_export_pipeline
                    extra = {'image_format': 'jpg'}
                    if mode == 'chunked':
                        from MergeStudio.core.chunked_runner import run_chunked_export
                        entry, extra = run_chunked_export, {}
                    entry(str(source), str(output), encoder='libx264', cut_segments=edits,
                          progress_callback=lambda *values: progress.append(values), **extra)
                self.assertEqual(sorted(rendered), list(range(10)) + list(range(30, 40)))
                self.assertEqual(int(se.video_info(output)['nb_frames']), 30)
                self.assertTrue(all(row[2] < 1 for row in progress[:-1]), 'a child must not mark the whole job complete')
                self.assertEqual(progress[-1][2], 1)
                pixels = command(ep._FFMPEG, '-v', 'error', '-i', output, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-')
                frames = np.frombuffer(pixels, dtype=np.uint8).reshape(-1, 64, 96, 3)
                for index in (5, 25):
                    average = frames[index].mean(axis=(0, 1))
                    self.assertGreater(average[0], 140)
                    self.assertLess(average[1], 35)
                    self.assertGreater(average[2], 140)
                # Original segment retains scene variation, rather than our fake swap.
                self.assertGreater(frames[15].std(), 40)
                pcm = command(ep._FFMPEG, '-v', 'error', '-i', output, '-map', '0:a:0', '-f', 'f32le', '-ac', '1', '-ar', '48000', '-')
                samples = np.frombuffer(pcm, dtype='<f4')
                for offset, frequency in ((.2, 220), (1.2, 440), (2.2, 880)):
                    wave = samples[int(offset * 48000):int((offset + .3) * 48000)]
                    peak = np.fft.rfftfreq(len(wave), 1 / 48000)[np.argmax(abs(np.fft.rfft(wave)))]
                    self.assertAlmostEqual(peak, frequency, delta=10)
                self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), original_hash)
                self.assertFalse(list(root.glob('.segments_*')) + list(root.glob('.assembled_*')))

    def test_people_policy_reaches_real_full_and_chunked_encoding(self):
        for mode in ('full', 'chunked'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = self.source(root, audio=False)
                edits = [dict(start=0,end=9,person_mode='single'),
                         dict(start=10,end=19,person_mode='multi'),
                         dict(start=30,end=39,mode='original',person_mode='multi')]
                observed = []

                def detect(frames, database, *args, **kwargs):
                    with closing(sqlite3.connect(database)) as conn:
                        conn.execute('CREATE TABLE IF NOT EXISTS detection_evidence(frame_idx PRIMARY KEY,payload)')
                        for picture in frames.glob('*.[jp][pn]g'):
                            frame = int(picture.stem)
                            for face in range(2 if frame > 10 else 1):
                                ep._db_insert_face(conn,frame,face,[0,0,10,10],[[0,0]]*68,[[1,0,0],[0,1,0]],256)
                            # A second raw detection must veto single-person fallback,
                            # even if its landmarks failed and only one face was saved.
                            if frame == 4:
                                conn.execute('INSERT INTO detection_evidence VALUES(?,?)',(frame,json.dumps(dict(raw_detections=2))))
                        conn.commit()

                def match(frames, database, refs, mapping, *args, **kwargs):
                    with closing(sqlite3.connect(database)) as conn:
                        conn.execute("UPDATE face_data SET model='bound',face_id='person-a' WHERE face_idx=0")
                        conn.commit()

                def swap(frames, database, work, config, mapping, *args, **kwargs):
                    policy = kwargs['person_mode']
                    with closing(sqlite3.connect(database)) as conn:
                        rows = conn.execute('SELECT frame_idx,face_idx,model FROM face_data').fetchall()
                    self.assertEqual(kwargs['default_model'],'current' if policy=='single' else '')
                    self.assertEqual(bool(mapping),policy=='multi')
                    for frame, face, assigned in rows:
                        expected = ('current' if frame!=4 else '') if policy=='single' else ('bound' if face==0 else '')
                        self.assertEqual(assigned,expected)
                    observed.extend((frame,policy) for frame in {r[0] for r in rows})

                with patch.object(ep,'_stage2_detect_frames_mp',side_effect=detect), \
                     patch.object(ep,'_stage3_match_faces',side_effect=match), \
                     patch.object(ep,'_stage4_swap_faces_mp',side_effect=swap), \
                     patch('MergeStudio.core.chunked_export.plan_chunks',return_value=[(0,4),(5,14),(15,39)]):
                    entry = ep.run_export_pipeline
                    if mode == 'chunked':
                        from MergeStudio.core.chunked_runner import run_chunked_export
                        entry = run_chunked_export
                    output = root/'people.mp4'
                    entry(str(source),str(output),encoder='libx264',cut_segments=edits,
                          default_model='current',face_db={'person-a':[1,0]},face_model_map={'person-a':'bound'})
                self.assertEqual(sorted(observed),[(i,'single' if i<=10 else 'multi') for i in range(1,21)])
                self.assertEqual(int(se.video_info(output)['nb_frames']),30)

    def test_all_original_silent_video_needs_no_model_or_extraction(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self.source(root, audio=False)
            output = root / 'original.mp4'
            with patch.object(ep, '_stage1_extract_frames') as extract, patch.object(ep, '_stage4_swap_faces_mp') as swap:
                ep.run_export_pipeline(str(source), str(output), encoder='libx264',
                                       cut_segments=[{'start': 0, 'end': 39, 'mode': 'original'}])
                extract.assert_not_called()
                swap.assert_not_called()
            self.assertEqual(int(se.video_info(output)['nb_frames']), 40)
            last = root / 'last-frame.mp4'
            ep.run_export_pipeline(str(source), str(last), encoder='libx264',
                                   cut_segments=[{'start': 39, 'end': 39, 'mode': 'original'}])
            self.assertEqual(int(se.video_info(last)['nb_frames']), 1)

    def test_existing_dfl_source_frames_are_never_renamed_or_modified(self):
        from DFLIMG import DFLIMG
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self.source(root)
            project = root / 'source'
            project.mkdir()
            aligned = project / 'aligned'
            aligned.mkdir()
            (aligned / '00000_0.jpg').write_bytes(b'metadata supplied by fixture')
            command(ep._FFMPEG, '-v', 'error', '-i', source, '-start_number', '0', project / '%05d.png')
            before = {frame.name: hashlib.sha256(frame.read_bytes()).hexdigest() for frame in project.glob('*.png')}
            seen = []

            def faces(folder, frames, database, *args):
                conn = sqlite3.connect(database)
                try:
                    for index in (0, 10, 30):
                        ep._db_insert_face(conn, index, 0, [0, 0, 10, 10], [[0, 0]] * 4, [[1, 0, 0], [0, 1, 0]], 256)
                    conn.commit()
                finally:
                    conn.close()

            def matching(frames, database, *args, **kwargs):
                conn = sqlite3.connect(database)
                try:
                    seen.extend(index for index, in conn.execute('SELECT frame_idx FROM face_data'))
                finally:
                    conn.close()

            def swapping(frames, *args, **kwargs):
                for frame in frames.glob('*.png'):
                    if int(frame.stem) in ep._cut_keep_set:
                        cv2.imwrite(str(Path(ep._phase_merge_out_dir) / (frame.stem + '.png')), cv2.imread(str(frame)))

            with patch.object(DFLIMG, 'load', return_value=SimpleNamespace(has_data=lambda: True)), \
                 patch.object(ep, '_stage2_read_dfl_aligned', side_effect=faces), \
                 patch.object(ep, '_stage3_match_faces', side_effect=matching), \
                 patch.object(ep, '_stage4_swap_faces_mp', side_effect=swapping), \
                 patch.object(se, 'extract_swap_range') as extraction:
                ep.run_export_pipeline(str(source), str(root / 'result.mp4'), encoder='libx264',
                                       face_model_map={'0_0': 'fixture'}, cut_segments=[
                                           {'start': 0, 'end': 9}, {'start': 10, 'end': 19, 'mode': 'original'}, {'start': 30, 'end': 39}])
                extraction.assert_not_called()
            self.assertEqual(seen, [0, 30], 'protected original faces cannot reach model matching')
            after = {frame.name: hashlib.sha256(frame.read_bytes()).hexdigest() for frame in project.glob('*.png')}
            self.assertEqual(before, after, 'only temporary merged frames may be renumbered')
            self.assertFalse((project / 'merged').exists())

    def test_cancel_preserves_existing_output_and_cleans_temporary_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = self.source(root)
            output = root / 'result.mp4'
            output.write_bytes(b'previous successful export')
            stopped = threading.Event()
            stopped.set()
            with self.assertRaises(ep.StopRequested):
                ep.run_export_pipeline(str(source), str(output), encoder='libx264', stop_event=stopped,
                                       cut_segments=[{'start': 0, 'end': 39, 'mode': 'original'}])
            self.assertEqual(output.read_bytes(), b'previous successful export')
            self.assertFalse(list(root.glob('.segments_*')))


if __name__ == '__main__':
    unittest.main()
