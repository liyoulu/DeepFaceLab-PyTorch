"""A stage-4 model-resolution failure must not leave export.db open on Windows."""
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from MergeStudio.core import export_pipeline as ep
from MergeStudio.core.model_loader import model_loader


class ExportDbReleaseTests(unittest.TestCase):
    def test_stage4_closes_manual_assignment_reader_before_resolving_models(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'000001.png').touch()
            database=root/'export.db'
            connections=[]
            real_connect=sqlite3.connect
            def connect(*args, **kwargs):
                connection=real_connect(*args, **kwargs)
                connections.append(connection)
                return connection
            with patch.object(ep.sqlite3,'connect',side_effect=connect), \
                 patch.object(model_loader,'_sessions',{'test.dfm':object()}), \
                 patch.object(ep,'_cut_keep_set',None), \
                 patch.object(ep,'_resolve_export_models',side_effect=ValueError('test resolution stop')):
                with self.assertRaisesRegex(ValueError,'test resolution stop'):
                    ep._stage4_swap_faces_mp(root,database,root,{}, {'0_0':'test'}, {},threading.Event(),1)
            self.assertEqual(len(connections),1)
            with self.assertRaises(sqlite3.ProgrammingError):
                connections[0].execute('SELECT 1')
            database.unlink()


if __name__=='__main__':
    unittest.main()
