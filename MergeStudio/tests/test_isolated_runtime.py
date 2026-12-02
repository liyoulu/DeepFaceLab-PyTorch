import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from MergeStudio.core.isolated_runtime import configure
from MergeStudio.api import routes_preview,media_library
from MergeStudio.core import project_document,merge_diagnostics,alignment_corrections


class IsolatedRuntimeTests(unittest.TestCase):
    def test_configuration_writes_and_project_stores_cannot_touch_the_original_state(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);original=root/'user-config.json';original.write_text('{"detector":"user-value"}')
            before=original.read_bytes()
            with patch.object(routes_preview,'_CONFIG_PATH',original),patch.object(routes_preview,'_cache_dir',None), \
                 patch.object(project_document,'STORE',project_document.STORE),patch.object(merge_diagnostics,'ROOT',merge_diagnostics.ROOT), \
                 patch.object(alignment_corrections,'ROOT',alignment_corrections.ROOT),patch.object(media_library,'IMPORTS',media_library.IMPORTS),patch.object(media_library,'EXTERNAL',media_library.EXTERNAL):
                isolated=configure(root/'isolated');routes_preview._save_user_config({'detector':'test-only'})
                self.assertEqual(original.read_bytes(),before)
                self.assertEqual(json.loads((isolated/'last_config.json').read_text()),{'detector':'test-only'})
                for path in (project_document.STORE,merge_diagnostics.ROOT,alignment_corrections.ROOT,media_library.IMPORTS,routes_preview._cache_dir):
                    self.assertTrue(path.is_relative_to(isolated))
