import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tools.faceid_browser import Handler, reveal_file_in_explorer


class GalleryRevealTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows Shell integration')
    def test_native_selection_and_cleanup(self):
        for result in (0, -2147024891):
            with self.subTest(result=result):
                shell, ole = Mock(), Mock()
                ole.CoInitializeEx.return_value = 0
                shell.ILCreateFromPathW.side_effect = [100, 200]
                shell.ILFindLastID.return_value = 201
                shell.SHOpenFolderAndSelectItems.return_value = result
                with patch('ctypes.WinDLL', side_effect=lambda name: shell if name == 'shell32' else ole):
                    if result < 0:
                        with self.assertRaises(OSError):
                            reveal_file_in_explorer(r'C:\faces\图片 01.jpg')
                    else:
                        reveal_file_in_explorer(r'C:\faces\图片 01.jpg')
                arguments = shell.SHOpenFolderAndSelectItems.call_args.args
                self.assertEqual((arguments[0], arguments[1], arguments[2][0], arguments[3]), (100, 1, 201, 0))
                shell.ILFree.assert_has_calls([call(200), call(100)])
                ole.CoUninitialize.assert_called_once()

    def test_reveal_arguments_and_errors(self):
        with tempfile.TemporaryDirectory(prefix='gallery reveal 中文 ') as directory:
            root = Path(directory) / 'album'
            root.mkdir()
            face = root / '图片 01.jpg'
            face.write_bytes(b'sample')
            sibling = Path(directory) / 'album-copy'
            sibling.mkdir()
            (sibling / face.name).write_bytes(b'outside')
            server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            server.root = str(root)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()

            def reveal(group='.', filename=face.name):
                request = Request(f'http://127.0.0.1:{server.server_port}/api/reveal',
                                  data=json.dumps({'group': group, 'face': filename}).encode(),
                                  headers={'Content-Type': 'application/json'})
                try:
                    response = urlopen(request)
                except HTTPError as error:
                    response = error
                with response:
                    return response.status, json.load(response)

            try:
                with patch('tools.faceid_browser.reveal_file_in_explorer') as opened:
                    self.assertEqual(reveal(), (200, {'ok': True}))
                    opened.assert_called_once_with(os.path.realpath(face))
                    opened.reset_mock()
                    self.assertEqual(reveal(filename='missing.jpg')[0], 404)
                    self.assertEqual(reveal(group='../album-copy')[0], 403)
                    opened.assert_not_called()
                with patch('tools.faceid_browser.reveal_file_in_explorer', side_effect=OSError('launch failed')):
                    status, payload = reveal()
                    self.assertEqual(status, 500)
                    self.assertEqual(payload['error'], 'launch failed')
            finally:
                server.shutdown()
                server.server_close()
                worker.join()


if __name__ == '__main__':
    unittest.main()
