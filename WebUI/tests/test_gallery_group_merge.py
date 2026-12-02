"""Exercise real merge moves on disposable samples, including repeated filenames."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen

from tools.faceid_browser import Handler


class GroupMergeTests(unittest.TestCase):
    def test_multiple_groups_preserve_same_named_files_and_target(self):
        with tempfile.TemporaryDirectory(prefix='gallery-merge-') as directory:
            root = Path(directory)
            names = ['faceid_group_000', 'faceid_group_001', 'faceid_group_002']
            for name in names:
                (root / name).mkdir()
                (root / name / 'same.jpg').write_bytes(name.encode())
            server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            server.root = directory
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                request = Request(f'http://127.0.0.1:{server.server_port}/api/merge',
                                  data=json.dumps({'groups': names, 'target': names[0]}).encode(),
                                  headers={'Content-Type': 'application/json'})
                with urlopen(request) as response:
                    result = json.load(response)
                self.assertEqual(result['moved'], 2)
                self.assertEqual({file.read_bytes() for file in (root / names[0]).iterdir()},
                                 {name.encode() for name in names})
                self.assertFalse((root / names[1]).exists())
                self.assertFalse((root / names[2]).exists())
            finally:
                server.shutdown()
                server.server_close()
                worker.join()


if __name__ == '__main__':
    unittest.main()
