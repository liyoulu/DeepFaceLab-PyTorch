"""Regression: export start preloads the named model after an idle restart."""
import inspect
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import HTTPException
from MergeStudio.api.routes_export import ExportStartRequest, _ensure_required_models
from MergeStudio.core.model_loader import model_loader


def _drive(coro):
    """Drive this small coroutine without creating an asyncio socketpair."""
    try:
        value = coro.send(None)
    except StopIteration as stop:
        return stop.value
    while True:
        if inspect.iscoroutine(value):
            try:
                value = value.send(None)
            except StopIteration as stop:
                value = stop.value
        try:
            coro.send(None)
        except StopIteration as stop:
            return stop.value


class ExportModelPreloadTests(unittest.TestCase):
    def setUp(self):
        self._sessions = dict(model_loader._sessions)
        model_loader._sessions.clear()

    def tearDown(self):
        model_loader._sessions.clear()
        model_loader._sessions.update(self._sessions)

    def test_named_default_model_is_loaded_before_export(self):
        calls = []

        async def fake_load(req):
            calls.append(req.name)
            model_loader._sessions[r'F:\models\身份C.dfm'] = object()
            return {'status': 'loaded', 'predictor_ready': True}

        project_module = types.ModuleType('MergeStudio.api.routes_project')
        project_module.load_model = fake_load
        schema_module = types.ModuleType('MergeStudio.api.schemas')
        class ModelLoadRequest:
            def __init__(self, name):
                self.name = name
        schema_module.ModelLoadRequest = ModelLoadRequest

        req = ExportStartRequest(video_path='x.mp4', default_model='身份C',
                                 cut_segments=[{'start': 0, 'end': 9}])
        with patch.dict(sys.modules, {
            'MergeStudio.api.routes_project': project_module,
            'MergeStudio.api.schemas': schema_module,
        }):
            with patch('MergeStudio.api.media_library.catalogue', return_value=[]):
                _drive(_ensure_required_models(req))
        self.assertEqual(calls, ['身份C'])
        self.assertTrue(model_loader._sessions)

    def test_display_name_resolves_catalogue_after_workspace_is_lost(self):
        calls = []
        async def fake_load(req):
            calls.append(req.name)
            model_loader._sessions[r'F:\models\身份C.dfm'] = object()
            return {'predictor_ready':True}
        project_module=types.ModuleType('MergeStudio.api.routes_project')
        project_module.load_model=fake_load
        with patch('MergeStudio.api.media_library.catalogue',return_value=[{'name':'身份C','id':'stable-id'}]), patch.dict(sys.modules,{'MergeStudio.api.routes_project':project_module}):
            _drive(_ensure_required_models(ExportStartRequest(video_path='x.mp4',default_model='身份C')))
        self.assertEqual(calls,['stable-id'])

    def test_original_only_export_does_not_require_model(self):
        req = ExportStartRequest(video_path='x.mp4', default_model='',
                                 cut_segments=[{'start': 0, 'end': 9, 'mode': 'original'}])
        _drive(_ensure_required_models(req))
        self.assertFalse(model_loader._sessions)

    def test_swap_without_model_is_rejected_early(self):
        req = ExportStartRequest(video_path='x.mp4', default_model='', face_model_map={},
                                 cut_segments=[{'start': 0, 'end': 9}])
        with self.assertRaises(HTTPException) as error:
            _drive(_ensure_required_models(req))
        self.assertEqual(error.exception.status_code, 400)


if __name__ == '__main__':
    unittest.main(verbosity=2)
