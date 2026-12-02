from io import BytesIO
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from MergeStudio.api import media_library as lib


class MediaLibraryTests(unittest.TestCase):
    def test_directory_settings_preserve_existing_ids_and_reject_stale_edits(self):
        from MergeStudio.core import library_directories as dirs
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            models = root / 'models'
            models.mkdir()
            source = models / 'fixture.dfm'
            source.write_bytes(b'model')
            app = FastAPI()
            app.include_router(lib.router, prefix='/api')
            with patch.object(dirs, 'SETTINGS', root / 'settings.json'), patch.object(lib, 'MODEL_ROOTS', [models]):
                with TestClient(app, base_url='http://127.0.0.1') as client:
                    model = client.get('/api/library/models').json()['models'][0]
                    uri = '/api/library/directories/models'
                    data = {'revision':0, 'rows':[{'path':str(models), 'enabled':False}]}
                    self.assertEqual(client.put(uri, json=data).json()['models'][0]['status'], 'off')
                    self.assertEqual(client.get('/api/library/models').json()['models'], [])
                    self.assertEqual(lib.resolve_model(model['id']), source)
                    self.assertEqual(client.put(uri, json=data).status_code, 409)
                    self.assertTrue(source.is_file())

    def test_cache_confirmation_endpoint_clears_only_the_selected_rebuildable_data(self):
        from MergeStudio.api import routes_preview
        from MergeStudio.core import thumbnails
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / 'no-face-scans').mkdir()
            keep = cache / 'no-face-scans' / 'result.json'
            keep.write_text('{}')
            preview = cache / 'preview_fixture.jpg'
            preview.write_bytes(b'image')
            app = FastAPI()
            app.include_router(lib.router, prefix='/api')
            with patch.object(routes_preview, '_cache_dir', cache), patch.object(thumbnails, 'CACHE', {'strip':(b'jpg','image/jpeg')}):
                with TestClient(app, base_url='http://127.0.0.1') as client:
                    status = client.get('/api/library/cache').json()
                    self.assertEqual(status['preview']['diskBytes'], 5)
                    self.assertTrue(preview.is_file())
                    response = client.post('/api/library/cache/clear', json={'kinds':['preview']})
                    self.assertEqual(response.json()['remaining']['thumbnail']['memoryBytes'], 3)
                    self.assertFalse(preview.exists())
                    self.assertTrue(keep.is_file())

    def test_load_uses_exact_catalogue_identity_without_loading_weights(self):
        from MergeStudio.api import routes_project as project, routes_preview as preview
        from MergeStudio.api.schemas import ModelLoadRequest
        with tempfile.TemporaryDirectory() as tmp:
            selected=Path(tmp)/'name.dfm';selected.write_bytes(b'fixture')
            with patch.object(lib,'resolve_model',return_value=selected),patch.object(project,'set_current_model') as load,patch.object(preview,'_current_predictor',object()):
                result=project.load_model(ModelLoadRequest(name='exact-catalogue-id'))
                load.assert_called_once_with(str(selected.resolve()))
                self.assertTrue(result['predictor_ready'])

    def test_catalogue_duplicate_names_are_distinct_and_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);a=root/'DFM';b=root/'Shenbian';a.mkdir();b.mkdir()
            (a/'同名.dfm').write_bytes(b'a');(b/'同名.dfm').write_bytes(b'b')
            (b/'ignore.pth').write_bytes(b'c')
            rows=lib.catalogue([a,b,a])
            self.assertEqual(len(rows),2)
            self.assertNotEqual(rows[0]['id'],rows[1]['id'])
            self.assertNotEqual(rows[0]['label'],rows[1]['label'])
            with patch.object(lib,'catalogue',return_value=rows):
                self.assertEqual(lib.resolve_model(rows[1]['id']),Path(rows[1]['path']))

    def test_model_face_is_persisted_by_catalogue_id_and_parameters_are_read_without_loading(self):
        from onnx import helper, TensorProto
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            graph = helper.make_graph([], 'model', [
                helper.make_tensor_value_info('in_face:0', TensorProto.FLOAT, ['batch', 256, 384, 3]),
            ], [], [helper.make_tensor(name, TensorProto.FLOAT, [1], [0]) for name in ('inter_AB/weights', 'inter_B/weights')])
            dfm = helper.make_model(graph)
            helper.set_model_props(dfm, {'architecture': 'SAEHD df-ud'})
            (root/'fixture.dfm').write_bytes(dfm.SerializeToString())
            other = root/'structural.dfm'
            other.write_bytes(helper.make_model(graph).SerializeToString())
            self.assertEqual(lib.model_parameters(other)['architecture'], 'LIAE 系列')
            rows = lib.catalogue([root])
            image = BytesIO()
            Image.new('RGB', (800, 600), color='blue').save(image, 'PNG')
            app = FastAPI()
            app.include_router(lib.router, prefix='/api')
            with patch.object(lib, 'catalogue', return_value=rows), patch.object(lib, 'MODEL_FACES', root/'faces'):
                with TestClient(app, base_url='http://127.0.0.1') as client:
                    model = client.get('/api/library/models').json()['models'][0]
                    uri = '/api/library/models/' + model['id']
                    self.assertIsNone(model['faceRevision'])
                    self.assertEqual(client.get(uri+'/parameters').json(),
                                     {'resolution': [384, 256], 'architecture': 'SAEHD df-ud'})
                    group = client.get('/api/library/model-groups').json()['parameters']
                    self.assertEqual(group[model['id']]['resolution'], [384, 256])
                    self.assertFalse(model['favorite'])
                    self.assertTrue(client.put(uri+'/favorite', json={'favorite': True}).json()['favorite'])
                    self.assertEqual(client.get(uri+'/face').status_code, 404)
                    self.assertEqual(client.put(uri+'/face', content=image.getvalue(),
                                                headers={'Origin': 'https://example.com'}).status_code, 403)
                    revision = client.put(uri+'/face', content=image.getvalue()).json()['faceRevision']
                    self.assertEqual(client.get('/api/library/models?rescan=true').json()['models'][0]['faceRevision'], revision)
                    self.assertEqual(client.put(uri+'/face', content=b'not an image').status_code, 400)
                    self.assertEqual(client.put('/api/library/models/'+'f'*20+'/face', content=image.getvalue()).status_code, 404)
                with TestClient(app, base_url='http://127.0.0.1') as client:
                    self.assertTrue(client.get('/api/library/models').json()['models'][0]['favorite'])
                    self.assertFalse(client.put(uri+'/favorite', json={'favorite': False}).json()['favorite'])
                    self.assertFalse(client.get('/api/library/models').json()['models'][0]['favorite'])
                    cover = client.get(uri+'/face')
                    self.assertEqual(cover.headers['content-type'], 'image/jpeg')
                    with Image.open(BytesIO(cover.content)) as thumbnail:
                        self.assertEqual(thumbnail.size, (640, 480))

    def test_real_video_stream_import_and_invalid_upload_cleanup(self):
        import cv2
        import numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'sample.avi'
            writer=cv2.VideoWriter(str(source),cv2.VideoWriter_fourcc(*'MJPG'),5,(32,32))
            for _ in range(3):writer.write(np.full((32,32,3),100,dtype=np.uint8))
            writer.release()
            app=FastAPI();app.include_router(lib.router,prefix='/api')
            with patch.object(lib,'IMPORTS',root/'imports'),TestClient(app,base_url='http://127.0.0.1') as client:
                response=client.post('/api/videos/import?name=sample.avi',content=source.read_bytes())
                self.assertEqual(response.status_code,200,response.text)
                target=Path(response.json()['path']);self.assertTrue(target.is_file());self.assertTrue(source.is_file())
                self.assertEqual(client.get('/api/library/videos').json()['videos'][0]['name'],'sample.avi')
                response=client.post('/api/videos/import?name=bad.mp4',content=b'invalid')
                self.assertEqual(response.status_code,400)
                self.assertFalse(list((root/'imports').glob('*.part')))
                self.assertEqual(client.post('/api/videos/import?name=x.exe',content=b'bad').status_code,400)
                self.assertEqual(client.post('/api/videos/import?name=x.avi',content=b'bad',headers={'Origin':'https://example.com'}).status_code,403)
                self.assertEqual(client.get('/api/library/models',headers={'Origin':'https://example.com'}).status_code,403)

    def test_clipboard_style_paths_are_normalized(self):
        """剪贴板里可能是带引号的、正斜杠的、file:/// 的，甚至夹着提示符的多行。"""
        cases={
            '"E:\\Archive\\a b.mkv"':'E:\\Archive\\a b.mkv',
            '“C:\\带 引号\\x.mp4”':'C:\\带 引号\\x.mp4',
            'D:/clips/y.mp4':'D:\\clips\\y.mp4',
            '  C:\\a\\b.mp4  ':'C:\\a\\b.mp4',
            'C:\\a\\b.mp4\n':'C:\\a\\b.mp4',
            'file:///C:/Users/<用户名>/Videos/%E6%B5%8B.mp4':'C:\\Users\\<用户名>\\Videos\\测.mp4',
        }
        for raw,expected in cases.items():
            self.assertEqual(lib.normalize_path(raw),expected,raw)

    def test_open_by_path_accepts_a_directory_as_browse_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'clips').mkdir()
            app=FastAPI();app.include_router(lib.router,prefix='/api')
            with TestClient(app,base_url='http://127.0.0.1') as client:
                data=client.post('/api/videos/open',json={'path':'"%s"'%root}).json()
                self.assertEqual(data['status'],'dir')
                self.assertEqual(Path(data['path']),root)
                self.assertEqual(client.post('/api/videos/open',json={'path':'   '}).status_code,400)

    def test_abandoned_part_files_are_swept_but_fresh_ones_kept(self):
        """半开连接留下的 .part 会一直占着句柄和 GB 级空间：只清一小时内没动过的。"""
        import os, time
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);imports=root/'imports';imports.mkdir()
            stale=imports/'aaaa_stale.mp4.part';stale.write_bytes(b'x'*10)
            fresh=imports/'bbbb_fresh.mp4.part';fresh.write_bytes(b'x'*10)
            keep=imports/'keep.mp4';keep.write_bytes(b'x')
            old=time.time()-lib.ORPHAN_SECONDS-60
            os.utime(stale,(old,old))
            with patch.object(lib,'IMPORTS',imports):
                self.assertEqual(lib.sweep_orphans(),1)
                self.assertFalse(stale.exists())
                self.assertTrue(fresh.exists())
                self.assertTrue(keep.exists())

    def test_open_by_path_references_the_file_without_copying(self):
        """本机上传没必要走一遍 HTTP：后端直接读原文件，磁盘上不留第二份。"""
        import cv2, numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);imports=root/'imports';imports.mkdir();source=root/'原件.mp4'
            writer=cv2.VideoWriter(str(source),cv2.VideoWriter_fourcc(*'MJPG'),5,(32,32))
            for _ in range(3):writer.write(np.full((32,32,3),120,dtype=np.uint8))
            writer.release()
            before=set(imports.iterdir())
            app=FastAPI();app.include_router(lib.router,prefix='/api')
            with patch.object(lib,'IMPORTS',imports),patch.object(lib,'EXTERNAL',imports/'.external.json'),\
                 TestClient(app,base_url='http://127.0.0.1') as client:
                response=client.post('/api/videos/open',json={'path':str(source)})
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(Path(response.json()['path']),source)
                # 没复制：导入目录里只多了一个记录文件
                self.assertEqual(set(imports.iterdir())-before,{imports/'.external.json'})
                listed=client.get('/api/library/videos').json()['videos']
                self.assertTrue(any(row.get('external') and Path(row['path'])==source for row in listed))
                # 文件被移走就不再列出
                source.unlink()
                self.assertFalse(any(row.get('external') for row in client.get('/api/library/videos').json()['videos']))

    def test_browse_lists_dirs_and_videos_and_refuses_missing_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'子目录').mkdir();(root/'clips').mkdir()
            (root/'b.mp4').write_bytes(b'x');(root/'a.avi').write_bytes(b'x');(root/'note.txt').write_text('x')
            app=FastAPI();app.include_router(lib.router,prefix='/api')
            with TestClient(app,base_url='http://127.0.0.1') as client:
                data=client.get('/api/browse',params={'path':str(root)}).json()
                self.assertEqual([row['name'] for row in data['dirs']],['clips','子目录'])
                self.assertEqual([row['name'] for row in data['videos']],['a.avi','b.mp4'])
                self.assertEqual(data['parent'],str(root.parent))
                self.assertEqual(client.get('/api/browse',params={'path':str(root/'missing')}).status_code,400)
                self.assertEqual(client.post('/api/videos/open',json={'path':str(root/'missing.mp4')}).status_code,400)
                self.assertEqual(client.post('/api/videos/open',json={'path':str(root/'note.txt')}).status_code,400)
                # 跨源写入依然拒绝
                self.assertEqual(client.post('/api/videos/open',json={'path':str(root/'b.mp4')},
                                             headers={'Origin':'https://example.com'}).status_code,403)


if __name__=='__main__':unittest.main()
