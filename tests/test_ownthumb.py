"""Your own picture for a file, folder or pack, and drawing all thumbnails (thumbs_all). A throwaway library under a
temp folder and the real server in-process; no printer."""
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

_TMP = tempfile.mkdtemp(prefix="spooldog-ownthumb-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent")
os.makedirs(os.environ["PRINTS_ROOT"])
os.makedirs(os.environ["PRINTS_DATA"])

import server  # noqa: E402  (needs the temp folders above)
import backup  # noqa: E402
import library  # noqa: E402
import media  # noqa: E402
import ownthumb  # noqa: E402
import scanner  # noqa: E402
import settings  # noqa: E402
from config import CACHE, PHOTO_DIR  # noqa: E402

ROOT = library.ROOT
RED, BLUE, GREEN = (200, 30, 30), (30, 30, 200), (30, 200, 30)
STL = "solid a\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 9 0 0\nvertex 0 9 0\nendloop\nendfacet\nendsolid a\n"


def png(colour):
    out = io.BytesIO()
    Image.new("RGB", (900, 900), colour).save(out, "PNG")
    return out.getvalue()


def put(rel, data):
    full = os.path.join(ROOT, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(data)


def setUpModule():
    global SRV
    put("Garden/Hook/source/hook.stl", STL.encode())
    put("Garden/Hook/references/wall.png", png(BLUE))
    put("Garden/Hook/references/notes.png", b"not a picture")
    put("Shelf/Kept/pot.stl", STL.encode())
    with zipfile.ZipFile(os.path.join(ROOT, "Garden/Hook/source/set.zip"), "w") as z:
        z.writestr("part.stl", STL)
    settings._save({"protected": [{"path": "Shelf", "label": "Shelf"}]})
    library.build_index()
    SRV = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=SRV.serve_forever, daemon=True).start()


def tearDownModule():
    SRV.shutdown()
    SRV.server_close()
    shutil.rmtree(_TMP, ignore_errors=True)


