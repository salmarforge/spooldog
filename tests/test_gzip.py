"""What goes over the line: scripts, styles, pages and JSON are gzipped for a browser that takes it, pictures and
file ranges are not. A throwaway folder; no printer."""
import gzip
import os
import shutil
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

_TMP = tempfile.mkdtemp(prefix="spooldog-gzip-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent")
os.makedirs(os.environ["PRINTS_ROOT"])
os.makedirs(os.environ["PRINTS_DATA"])

import server  # noqa: E402  (needs the temp folders above)


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


class Gzip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def get(self, path, **headers):
        url = "http://127.0.0.1:%d%s" % (self.httpd.server_address[1], path)
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10) as r:
            return r.headers, r.read()

    def test_on_when_the_browser_takes_it(self):
        for path in ("/app.js", "/"):
            plain_h, plain = self.get(path)
            h, body = self.get(path, **{"Accept-Encoding": "br, gzip;q=0.8"})
            self.assertEqual(h["Content-Encoding"], "gzip", path)
            self.assertEqual(h["Vary"], "Accept-Encoding", path)
            self.assertEqual(int(h["Content-Length"]), len(body), path)
            self.assertLess(len(body), len(plain) / 2, path)
            self.assertEqual(gzip.decompress(body), plain, path)

    def test_off_when_it_does_not(self):
        for accept in ("", "identity", "gzip;q=0"):
            h, body = self.get("/app.js", **{"Accept-Encoding": accept})
            self.assertIsNone(h["Content-Encoding"], accept)
            self.assertEqual(h["Vary"], "Accept-Encoding", accept)
            self.assertIn(b"import", body, accept)

    def test_pictures_are_left_alone(self):
        h, body = self.get("/icon-512.png", **{"Accept-Encoding": "gzip"})
        self.assertIsNone(h["Content-Encoding"])
        self.assertTrue(body.startswith(b"\x89PNG"))


if __name__ == "__main__":
    unittest.main()
