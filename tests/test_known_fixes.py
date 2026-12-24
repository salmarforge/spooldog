"""Settings lists with odd contents, and backups of folders whose names look like the name of a secret. A throwaway
folder; no printer."""
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer

_TMP = tempfile.mkdtemp(prefix="spooldog-fixes-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent",
                  PRINTS_FILER="0", PRINTS_WARM="0")
os.environ.pop("SPOOLDOG_DEMO", None)
os.makedirs(os.environ["PRINTS_ROOT"])
os.makedirs(os.environ["PRINTS_DATA"])

import backup  # noqa: E402  (needs the temp folders above)
import queue_items  # noqa: E402
import server  # noqa: E402


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


def write(name, obj):
    with open(os.path.join(os.environ["PRINTS_DATA"], name), "w", encoding="utf-8") as f:
        json.dump(obj, f)


def read(name):
    with open(os.path.join(os.environ["PRINTS_DATA"], name), encoding="utf-8") as f:
        return json.load(f)


class SettingsLists(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def post(self, body):
        req = urllib.request.Request("http://127.0.0.1:%d/api/settings" % self.httpd.server_address[1],
                                     json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.load(e)

    def test_an_entry_that_is_not_an_object_is_a_plain_400(self):
        for key, what in (("categories", "Categories"), ("protected", "Protected folders"),
                          ("filing", "Filing rules"), ("presets", "Presets")):
            for bad in (1, "a", None, [], 0):
                st, out = self.post({key: [bad]})
                self.assertEqual((st, out["error"]), (400, f"{what} must be a list of entries."), (key, bad))


class PicturesInTheQueue(unittest.TestCase):
    def test_a_picture_is_refused_and_an_item_is_not_swapped_to_one(self):
        root = os.environ["PRINTS_ROOT"]
        for name in ("part.stl", "look.png"):
            with open(os.path.join(root, name), "wb") as f:
                f.write(b"solid x\nendsolid x\n")
        with self.assertRaises(server.ValidationError):
            queue_items.q_add({"path": "look.png"})
        item = queue_items.q_add({"path": "part.stl", "by": "claude"})
        with self.assertRaises(server.ValidationError):
            queue_items.q_change(item["id"], {"path": "look.png"})


class BackupPaths(unittest.TestCase):
    PATHS = ("Gadgets/Secret", "Gadgets/Token", "Gadgets/Box/reset password", "Gadgets/Box/coin_token")

    def test_paths_that_end_like_a_secret_come_back(self):
        docs = {
            "tags.json": {"version": 1, "paths": {p: ["keep"] for p in self.PATHS}, "orphaned": []},
            "descriptions.json": {"version": 1, "paths": {p: "about " + p for p in self.PATHS}, "orphaned": []},
            "ownthumbs.json": {"version": 1, "paths": {p: {"file": "a.jpg"} for p in self.PATHS}, "undo": []},
        }
        for name, doc in docs.items():
            write(name, doc)
        name = backup.create("manual")["name"]
        for n in docs:
            write(n, {"version": 1, "paths": {}})
        backup.restore({"name": name})
        for n, doc in docs.items():
            self.assertEqual(read(n), doc, n)

    def test_secrets_are_still_left_out_and_kept(self):
        write("settings.json", {"api_key": "s3cret-1", "agents": []})
        write("other.json", {"paths": {"Gadgets/Secret": {"token": "s3cret-2", "note": "n"}}, "password": "s3cret-3"})
        name = backup.create("manual")["name"]
        with zipfile.ZipFile(os.path.join(backup.BACKUP_DIR, name)) as z:
            blob = b"".join(z.read(n) for n in z.namelist())
        self.assertNotIn(b"s3cret", blob)
        now = {"paths": {"Gadgets/Secret": {"token": "new", "note": "changed"}, "Gadgets/Token": {"note": "later"}},
               "password": "new"}
        write("other.json", now)
        backup.restore({"name": name})
        self.assertEqual(read("other.json"), {"paths": {"Gadgets/Secret": {"token": "new", "note": "n"}}, "password": "new"})


class SheetNamesTest(unittest.TestCase):
    """A list's name on its PDF sheet, and as the name of the files it downloads as."""

    def test_letters_keep_their_shape_in_names(self):
        import names
        import pdflib
        self.assertEqual(pdflib.latin("Święta mała łódź Đorđe ışık é ø"), "Swieta mala lódz Dorde isik é ø")
        self.assertEqual(names.sheet_name("Święta: mała łódź é"), "Święta mała łódź é")
        self.assertEqual(names.sheet_name("Подарки"), "Подарки")
        self.assertEqual(names.sheet_name('../a\\b"c\r\n'), "abc")
        self.assertEqual(names.sheet_name("🎄 ?"), "list")
        self.assertLessEqual(len(names.sheet_name("赠" * 300).encode()), 200)


if __name__ == "__main__":
    unittest.main()
