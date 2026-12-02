"""Real CPU media checks for multi-asset sequence order, audio and durable projects."""
import base64
import copy
import json
import subprocess
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import cv2
import numpy as np
from MergeStudio.core import project_document as p
from MergeStudio.core import export_pipeline as ep
from MergeStudio.core.sequence_export import run_sequence_export
from MergeStudio.core.sequence_preview import render_frame


def run(*args):
    result=subprocess.run(list(map(str,args)),capture_output=True,timeout=60)
    if result.returncode:
        raise AssertionError(result.stderr.decode(errors='replace')[-2500:])
    return result.stdout


class SequenceTests(unittest.TestCase):
    def source(self,root,name,color,rate='10',audio=True,size='96x64'):
        path=root/(name+'.mp4')
        command=[ep._FFMPEG,'-v','error','-y','-f','lavfi','-i',f'color=c={color}:size={size}:rate={rate}:duration=2']
        if audio:
            command+=['-f','lavfi','-i','sine=frequency=880:sample_rate=48000:duration=2','-c:a','aac']
        run(*command,'-c:v','libx264','-pix_fmt','yuv420p','-shortest',path)
        return p.probe_asset(path)

    def document(self,assets,rows):
        doc=p.new_document('Sequence test');doc['assets']=assets
        doc['settings']=dict(fps='10',width=96,height=64)
        doc['clips']=[dict(id=str(i),assetId=a['id'],name=a['name'],sourceIn=start,sourceOut=end,
                           durationFrames=p.rounded((end-start)*p.rate(doc['settings']['fps'])/p.rate(a['fps'])),
                           mode='original',volume=volume,muted=False,config={})
                      for i,(a,start,end,volume) in enumerate(rows)]
        return doc

    def test_ordered_repeat_mixed_rates_audio_and_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);red=self.source(root,'red','red');blue=self.source(root,'blue','blue',rate='20',audio=False,size='640x960')
            doc=self.document([red,blue],[(blue,20,40,1),(red,0,10,0),(red,10,20,1)])
            plan=p.compile_plan(doc)
            self.assertEqual([r['sequenceIn'] for r in plan['rows']],[0,10,20])
            output=root/'result.mp4';progress=[];run_sequence_export(plan,output,progress_callback=lambda stage,name,pct,message:progress.append(pct))
            self.assertEqual(progress,sorted(progress));self.assertEqual(progress[-1],1)
            cap=cv2.VideoCapture(str(output));frames=[]
            while True:
                ok,image=cap.read()
                if not ok:break
                frames.append(image)
            cap.release();self.assertEqual(len(frames),30)
            self.assertGreater(frames[0][32,48,0],200)
            self.assertGreater(frames[10][32,48,2],200)
            self.assertGreater(frames[29][32,48,2],200)
            audio=np.frombuffer(run(ep._FFMPEG,'-v','error','-i',output,'-vn','-ac','1','-ar','48000','-f','f32le','pipe:1'),dtype='<f4')
            self.assertLess(np.abs(audio[5000:43000]).mean(),.001)
            self.assertLess(np.abs(audio[53000:91000]).mean(),.001)
            self.assertGreater(np.abs(audio[101000:139000]).mean(),.03)
            try:
                image,meta=render_frame(doc,20)
                self.assertTrue(image.startswith('data:image/jpeg;base64,'));self.assertEqual(meta['sourceFrame'],10)
                project_image, _ = render_frame(doc, 0)
                source_image, source_meta = render_frame(doc, 0, source_geometry=True)
                self.assertTrue(source_meta['sourceGeometry'])
                def decode_jpeg(url):
                    return cv2.imdecode(np.frombuffer(base64.b64decode(url.split(',', 1)[1]), np.uint8), cv2.IMREAD_COLOR)
                self.assertEqual(decode_jpeg(project_image).shape[:2], (64, 96))
                source_pixels = decode_jpeg(source_image)
                self.assertEqual(source_pixels.shape[:2], (960, 640))
                from MergeStudio.api.routes_preview import get_frame
                original = get_frame(source_meta['sourceFrame'], path=blue['path'])
                self.assertEqual(base64.b64decode(source_image.split(',', 1)[1]), original.body)
                self.assertGreater(source_pixels[0, 0, 0], 200)  # no project letterbox

            finally:
                from MergeStudio.core.sequence_preview import reset_caches
                reset_caches()

    def test_timeline_strip_route_decodes_only_the_requested_clip_tile(self):
        from fastapi.testclient import TestClient
        from MergeStudio.api.server import create_app
        from MergeStudio.core import thumbnails

        with tempfile.TemporaryDirectory() as tmp:
            asset = self.source(Path(tmp), 'strip', 'blue', audio=False)
            params = dict(video=asset['path'], cells=8, height=54, start=4, end=19,
                          samples=8, offset=6, cell_width=27, fingerprint=asset['fingerprint'])
            try:
                with TestClient(create_app()) as client, patch.object(thumbnails, '_read', wraps=thumbnails._read) as read:
                    response = client.get('/api/sequence/strip', params=params)
                    self.assertEqual(response.status_code, 200, response.text[:100])
                    self.assertEqual(response.headers['content-type'], 'image/jpeg')
                    image = cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR)
                    self.assertEqual(image.shape[:2], (54, 54))
                    self.assertEqual([call.args[-1] for call in read.call_args_list], [16, 18])
                    self.assertEqual(client.get('/api/sequence/strip', params=params).content, response.content)
                    self.assertEqual(read.call_count, 2)
                    self.assertEqual(client.get('/api/sequence/strip', params=dict(params, offset=8)).status_code, 400)
                    self.assertEqual(client.get('/api/sequence/strip', params=dict(params, fingerprint='old')).status_code, 409)
            finally:
                thumbnails.release(asset['path'])

    def test_fractional_frame_rate_exact_output_and_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);asset=self.source(root,'fractional','green',rate='30000/1001')
            doc=self.document([asset],[(asset,0,20,1),(asset,20,40,1)])
            doc['settings']['fps']='30000/1001'
            for clip in doc['clips']:clip['durationFrames']=20
            output=root/'result.mp4';run_sequence_export(p.compile_plan(doc),output)
            self.assertEqual(ep.probe_frame_count(output),40)
            event=threading.Event();event.set()
            before=output.read_bytes()
            with self.assertRaises(ep.StopRequested):run_sequence_export(p.compile_plan(doc),output,stop_event=event)
            self.assertEqual(output.read_bytes(),before)

    def test_atomic_revision_save_preserves_concurrent_edits_and_empty_project(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(p,'STORE',Path(tmp)):
            doc=p.new_document();saved=p.save(doc,0);self.assertEqual(saved['revision'],1)
            with self.assertRaises(p.RevisionConflict):p.save(doc,0)
            self.assertEqual(json.loads(p.project_path(doc['id']).read_text('utf-8'))['revision'],1)
            saved['name']='Edit';self.assertEqual(p.save(saved,1)['revision'],2)
            self.assertFalse(list(Path(tmp).glob('.saving-*')))

    def test_changed_source_bounds_and_missing_identity_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);asset=self.source(root,'a','red');doc=self.document([asset],[(asset,0,10,1)])
            bad=copy.deepcopy(doc);bad['clips'][0]['sourceOut']=21
            with self.assertRaises(ValueError):p.compile_plan(bad)
            bad=copy.deepcopy(doc);bad['clips'][0]['mode']='swap'
            with self.assertRaisesRegex(ValueError,'人物参考'):p.compile_plan(bad)
            Path(asset['path']).touch()
            with self.assertRaisesRegex(ValueError,'素材已更改'):p.compile_plan(doc)

    def test_resampling_split_preserves_every_numbered_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'numbered.mp4'
            images=np.zeros((24,64,96,3),np.uint8)
            for f in range(24):
                for bit in range(6):images[f,:,bit*16:(bit+1)*16]=220 if f&(1<<bit) else 32
            result=subprocess.run([ep._FFMPEG,'-v','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','96x64','-r','24','-i','pipe:0','-c:v','libx264',str(source)],input=images.tobytes(),capture_output=True)
            self.assertEqual(result.returncode,0)
            asset=p.probe_asset(source)
            doc=self.document([asset],[(asset,0,5,1),(asset,4,24,1)])
            doc['settings']['fps']='30';doc['clips'][0]['durationFrames']=6
            doc['clips'][1].update(durationFrames=24,sourcePhase='4/5')
            output=root/'split.mp4';run_sequence_export(p.compile_plan(doc),output)
            raw=np.frombuffer(run(ep._FFMPEG,'-v','error','-i',output,'-pix_fmt','rgb24','-f','rawvideo','pipe:1'),np.uint8).reshape(-1,64,96,3)
            numbers=[sum(1<<b for b in range(6) if image[8:56,b*16+4:b*16+12].mean()>128) for image in raw]
            self.assertEqual(numbers,[i*24//30 for i in range(30)])

    def test_appearance_change_is_reviewable_and_does_not_create_people_or_cuts(self):
        from MergeStudio.core.project_analysis import scan_video
        from MergeStudio.core.detector.factory import DetectorFactory,LandmarkFactory
        class Detector:
            def extract(self,*args,**kwargs):return [[[10,10,50,50,.9]]]
        calls=[]
        def embedding(_):
            calls.append(1)
            return np.float32([1,0] if len(calls)==1 else [0,1])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);asset=self.source(root,'faces','gray')
            with patch.object(DetectorFactory,'create',return_value=Detector()),patch.object(LandmarkFactory,'create',return_value=object()),patch('MergeStudio.core.detector.pipeline.align_from_rect',return_value=[dict(landmarks=np.zeros((68,2)),alignment_quality={'ok':True})]),patch('MergeStudio.core.face_embedder.compute_embedding',side_effect=embedding),patch.object(ep,'_identity_crop',return_value=np.zeros((112,112,3),np.uint8)):
                result=scan_video(asset['path'],threading.Event(),lambda *_:None)
            self.assertEqual(len(result['tracks']),2)
            self.assertTrue(all(row['count']==1 and row['rawCount']==1 and row['status']=='identity_pending' for row in result['ranges']))
            self.assertNotIn('people',result)
            self.assertTrue(all('personId' not in track for track in result['tracks']))

    def test_project_api_conflict_and_legacy_entry(self):
        from fastapi.testclient import TestClient
        from MergeStudio.api.server import create_app
        with tempfile.TemporaryDirectory() as tmp,patch.object(p,'STORE',Path(tmp)),TestClient(create_app()) as client:
            document=p.new_document('API test')
            path='/api/projects/'+document['id']
            first=client.put(path,json=dict(document=document,baseRevision=0))
            self.assertEqual(first.status_code,200)
            self.assertEqual(client.put(path,json=dict(document=document,baseRevision=0)).status_code,409)
            self.assertEqual(client.get(path).json()['document']['revision'],1)
            validated=client.post('/api/projects/validate',json=dict(document=document))
            self.assertEqual(validated.status_code,200);self.assertEqual(validated.json()['changedAssets'],[])
            self.assertEqual(client.get(path).json()['document']['revision'],1,'validation must not save or replace a disk project')
            self.assertIn('js/cut-sequence.js',client.get('/').text)
            retired=client.get('/editor.html',follow_redirects=False)
            self.assertEqual(retired.status_code,307)
            self.assertEqual(retired.headers['location'],'/')
            self.assertIn('js/app.js',client.get('/editor.html').text)
            self.assertNotIn('js/project-editor.js',client.get('/editor.html').text)
            self.assertIn('js/app.js',client.get('/index.html').text)
            self.assertEqual(client.post('/api/sequence/assets',json={'path':'missing.mp4'}).status_code,400)

    def test_ignored_observations_survive_compilation_and_both_database_origins(self):
        import sqlite3
        from MergeStudio.core.sequence_identity import apply_exclusions, excluded
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);asset=self.source(root,'ignored','gray');doc=self.document([asset],[(asset,0,10,1)])
            asset['analysis']={'tracks':[dict(id='t',observations=[dict(frame=3,rect=[10,10,40,40]),dict(frame=15,rect=[10,10,40,40])])]}
            asset['assignments']={'t':'ignore'}
            masks=p.compile_plan(doc)['rows'][0]['identity_exclusions']
            self.assertEqual(set(masks),{'3'})
            self.assertTrue(excluded(3,[11,11,39,39],masks));self.assertFalse(excluded(3,[60,10,90,40],masks))
            for zero_based in (False,True):
                database=root/('faces'+str(zero_based)+'.db');ep._init_db(database).close()
                frame=3 if zero_based else 4
                with closing(sqlite3.connect(database)) as conn, conn:
                    for i,rect in enumerate(([10,10,40,40],[60,10,90,40])):
                        conn.execute('INSERT INTO face_data(frame_idx,face_idx,face_rect,model,face_id) VALUES(?,?,?,?,?)',(frame,i,json.dumps(rect),'model','person'))
                apply_exclusions(database,masks,zero_based)
                with closing(sqlite3.connect(database)) as conn:
                    self.assertEqual(conn.execute('SELECT model FROM face_data ORDER BY face_idx').fetchall(),[('',),('model',)])
                    evidence=json.loads(conn.execute('SELECT payload FROM identity_evidence').fetchone()[0])
                    self.assertEqual(evidence['status'],'manual_ignored')

    def test_waveform_retains_audible_high_frequency_peaks(self):
        from MergeStudio.api.routes_sequence import waveform
        with tempfile.TemporaryDirectory() as tmp:
            asset=self.source(Path(tmp),'tone','black')
            result=waveform(asset['path'])
            self.assertTrue(result['hasAudio']);self.assertLessEqual(len(result['peaks']),1800)
            self.assertGreater(max(result['peaks']),.05)

if __name__=='__main__':unittest.main()
