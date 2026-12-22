"""STEP files: listed, found and counted like models, never meshed or queued, and their card picture comes from the
browser. A throwaway library under a temp folder and the real server in-process; no printer."""
import http.client
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from http.server import ThreadingHTTPServer

from PIL import Image

_TMP = tempfile.mkdtemp(prefix="spooldog-step-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent")
os.makedirs(os.environ["PRINTS_ROOT"])
os.makedirs(os.environ["PRINTS_DATA"])

import server  # noqa: E402  (needs the temp folders above)
import library  # noqa: E402
import media  # noqa: E402

ROOT = library.ROOT
STEP = "Shop/Stand/source/stand.step"
IN_PACK = "Shop/Stand/source/set.zip/peg.stp"


def picture(size, kind="PNG"):
    out = io.BytesIO()
    Image.new("RGBA", (size, size), (200, 30, 30, 255)).save(out, kind)
    return out.getvalue()


def setUpModule():
    global SRV
    os.makedirs(os.path.join(ROOT, "Shop/Stand/source"))
    with open(os.path.join(ROOT, STEP), "wb") as f:
        f.write(b"ISO-10303-21;\n")
    with zipfile.ZipFile(os.path.join(ROOT, "Shop/Stand/source/set.zip"), "w") as z:
        z.writestr("peg.stp", "ISO-10303-21;\n")
    library.build_index()
    SRV = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=SRV.serve_forever, daemon=True).start()


def tearDownModule():
    SRV.shutdown()
    SRV.server_close()
    shutil.rmtree(_TMP, ignore_errors=True)


def req(method, url, body=None, cut=False):
    c = http.client.HTTPConnection("127.0.0.1", SRV.server_port, timeout=20)
    if isinstance(body, dict):
        body = json.dumps(body).encode()
    try:
        c.request(method, url, body)
    except (BrokenPipeError, ConnectionResetError):
        # the server may answer and close before the body is all sent; read the answer anyway
        if not cut:
            raise
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def q(path):
    return urllib.parse.quote(path, safe="")


class StepFiles(unittest.TestCase):
    def test_listed_found_and_counted(self):
        names = [m["name"] for m in library.list_dir("Shop/Stand/source")["models"]]
        self.assertEqual(names, ["stand.step"])
        self.assertEqual([m["name"] for m in library.list_dir("Shop/Stand/source/set.zip")["models"]], ["peg.stp"])
        found = {r["path"] for r in library.search("peg")} | {r["path"] for r in library.search("stand")}
        self.assertLessEqual({STEP, IN_PACK}, found)
        self.assertEqual(sum(1 for e in library.get_index().entries if e[0] == "model"), 2)

    def test_never_queued_estimated_or_meshed(self):
        for url, body in (("/api/queue", {"path": STEP}), ("/api/queue", {"path": IN_PACK})):
            status, data = req("POST", url, body)
            self.assertEqual(status, 400, data)
            self.assertIn(b"3MF or STL", data)
        for url in ("/mesh?path=" + q(STEP), "/ar.usdz?path=" + q(STEP)):
            status, data = req("GET", url)
            self.assertEqual(status, 400, url)
        self.assertEqual(media._warm_one(STEP), 0)

    def test_card_picture_comes_from_the_browser(self):
        self.assertEqual(req("GET", "/thumb?path=" + q(STEP))[0], 204)
        url = "/api/thumb/drawn?path=" + q(STEP)
        self.assertEqual(req("POST", url, b"not a picture")[0], 400)
        self.assertEqual(req("POST", url, picture(2000))[0], 400)
        self.assertEqual(req("POST", url, picture(64, "BMP"))[0], 400)
        self.assertEqual(req("POST", url, b"x" * (media.MAX_DRAWN_BYTES + 1), cut=True)[0], 413)
        self.assertEqual(req("POST", "/api/thumb/drawn?path=" + q("Shop/no.step"), picture(64))[0], 404)
        self.assertEqual(req("GET", "/thumb?path=" + q(STEP))[0], 204)
        self.assertEqual(req("POST", url, picture(640))[0], 200)
        status, data = req("GET", "/thumb?path=" + q(STEP))
        self.assertEqual(status, 200)
        self.assertEqual(Image.open(io.BytesIO(data)).size, (320, 320))
        # the folder's cover is the same picture
        self.assertEqual(req("GET", "/thumb?path=" + q("Shop/Stand"))[0], 200)

    def test_folder_with_step_beside_a_folder_of_models_keeps_its_picture(self):
        top = os.path.join(ROOT, "Shop/Mixed/source")
        os.makedirs(os.path.join(top, "STL"))
        for name in ("a.step", "STL/a.stl"):
            with open(os.path.join(top, name), "wb") as f:
                f.write(b"x")
        self.assertEqual(media.cover_for("Shop/Mixed/source"), ["Shop/Mixed/source/STL/a.stl"])


if __name__ == "__main__":
    unittest.main()
