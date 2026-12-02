"""Processing metadata must not mutate the ordered edit or its sampled frames."""
import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fractions import Fraction

import numpy as np

from MergeStudio.core import project_document as p
from MergeStudio.tests import test_sequence_project as media_fixtures
from MergeStudio.core.sequence_export import run_sequence_export


class ProcessingTests(unittest.TestCase):
    def fixture(self):
        doc=p.new_document()
        doc['settings']=dict(fps='30',width=96,height=64)
        doc['assets']=[dict(id='a',path='source.mp4',fingerprint='f',totalFrames=300,fps='30',name='source',originalRanges=[])]
        doc['clips']=[dict(id=str(i),assetId='a',sourceIn=lo,sourceOut=hi,durationFrames=hi-lo,
                           mode='inherit',volume=1,muted=False,config={}) for i,(lo,hi) in enumerate([(200,300),(0,100),(200,300)])]
        doc.update(identityScope='all',defaultModel='model')
        return doc

    def test_noface_processing_preserves_order_repetition_duration_and_manual_override(self):
        doc=self.fixture();doc['assets'][0]['originalRanges']=[dict(start=210,end=219)]
        before=copy.deepcopy(doc);plan=p.compile_plan(doc,False)
        self.assertEqual(doc,before)
        self.assertEqual([(r['sourceIn'],r['sourceOut'],r['mode']) for r in plan['rows']],
                         [(200,210,'swap'),(210,220,'original'),(220,300,'swap'),(0,100,'swap'),(200,210,'swap'),(210,220,'original'),(220,300,'swap')])
        self.assertEqual(plan['totalFrames'],300)
        self.assertEqual([r['sequenceIn'] for r in plan['rows']],[0,10,20,100,200,210,220])
        doc['clips'][0]['mode']='swap'
        self.assertEqual(p.compile_plan(doc,False)['rows'][0]['durationFrames'],100)
        doc['clips'][0]['mode']='original'
        self.assertEqual(p.compile_plan(doc,False)['rows'][0]['mode'],'original')

    def test_processing_partition_preserves_fractional_phase_for_every_output_sample(self):
        doc=self.fixture();doc['assets'][0].update(fps='24',originalRanges=[dict(start=3,end=6),dict(start=10,end=13)])
        doc['clips']=[dict(id='c',assetId='a',sourceIn=0,sourceOut=24,sourcePhase='1/5',durationFrames=30,mode='inherit',volume=1)]
        plan=p.compile_plan(doc,False);samples=[]
        for r in plan['rows']:
            samples.extend((r['sourceIn']+int(Fraction(r['sourcePhase'])+Fraction(f)*24/30),r['mode']) for f in range(r['durationFrames']))
        expected=[int(Fraction('1/5')+Fraction(f)*24/30) for f in range(30)]
        self.assertEqual([s for s,_ in samples],expected)
        self.assertTrue(all(mode==('original' if 3<=s<=6 or 10<=s<=13 else 'swap') for s,mode in samples))

    def test_v2_load_migrates_to_copy_and_retains_explicit_choices(self):
        doc=self.fixture();doc['schemaVersion']=2;doc['clips'][0]['mode']='original';doc['clips'][1]['mode']='swap';doc['clips'][1]['targetPersonIds']=['p']
        before=copy.deepcopy(doc);new=p.validate(doc)
        self.assertEqual(doc,before);self.assertNotEqual(new['id'],doc['id']);self.assertEqual(new['schemaVersion'],3)
        self.assertEqual(new['migratedFrom']['id'],doc['id']);self.assertEqual(new['clips'],doc['clips'])

    def test_local_single_person_default_does_not_widen_other_clips(self):
        doc=self.fixture();doc['identityScope']='selected'
        doc['people']=[dict(id='p',model='person-model',references=[dict(embedding=[1.,0.])])]
        doc['clips'][0]['legacyPersonMode']='single'
        # 参考重提走真实素材+landmarker；fixture 参考没有来源帧，用确定性恒等替换。
        def fixture_space(document):
            return {str(person['id'])+':'+str(i): np.asarray(ref['embedding'],np.float32)
                    for person in document.get('people',[])
                    for i,ref in enumerate(person.get('references',[])) if ref.get('embedding')}
        with patch('MergeStudio.core.reference_vectors.document_reference_vectors',side_effect=fixture_space):
            rows=p.compile_plan(doc,False)['rows']
        self.assertEqual([r['identity_scope'] for r in rows],['all','selected','selected'])
        self.assertEqual([r['default_model'] for r in rows],['model','',''])

    def test_protection_subrows_coalesce_into_one_export_pass(self):
        """Protections split a clip for preview/review only; export goes back to one pass."""
        from MergeStudio.core.sequence_export import _coalesce
        def row(clip,seq,dur,mode,source_in,source_out):
            return dict(clipId=clip,assetId='a',sequenceIn=seq,durationFrames=dur,mode=mode,
                        sourceIn=source_in,sourceOut=source_out)
        rows=[row('c',0,10,'swap',0,10),row('c',10,10,'original',10,20),row('c',20,10,'swap',20,30),
              row('d',30,5,'original',0,5),row('d',35,5,'original',5,10),
              row('e',40,5,'swap',0,5),row('f',45,5,'swap',0,5)]
        out=_coalesce(rows)
        self.assertEqual([(r['clipId'],r['mode'],r['durationFrames'],r['sourceIn'],r['sourceOut']) for r in out],
                         [('c','swap',30,0,30),('d','original',10,0,10),('e','swap',5,0,5),('f','swap',5,0,5)])
        self.assertEqual(out[0]['original_ranges'],[[10,19]])
        self.assertNotIn('original_ranges',out[1])
        # 相邻不同片段不合并：sequenceIn 连续但 clipId 不同
        self.assertEqual(out[2]['clipId'],'e')

    def test_real_ordered_export_keeps_original_ranges_inside_one_pass(self):
        helper=media_fixtures.SequenceTests()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);asset=helper.source(root,'source','blue');asset['originalRanges']=[dict(start=5,end=14)]
            doc=helper.document([asset],[(asset,0,20,1),(asset,0,20,1)])
            for c in doc['clips']:c['mode']='inherit'
            doc.update(identityScope='all',defaultModel='test-model')
            plan=p.compile_plan(doc);calls=[]
            def swap(source,output,**kwargs):
                calls.append(dict(kwargs['cut_segments'][0],keep=kwargs.get('keep_original_frames')))
                from MergeStudio.core.segment_export import encode_original
                encode_original(source,Path(output),kwargs['cut_segments'][0],'libx264',Fraction(10),100000,None)
            with patch('MergeStudio.core.sequence_export.run_segment_export',side_effect=swap):
                run_sequence_export(plan,root/'output.mp4')
            # 每个片段一趟换脸流水线，保护区间随行传入，不再切成多个子行
            self.assertEqual([(r['start'],r['end'],r['keep']) for r in calls],
                             [(0,19,[[5,14]]),(0,19,[[5,14]])])
            from MergeStudio.core.export_pipeline import probe_frame_count
            self.assertEqual(probe_frame_count(root/'output.mp4'),40)

    def test_export_with_protections_matches_source_frames_and_audio(self):
        """保留原画的合并导出逐机器对账：帧数、音画同步都在机器测试里，不用人工看。

        源素材声音是「前 0.5 秒静音、之后 880Hz」：成片里声音起点的位置必须和源一致，
        这比肉眼听更严格。保护区间 [5,14] 让导出走合并行路径。
        """
        from MergeStudio.core.export_pipeline import _FFMPEG, probe_frame_count
        run = media_fixtures.run
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source.mp4'
            run(_FFMPEG, '-v', 'error', '-y',
                '-f', 'lavfi', '-i', 'color=c=blue:size=96x64:rate=10:duration=2',
                '-f', 'lavfi', '-i', 'sine=frequency=880:sample_rate=48000:duration=1.5,adelay=500',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', str(source))
            asset = p.probe_asset(source)
            asset['originalRanges'] = [dict(start=5, end=14)]
            helper = media_fixtures.SequenceTests()
            doc = helper.document([asset], [(asset, 0, 20, 1)])
            doc['clips'][0]['mode'] = 'inherit'
            doc.update(identityScope='all', defaultModel='test-model')
            calls = []

            def swap(video_path, output_path, **kwargs):
                calls.append(kwargs.get('keep_original_frames'))
                from MergeStudio.core.segment_export import encode_original
                encode_original(video_path, Path(output_path), kwargs['cut_segments'][0],
                                'libx264', Fraction(10), 100000, None)

            with patch('MergeStudio.core.sequence_export.run_segment_export', side_effect=swap):
                run_sequence_export(p.compile_plan(doc), root / 'output.mp4')
            self.assertEqual(probe_frame_count(root / 'output.mp4'), 20)
            self.assertEqual(calls, [[[5, 14]]])       # 一趟导出，保护区间随行传入

            def pcm(path):
                raw = run(_FFMPEG, '-v', 'error', '-i', str(path), '-vn', '-ac', '1',
                          '-ar', '48000', '-f', 's16le', 'pipe:1')
                return np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768

            src, out = pcm(source), pcm(root / 'output.mp4')
            self.assertLess(abs(len(out) - len(src)), 1024)        # 时长一致（AAC 装帧允许差几百样本）
            # 立体声下混会把单声道内容衰减到 ~0.7 倍，阈值必须低于衰减后的峰值
            onset = lambda wave: int(np.argmax(np.abs(wave) > .03))
            self.assertLess(abs(onset(out) - onset(src)), 480)     # 声音起点偏差 ≤10 毫秒
            begin = min(onset(out), onset(src))
            self.assertLess(np.abs(out[begin:begin + 48000] - src[begin:begin + 48000]).mean(), .05)

    def test_large_probe_rate_decodes_every_encoded_frame(self):
        from MergeStudio.core.export_pipeline import _FFMPEG, _FFPROBE
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source.mp4'
            subprocess.run([_FFMPEG, '-v', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=96x64:rate=30:duration=5',
                            '-c:v', 'libx264', str(source)], check=True)
            asset = p.probe_asset(source)
            rate = '2147483641/71582788'
            asset['fps'] = rate
            doc = media_fixtures.SequenceTests().document([asset], [(asset, 0, 150, 1)])
            doc['settings']['fps'] = rate
            doc['clips'][0]['durationFrames'] = 150
            output = root / 'output.mp4'
            run_sequence_export(p.compile_plan(doc), output)
            probe = subprocess.check_output([_FFPROBE, '-v', 'error', '-count_frames',
                                             '-select_streams', 'v:0', '-show_entries',
                                             'stream=nb_read_frames,avg_frame_rate',
                                             '-of', 'json', str(output)])
            stream = json.loads(probe)['streams'][0]
            self.assertEqual(stream['nb_read_frames'], '150')
            self.assertEqual(stream['avg_frame_rate'], '30/1')


if __name__=='__main__':
    unittest.main()