def req(method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", SRV.server_port, timeout=20)
    if isinstance(body, dict):
        body = json.dumps(body).encode()
    c.request(method, path, body, headers or {})
    r = c.getresponse()
    out = r.status, dict(r.getheaders()), r.read()
    c.close()
    return out


def own(body, path=None):
    url = "/api/thumb/own" + ("?path=" + urllib.parse.quote(path) if path else "")
    st, _h, raw = req("POST", url, body)
    return st, json.loads(raw)


def row(folder, path):
    lst = json.loads(req("GET", "/api/list?path=" + urllib.parse.quote(folder))[2])
    return next(x for k in ("folders", "archives", "models") for x in lst[k] if x["path"] == path)


def colour(path, v=""):
    st, _h, raw = req("GET", f"/thumb?path={urllib.parse.quote(path)}&v={urllib.parse.quote(str(v))}")
    if st != 200:
        return None
    px = Image.open(io.BytesIO(raw)).convert("RGB").getpixel((5, 5))
    return next((c for c in (RED, BLUE, GREEN) if all(abs(a - b) < 20 for a, b in zip(px, c))), "drawn")


HOOK = "Garden/Hook/source/hook.stl"


class OwnPicture(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(ownthumb.DIR, ignore_errors=True)
        if os.path.exists(ownthumb.STORE.path):
            os.remove(ownthumb.STORE.path)

    def test_library_picture_clear_and_undo(self):
        before = row("Garden/Hook/source", HOOK)["v"]
        st, got = own({"path": HOOK, "from": {"file": "Garden/Hook/references/wall.png"}})
        self.assertEqual(st, 200, got)
        r = row("Garden/Hook/source", HOOK)
        self.assertEqual((r["own_thumb"], r["v"]), (True, got["v"]))
        self.assertNotEqual(r["v"], before)
        self.assertEqual(colour(HOOK, r["v"]), BLUE)
        grid = json.loads(req("GET", "/api/library/grid?flat=1&limit=100")[2])["items"]
        q = urllib.parse.parse_qs(urllib.parse.urlparse(next(x for x in grid if x["path"] == HOOK)["thumb"]).query)
        self.assertEqual(q["v"], [got["v"]])
        self.assertTrue(q.get("r"), "the address carries the cover revision, so an old cached cover is asked for again")
        self.assertIn("immutable", req("GET", f"/thumb?path={HOOK}&v={r['v']}")[1]["Cache-Control"])
        h = req("GET", f"/thumb?path={HOOK}&v={before}")[1]
        self.assertEqual(h["Cache-Control"], "private, no-cache")
        self.assertEqual(req("GET", f"/thumb?path={HOOK}", headers={"If-None-Match": h["ETag"]})[0], 304)

        _st, cleared = own({"path": HOOK, "clear": True})
        self.assertEqual(cleared["v"], before)
        self.assertNotIn("own_thumb", row("Garden/Hook/source", HOOK))
        self.assertEqual(colour(HOOK, before), "drawn")
        st, back = own({"undo": cleared["undo"]})
        self.assertEqual((st, back["v"], colour(HOOK)), (200, got["v"], BLUE))
        self.assertEqual(own({"undo": "nothing"})[0], 400)

    def test_print_photo_and_upload(self):
        os.makedirs(PHOTO_DIR, exist_ok=True)
        with open(os.path.join(PHOTO_DIR, "0000000a-00000b.jpg"), "wb") as f:
            f.write(png(GREEN))
        self.assertEqual(own({"path": HOOK, "from": {"photo": "0000000a-00000b.jpg"}})[0], 200)
        self.assertEqual(colour(HOOK), GREEN)
        st, got = own(png(RED), HOOK)
        self.assertEqual((st, colour(HOOK)), (200, RED))
        own({"undo": got["undo"]})
        self.assertEqual(colour(HOOK), GREEN)

    def test_folder_pack_and_covers(self):
        before = row("Garden", "Garden/Hook")["v"]
        own(png(RED), HOOK)
        self.assertNotEqual(row("Garden", "Garden/Hook")["v"], before)      # its cover may have changed with it
        self.assertEqual(own(png(GREEN), "Garden/Hook")[0], 200)
        self.assertTrue(row("Garden", "Garden/Hook")["own_thumb"])
        self.assertEqual(colour("Garden/Hook"), GREEN)
        for p in ("Garden/Hook/source/set.zip", "Garden/Hook/source/set.zip/part.stl"):
            self.assertEqual(own(png(BLUE), p)[0], 200, p)
            self.assertEqual(colour(p), BLUE, p)

    def test_read_only_library(self):
        self.assertEqual(own(png(RED), "Shelf/Kept/pot.stl")[0], 200)
        self.assertEqual(colour("Shelf/Kept/pot.stl"), RED)
        self.assertEqual(os.listdir(os.path.join(ROOT, "Shelf/Kept")), ["pot.stl"])

    def test_follows_a_rename(self):
        put("Garden/Old/source/a.stl", STL.encode())
        _st, got = own(png(RED), "Garden/Old/source/a.stl")
        st = req("POST", "/api/rename-project", {"path": "Garden/Old", "name": "New"})[0]
        self.assertEqual(st, 200)
        self.assertEqual(colour("Garden/New/source/a.stl"), RED)
        own({"undo": got["undo"]})
        self.assertEqual(colour("Garden/New/source/a.stl"), "drawn")

    def test_a_large_photo_is_taken_and_a_too_large_one_says_so(self):
        big = io.BytesIO()
        Image.new("RGB", (10000, 7000), RED).save(big, "JPEG")
        self.assertTrue(ownthumb._store(big.getvalue()).endswith(".webp"))
        wide = io.BytesIO()
        Image.new("1", (9000, 8000)).save(wide, "PNG")
        with self.assertRaisesRegex(ownthumb.ValidationError, "too many pixels"):
            ownthumb._store(wide.getvalue())

    def test_refusals(self):
        self.assertEqual(own(b"hello", HOOK)[0], 400)
        for src in ({"file": "Garden/Hook/references/notes.png"}, {"file": HOOK}, {"photo": "../x"}, None):
            self.assertIn(own({"path": HOOK, "from": src})[0], (400, 404), src)
        self.assertEqual(own(png(RED), "Garden/none.stl")[0], 404)
        self.assertEqual(ownthumb.suffixes(), {})

    def test_backup_holds_it(self):
        own(png(RED), HOOK)
        names = [rel for rel, _k, _s in backup.data_files()]
        self.assertIn("ownthumbs.json", names)
        self.assertEqual(len([n for n in names if n.startswith("ownthumbs/")]), 1)


class DrawAll(unittest.TestCase):
    def test_fills_an_empty_cache_and_stops_while_paused(self):
        def cached():
            return sum(len(n) for _d, _s, n in os.walk(os.path.join(CACHE, "thumbs")))

        shutil.rmtree(os.path.join(CACHE, "thumbs"), ignore_errors=True)
        self.assertEqual(req("POST", "/api/settings", {"thumbs_all": True})[0], 200)
        library.build_index()
        scanner.set_paused(True)
        t = threading.Thread(target=media.draw_all, daemon=True)
        try:
            t.start()
            t.join(0.5)
            self.assertTrue(t.is_alive())
            self.assertEqual(cached(), 0)
            self.assertGreater(json.loads(req("GET", "/api/scan")[2])["pictures"]["left"], 0)
        finally:
            scanner.set_paused(False)
        t.join(30)
        self.assertFalse(t.is_alive())
        self.assertGreater(cached(), 3)
        self.assertNotIn("pictures", json.loads(req("GET", "/api/scan")[2]))
        self.assertEqual(media.draw_all(), 0)


if __name__ == "__main__":
    unittest.main()
