"""How the page's files are served: versioned addresses kept for good, everything else asked again, and the viewer
left out of the first page. A throwaway folder; no printer."""
import json
import os
import re
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

_TMP = tempfile.mkdtemp(prefix="spooldog-assets-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent")
os.makedirs(os.environ["PRINTS_ROOT"])
os.makedirs(os.environ["PRINTS_DATA"])

import assets  # noqa: E402  (needs the temp folders above)
import server  # noqa: E402


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


class Assets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.page = cls.get("/")[1].decode()
        cls.imports = json.loads(re.search(r'<script type="importmap">(.*?)</script>', cls.page)[1])["imports"]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    @classmethod
    def get(cls, path, **headers):
        url = "http://127.0.0.1:%d%s" % (cls.httpd.server_address[1], path)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10) as r:
                return r.headers, r.read(), r.status
        except urllib.error.HTTPError as e:
            return e.headers, e.read(), e.code

    def test_every_script_and_style_of_the_page_is_versioned_and_kept(self):
        addresses = re.findall(r'(?:href|src)="(/[^"]+\.(?:js|css)[^"]*)"', self.page) + list(self.imports.values())
        self.assertGreater(len(addresses), 60)
        for address in set(addresses):
            self.assertRegex(address, r"\?v=[0-9a-f]{12}$")
            self.assertEqual(self.get(address)[0]["Cache-Control"], assets.KEEP, address)

    def test_an_old_or_missing_version_is_not_kept(self):
        for path in ("/app.js", "/app.js?v=000000000000"):
            self.assertEqual(self.get(path)[0]["Cache-Control"], "no-cache", path)

    def test_an_unchanged_file_is_not_sent_again(self):
        for path in ("/", "/icon-192.png", "/app.js"):
            tag = self.get(path)[0]["ETag"]
            _, body, status = self.get(path, **{"If-None-Match": tag})
            self.assertEqual((status, body), (304, b""), path)

    def test_the_first_page_leaves_out_the_viewer(self):
        first = re.findall(r'rel="modulepreload" href="([^"?]+)', self.page)
        later = [a.split("?")[0] for a in json.loads(re.search(r'id="viewerModules">(.*?)<', self.page)[1])]
        self.assertIn("/js/viewer.js", first)
        for name in ("/js/viewer/main.js", "/vendor/three.module.js", "/vendor/three.core.js"):
            self.assertNotIn(name, first)
            self.assertIn(name, later)

    def test_the_release_changes_with_the_files(self):
        release = self.get("/release")[1].decode()
        self.assertIn('<meta name="app-release" content="%s">' % release, self.page)
        was = assets.STATIC
        copy = os.path.join(_TMP, "static")
        shutil.copytree(was, copy)
        try:
            assets.STATIC = copy
            self.assertEqual(assets.release(), release)
            with open(os.path.join(copy, "js", "utils.js"), "a") as f:
                f.write("\n// changed\n")
            self.assertNotEqual(assets.release(), release)
        finally:
            assets.STATIC = was


if __name__ == "__main__":
    unittest.main()
