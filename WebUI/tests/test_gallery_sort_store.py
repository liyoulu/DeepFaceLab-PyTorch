import json
import os
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

import unittest
from tools.gallery_sort_store import save_sort, load_sort


class SortStoreTests(unittest.TestCase):
    def test_real_blur_sort_survives_server_restart(self):
        import json
        import threading
        from urllib.request import urlopen
        from http.server import ThreadingHTTPServer
        import numpy as np
        import cv2
        from tools import faceid_browser as gallery
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp)
            # Alphabetical order intentionally differs from sharpness order.
            cv2.imwrite(str(directory/'a-sharp.png'),np.tile(np.array([[0,255],[255,0]],dtype=np.uint8),(16,16)))
            cv2.imwrite(str(directory/'z-blur.png'),np.full((32,32),128,dtype=np.uint8))
            gallery._sort_worker(temp,'.','blur')
            self.assertIsNone(gallery._sort_state.get('error'))
            self.assertEqual(load_sort(temp)['faces'][0],'z-blur.png')
            # A fresh server uses the disk record, even after all in-memory caches are gone.
            gallery._sort_cache.clear()
            server=ThreadingHTTPServer(('127.0.0.1',0),gallery.Handler)
            server.root=temp
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                with urlopen(f'http://127.0.0.1:{server.server_port}/api/group/.',timeout=3) as response:
                    data=json.load(response)
                self.assertEqual(data['sort']['by'],'blur')
                self.assertEqual(data['sort']['faces'],['z-blur.png','a-sharp.png'])
            finally:
                server.shutdown();server.server_close()

    def test_restart_restore_and_directory_isolation(self):
        with tempfile.TemporaryDirectory() as temp:
            a=Path(temp)/'a';b=Path(temp)/'b';a.mkdir();b.mkdir()
            saved={'by':'blur','faces':['糊.png','清晰.png'],'metrics':[1,100]}
            save_sort(a,saved)
            self.assertEqual(load_sort(a)['faces'],saved['faces'])
            self.assertEqual(load_sort(a)['by'],'blur')
            self.assertIsNone(load_sort(b))
            save_sort(a,None)
            self.assertIsNone(load_sort(a))

    def test_corrupted_or_unknown_state_falls_back(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'.gallery-sort.json'
            for data in ('invalid','[]','{"version":1,"by":"unknown","faces":[]}'):
                p.write_text(data,encoding='utf-8')
                self.assertIsNone(load_sort(temp))

    def test_blur_cache_stays_valid_after_persisting(self):
        """落盘会改目录 mtime，而 blur/直方图的签名就用目录 mtime：签名必须取写盘之后的。"""
        import tempfile
        import numpy as np
        import cv2
        from tools import faceid_browser as gallery
        with tempfile.TemporaryDirectory() as temp:
            cv2.imwrite(str(Path(temp)/'a.png'),np.full((32,32),128,dtype=np.uint8))
            gallery._sort_worker(temp,'.','blur')
            self.assertIsNone(gallery._sort_state.get('error'))
            ck=(os.path.normcase(os.path.realpath(temp)),'blur','')
            cached=gallery._sort_cache.get(ck)
            self.assertIsNotNone(cached,'worker must fill the memory cache')
            self.assertEqual(cached['sig'],gallery._group_sig(temp),
                             'cached sig must describe the directory *after* the record was written')
            # 再点一次排序：签名一致，应该直接命中缓存而不是重算
            server=ThreadingHTTPServer(('127.0.0.1',0),gallery.Handler)
            server.root=temp
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                body=json.dumps({'group':'.','by':'blur'}).encode()
                req=Request(f'http://127.0.0.1:{server.server_port}/api/sort',data=body,
                            headers={'Content-Type':'application/json'})
                with urlopen(req,timeout=3) as response:
                    data=json.load(response)
                self.assertTrue(data.get('cached'),'the second sort must hit the cache')
                # 命中时如果没重写盘，签名也不该被动过
                self.assertEqual(gallery._sort_cache[ck]['sig'],gallery._group_sig(temp))
            finally:
                server.shutdown();server.server_close()

    def test_loss_sort_view_reports_staleness(self):
        """训练更新 .train_loss.json 之后，落盘的旧排名要能报过期。"""
        import tempfile
        from tools import faceid_browser as gallery
        with tempfile.TemporaryDirectory() as temp:
            directory=Path(temp)
            (directory/'a.png').write_bytes(b'x')
            (directory/'.train_loss.json').write_text('{}',encoding='utf-8')
            sig=list(gallery._loss_sig(temp))
            save_sort(temp,{'by':'loss','set':'','faces':['a.png'],'metrics':[0.4],
                            'ns':[5],'raw':[0.4],'ema':[0.4],'sig':sig})
            server=ThreadingHTTPServer(('127.0.0.1',0),gallery.Handler)
            server.root=temp
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                def view():
                    with urlopen(f'http://127.0.0.1:{server.server_port}/api/group/.',timeout=3) as response:
                        return json.load(response)
                self.assertFalse(view()['sort_stale'],'签名一致时不该报过期')
                time.sleep(0.01)
                (directory/'.train_loss.json').write_text('{"updated":1}',encoding='utf-8')
                self.assertTrue(view()['sort_stale'],'训练写过新分数，旧排名必须标过期')
                # 旧版本写下的记录没有 sig 字段：无从判断，就别乱报过期
                save_sort(temp,{'by':'loss','set':'','faces':['a.png'],'metrics':[0.4]})
                self.assertFalse(view()['sort_stale'],'没有签名时不该冒充过期')
            finally:
                server.shutdown();server.server_close()


if __name__=='__main__':unittest.main()
