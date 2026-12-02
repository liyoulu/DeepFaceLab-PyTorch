import ast
import base64
import json
from pathlib import Path
import queue
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import urlparse, parse_qs

import numpy as np

from WebUI.preview_pipeline import cache_update, publish_preview
from WebUI.preview_store import PreviewTrash
from WebUI.monitor_server import make_server, MonitorState

ROOT = Path(__file__).resolve().parents[2]


class PreviewFlowTests(unittest.TestCase):
    def test_preview_message_never_wipes_the_loss_history(self):
        """曲线历史不进预览 payload；缺字段时必须原样留着，不能被空列表盖掉。"""
        self.assertEqual(cache_update({'iter': 42}), {'iter': 42})
        self.assertEqual(cache_update({'iter': 42, 'loss_history': []}), {'iter': 42},
                         'an absent or empty history must not clear the cached curve')
        self.assertEqual(cache_update({}), {'iter': 0})
        # 旧子进程仍会带一份：沿用即可（向后兼容），不要因为它而丢点
        history = [[0.3, 0.4]]
        self.assertEqual(cache_update({'iter': 7, 'loss_history': history}),
                         {'iter': 7, 'loss_history': history})

    def test_preview_payload_passes_the_history_by_reference_not_a_copy(self):
        """回归：预览 payload 必须还带 loss_history（控制台预览的 loss 条要画），
        但不能是每次预览都整份 .copy()（414 万行 = 31.6MB 分配 + 28ms 引用计数搬运）。"""
        source = (ROOT/'mainscripts/Trainer.py').read_text(encoding='utf-8')
        self.assertNotIn('get_loss_history().copy()', source,
                         'preview payload must not snapshot the whole loss history')
        tree = ast.parse(source)
        payloads = [node.value for node in ast.walk(tree)
                    if isinstance(node, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == 'payload' for t in node.targets)
                    and isinstance(node.value, ast.Dict)]
        self.assertTrue(payloads, 'trainerThread builds a preview payload')
        values = [
            value
            for literal in payloads
            for key, value in zip(literal.keys, literal.values)
            if isinstance(key, ast.Constant) and key.value == 'loss_history'
        ]
        self.assertTrue(values, 'loss_history must stay for the loss strip')
        for value in values:
            self.assertFalse(any(isinstance(node, ast.Attribute) and node.attr == 'copy'
                                 for node in ast.walk(value)),
                             'pass the list itself; slicing on the consumer side is enough')
        # 两处 op == 'show'（no_preview 分支 + 主循环）都必须走 cache_update
        updates = [node for node in ast.walk(tree)
                   if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                   and node.func.attr == 'update_cache']
        guarded = [call for call in updates
                   if any(isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name)
                          and arg.func.id == 'cache_update' for arg in call.args)]
        self.assertGreaterEqual(len(guarded), 2,
                                'both op == show handlers must update the cache through cache_update()')

    def test_embedded_request_route_and_four_batch_cache_without_model_imports(self):
        tree = ast.parse((ROOT/'WebUI/page_trainer.py').read_text(encoding='utf-8'))
        names = {'queue_preview_request', 'take_preview_request', 'update_cache', '_push_preview'}
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        handler = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == 'do_GET')
        scope = dict(urlparse=urlparse, parse_qs=parse_qs, json=json, base64=base64, os=__import__('os'),
                     _preview_request=None, _preview_request_lock=threading.Lock(),
                     _preview_requested=threading.Event(), _mem_cache={}, _mem_cache_lock=threading.Lock(),
                     _preview_paths=set(), _preview_paths_lock=threading.Lock(), _preview_batches_cache=[], _broadcast=Mock())
        exec(compile(ast.fix_missing_locations(ast.Module(body=functions+[handler], type_ignores=[])), '<embedded-http>', 'exec'), scope)
        request = Mock(path='/request-preview?batches=4&request_id=real-route')
        scope['do_GET'](request)
        request._send_json.assert_called_once_with({'ok':True,'request_id':'real-route','batches':4})
        self.assertEqual(scope['take_preview_request'](), {'request_id':'real-route','batches':4})
        for index in range(5):
            scope['update_cache']({'previews':{'view':b'jpeg'},'preview_labels':{'src_fnames':[f'src{index}']},
                                   'preview_meta':{'request_id':'real-route','batch_id':f'route:{index}'}})
        self.assertEqual([batch['batch_id'] for batch in scope['_preview_batches_cache']],['route:1','route:2','route:3','route:4'])
        self.assertEqual(scope['_preview_batches_cache'][0]['labels']['src_fnames'], ['src1'])
        self.assertEqual(scope['_broadcast'].call_count,5)

    def test_four_generated_batches_keep_their_own_filenames_and_complete(self):
        tree = ast.parse((ROOT/'mainscripts/Trainer.py').read_text(encoding='utf-8'))
        sender = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == 'send_preview')
        branch = next(node for node in ast.walk(tree) if isinstance(node, ast.If)
                      and isinstance(node.test, ast.Compare) and isinstance(node.test.left, ast.Name)
                      and node.test.left.id == 'op' and any(isinstance(c, ast.Constant) and c.value == 'preview' for c in node.test.comparators))
        class Model:
            last_filenames = [['src0.jpg'], ['dst0.jpg']]
            preview_filenames = [['WRONG-SRC.jpg'], ['WRONG-DST.jpg']]
            loss_history = []
            value = 0
            def get_previews(self): return [('原图预览', np.full((8, 10, 3), self.value / 10))]
            def get_iter(self): return 100
            def get_loss_history(self): return []
            def generate_next_samples(self):
                self.value += 1
                self.last_filenames = [[f'src{self.value}.jpg'], [f'dst{self.value}.jpg']]
        messages = queue.Queue()
        scope = dict(model=Model(), debug=False, e=threading.Event(), c2s=messages,
                     input={'request': {'request_id': 'test-request', 'batches': 4}}, is_reached_goal=False, io=Mock())
        exec(compile(ast.fix_missing_locations(ast.Module(body=[sender]+branch.body, type_ignores=[])), '<preview-flow>', 'exec'), scope)
        previews = [messages.get_nowait() for _ in range(4)]
        completion = messages.get_nowait()
        self.assertEqual(completion['received'], 4)
        self.assertIsNone(completion['error'])
        captured = []
        webui = Mock(update_cache=captured.append)
        for index, message in enumerate(previews):
            self.assertEqual(message['src_filenames'], [f'src{index}.jpg'])
            self.assertEqual(message['batch_id'], f'test-request:{index}')
            publish_preview(message, webui)
        self.assertEqual(len(captured), 4)
        self.assertEqual(len({item['previews']['原图预览'] for item in captured}), 4)
        self.assertEqual(captured[3]['preview_labels']['dst_fnames'], ['dst3.jpg'])
        # Both GUI and --no-preview paths invoke the same publisher for every tagged batch.
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == 'publish_preview']
        self.assertEqual(len(calls), 2)


class TrashTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=ROOT/'tmp')
        self.root = Path(self.temporary.name)
        self.src, self.dst = self.root/'src', self.root/'dst'
        self.src.mkdir(); self.dst.mkdir()
        self.a, self.b = self.src/'同名.jpg', self.dst/'同名.jpg'
        self.a.write_bytes(b'SRC'); self.b.write_bytes(b'DST')
        self.journal = self.root/'undo.json'
        self.store = PreviewTrash([self.src, self.dst], self.journal)

    def tearDown(self): self.temporary.cleanup()

    def test_training_worker_resamples_a_trashed_file_and_reuses_it_after_undo(self):
        import os, time, traceback
        tree = ast.parse((ROOT/'samplelib/SampleGeneratorFace.py').read_text(encoding='utf-8'))
        worker = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == 'batch_func')
        def process(samples, *args, **kwargs):
            if not Path(samples[0].filename).is_file(): raise FileNotFoundError(samples[0].filename)
            return ([np.array([1])],)
        scope = dict(np=np,os=os,time=time,traceback=traceback,SampleProcessor=SimpleNamespace(process=process))
        exec(compile(ast.fix_missing_locations(ast.Module(body=[worker],type_ignores=[])), '<worker>', 'exec'), scope)
        samples = [SimpleNamespace(filename=str(path),_filename_offset_size=None) for path in (self.a,self.b)]
        generator = SimpleNamespace(batch_size=1,sample_process_options=None,output_sample_types=[],debug=False)
        moved = self.store.trash([str(self.a)],[str(self.a)])
        host = Mock(); host.multi_get.side_effect=[[0],[1]]
        _, filenames = next(scope['batch_func'](generator,(samples,host,None,None)))
        self.assertEqual(filenames,[str(self.b)])
        self.store.undo(moved['undo_id'])
        host.multi_get.side_effect=[[0]]
        _, filenames = next(scope['batch_func'](generator,(samples,host,None,None)))
        self.assertEqual(filenames,[str(self.a)])

    def test_move_restart_and_undo_preserve_original_bytes(self):
        paths = [str(self.a), str(self.b)]
        result = self.store.trash(paths, paths)
        self.assertEqual(result['moved'], 2)
        self.assertFalse(self.a.exists()); self.assertFalse(self.b.exists())
        restarted = PreviewTrash([self.src, self.dst], self.journal)
        undone = restarted.undo(restarted.status()['undo_id'])
        self.assertEqual(undone['restored'], 2)
        self.assertEqual(self.a.read_bytes(), b'SRC'); self.assertEqual(self.b.read_bytes(), b'DST')
        self.assertIsNone(undone['undo_id'])

    def test_partial_success_missing_outside_and_unselected_files(self):
        outside = self.root/'private.jpg'; outside.write_bytes(b'private')
        missing = self.src/'missing.jpg'
        result = self.store.trash([str(self.a), str(missing), str(outside), str(self.b)], [str(self.a), str(missing), str(outside)])
        self.assertEqual(result['moved_paths'], [str(self.a)])
        self.assertEqual(len(result['errors']), 3)
        self.assertTrue(outside.exists()); self.assertTrue(self.b.exists())

    def test_same_name_trash_and_undo_conflict_never_overwrite(self):
        paths = [str(self.a)]
        first = self.store.trash(paths, paths)
        self.a.write_bytes(b'new file')
        result = self.store.undo(first['undo_id'])
        self.assertEqual(result['restored'], 0)
        self.assertTrue(result['errors'])
        self.assertEqual(self.a.read_bytes(), b'new file')
        second = self.store.trash(paths, paths)
        self.assertNotEqual(first['undo_id'], second['undo_id'])
        self.store.undo(second['undo_id'])
        self.assertEqual(self.a.read_bytes(), b'new file')

    def test_only_most_recent_operation_can_be_undone(self):
        first = self.store.trash([str(self.a)], [str(self.a)])
        second = self.store.trash([str(self.b)], [str(self.b)])
        with self.assertRaises(ValueError): self.store.undo(first['undo_id'])
        self.store.undo(second['undo_id']); self.store.undo(first['undo_id'])
        self.assertTrue(self.a.exists()); self.assertTrue(self.b.exists())

    def test_undo_survives_trainer_exit_without_starting_another_training(self):
        state = MonitorState(upstream='http://127.0.0.1:6789')
        state.trash_store = self.store
        result = self.store.trash([str(self.a)], [str(self.a)])
        with patch('WebUI.monitor_server.find_training_process', return_value=None):
            self.assertIs(state.sample_trash(), self.store)
            restored = state.sample_trash().undo(result['undo_id'])
        self.assertEqual(restored['restored'], 1)

    def test_http_batch_binding_delete_and_undo(self):
        server = make_server(0, upstream='http://127.0.0.1:1')
        server.state.sample_trash = lambda: self.store
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_port}'
        def post(path, data):
            with urlopen(Request(base+path, data=json.dumps(data).encode(), headers={'Content-Type':'application/json'})) as response:
                return json.load(response)
        try:
            cache = {'batches':[{'batch_id':'batch-B', 'labels':{'src_fnames':[str(self.a)], 'dst_fnames':[str(self.b)]}}]}
            with patch('WebUI.monitor_server.fetch_json', return_value=cache):
                with self.assertRaises(HTTPError): post('/api/preview/trash', {'batch_id':'batch-A','paths':[str(self.a)]})
                result = post('/api/preview/trash', {'batch_id':'batch-B','paths':[str(self.b)]})
                self.assertEqual(result['moved_paths'], [str(self.b)])
                self.assertTrue(self.a.exists()); self.assertFalse(self.b.exists())
                result = post('/api/preview/undo', {'undo_id':result['undo_id']})
                self.assertEqual(result['restored_paths'], [str(self.b)])
                self.assertEqual(self.b.read_bytes(), b'DST')
                request = Request(base+'/api/preview/trash',data=b'{}',headers={'Origin':'https://untrusted.example'})
                with self.assertRaises(HTTPError) as error: urlopen(request)
                self.assertEqual(error.exception.code, 403)
        finally:
            server.shutdown(); server.server_close()
