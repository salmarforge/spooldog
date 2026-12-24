"""Settings lists with odd contents, and backups of folders whose names look like the name of a secret. A throwaway
folder; no printer."""
import io
import json
import os
import shutil
import tempfile
import threading
import re
import unittest
import urllib.error
import urllib.request
import zipfile
import zlib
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
import store  # noqa: E402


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

class FirstSpool(unittest.TestCase):
    ROW = {"colour": "Red", "hex": "#CC0000", "left_g": 500, "price": "20", "price_g": 1000}

    def setUp(self):
        self.root = tempfile.mkdtemp(dir=_TMP)
        self.fil = store.FilamentStore(self.root, "Filaments.md")

    def add(self):
        rows, _v, _info = self.fil.edit({"op": "add", "row": self.ROW})
        return [(r["colour"], r["left_g"], r["price"]) for r in rows]

    def test_a_new_library_takes_its_first_spool(self):
        self.assertEqual(self.add(), [("Red", 500, 20.0)])
        self.assertEqual(len(self.add()), 2)

    def test_adding_again_after_the_only_spool_was_removed(self):
        self.add()
        row = self.fil.parse()[0][0]
        self.fil.edit({"op": "delete", "line": row["line"], "was": {"colour": "Red", "hex": "#CC0000"}})
        self.assertEqual(self.add(), [("Red", 500, 20.0)])

    def test_a_note_with_no_table_is_kept(self):
        with open(self.fil.path, "w", encoding="utf-8") as f:
            f.write("My shelf\n")
        self.assertEqual(len(self.add()), 1)
        with open(self.fil.path, encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("My shelf\n"))

    def assert_refused_and_unchanged(self, text):
        with open(self.fil.path, "wb") as f:
            f.write(text)
        with self.assertRaisesRegex(store.ValidationError, "no table to add to"):
            self.add()
        with open(self.fil.path, "rb") as f:
            self.assertEqual(f.read(), text)

    def test_another_table_is_not_written_into(self):
        self.assert_refused_and_unchanged(b"| Shop | Phone |\r\n|---|---|\r\n| Corner | 1 |\r\n")

    def test_a_key_above_the_spool_table_is_not_written_into(self):
        self.assert_refused_and_unchanged(b"| Mark | Means |\n|---|---|\n| * | dry it |\n\n"
                                          b"| Colour | Hex |\n|---|---|\n| Red | #CC0000 |\n")


class EstimateFigures(unittest.TestCase):
    def test_a_figure_that_is_no_number_does_not_break_the_queue(self):
        os.makedirs(os.path.join(os.environ["PRINTS_ROOT"], "Things"), exist_ok=True)
        with open(os.path.join(os.environ["PRINTS_ROOT"], "Things", "a.stl"), "w", encoding="utf-8") as f:
            f.write("solid a\nendsolid a\n")
        item = queue_items.q_add({"path": "Things/a.stl", "estimate": {"grams": 5, "minutes": 9}})
        self.addCleanup(queue_items.q_delete, item["id"])
        for bad in ("lots", float("inf"), float("nan"), 1e300, -1, None, [1]):
            got = queue_items.q_change(item["id"], {"estimate": {"grams": bad, "minutes": bad}})
            self.assertEqual(got["estimate"], {}, bad)
            queue_items.q_list()
        self.assertEqual(queue_items.q_change(item["id"], {"estimate": {"grams": "12.5", "minutes": 30}})["estimate"],
                         {"grams": 12.5, "minutes": 30})
        got = queue_items.q_change(item["id"], {"outcome": "printed", "grams": "1e999", "minutes": "1e999"})
        self.assertNotIn("grams", got["log"][-1])
        json.dumps(queue_items.q_list(), allow_nan=False)


class PageDetails(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(os.path.dirname(server.__file__), "static", name), encoding="utf-8") as f:
            return f.read()

    def test_a_camera_that_answers_nothing_shows_no_broken_picture(self):
        self.assertIn('<img id="pstripCam" alt="" hidden>', self.read("index.html"))
        self.assertIn("shot.onerror = () => { shot.hidden = true; };", self.read("js/sheets.js"))

    def test_a_long_spool_name_wraps_instead_of_running_under_the_buttons(self):
        self.assertRegex(self.read("css/06-filaments.css"), r"\.frow b \{[^}]*overflow-wrap: anywhere")


class SheetNamesTest(unittest.TestCase):
    """A list's name on its PDF sheet, and as the name of the files it downloads as."""

    def test_letters_keep_their_shape_in_names(self):
        import names
        import pdflib
        self.assertEqual(pdflib.drawable("Święta mała łódź Đorđe ışık é ø"), "Swieta mala lódz Dorde isik é ø")
        self.assertEqual(names.sheet_name("Święta: mała łódź é"), "Święta mała łódź é")
        self.assertEqual(names.sheet_name("Подарки"), "Подарки")
        self.assertEqual(names.sheet_name('../a\\b"c\r\n'), "abc")
        self.assertEqual(names.sheet_name("🎄 ?"), "list")
        self.assertLessEqual(len(names.sheet_name("赠" * 300).encode()), 200)

    def read_pdf(self, raw):
        """(text of each line as a reader copies it, the embedded font files) of a sheet."""
        streams = []
        for m in re.finditer(rb"/FlateDecode[^\n]*>>\nstream\n", raw):
            streams.append(zlib.decompress(raw[m.end():raw.index(b"\nendstream", m.end())]))
        maps = [{int(g, 16): chr(int(c, 16)) for g, c in re.findall(rb"<(\w{4})> <(\w{4})>", s)}
                for s in streams if b"begincmap" in s]                        # regular first, then bold
        lines = []
        for page in (s for s in streams if b" BT " in s):
            for block in re.findall(rb"BT (.*?) ET", page):
                line = ""
                for font, hexed in re.findall(rb"/F(\d) [\d.]+ Tf <(\w+)> Tj", block):
                    if font in b"12":
                        line += bytes.fromhex(hexed.decode()).decode("cp1252")
                    else:
                        table = maps[-1] if font == b"4" else maps[0]
                        line += "".join(table[int(hexed[i:i + 4], 16)] for i in range(0, len(hexed), 4))
                lines.append(line)
        return lines, [s for s in streams if s.startswith(b"\x00\x01\x00\x00")]

    def test_greek_and_cyrillic_names_are_in_the_sheet_with_their_font(self):
        import pdffont
        import pdflib
        doc = pdflib.Doc("Подарки")
        page = doc.new_page()
        names = ("Ваза для Ёлки №2", "Βάζο ᾠδή", "Lamp Лампа 3 (v2)")
        for i, name in enumerate(names):
            page.text(40, 50 + 20 * i, name, bold=i == 0)
        raw = doc.bytes()
        lines, fonts = self.read_pdf(raw)
        self.assertEqual(lines, list(names))
        self.assertEqual(len(fonts), 2)                                       # regular and bold
        self.assertLess(len(raw), 30000)                                      # only the letters used
        self.assertIn("<feff%s>" % "Подарки".encode("utf-16-be").hex(), raw.decode("latin-1"))
        self.assertGreater(pdflib.width("Щ", 10), pdflib.width("г", 10))
        # an accented letter keeps the parts it is put together from
        full = pdffont.font()
        gid = full.cmap[ord("Ё")]
        self.assertTrue(list(full._parts(gid)))
        data = full.subset([gid])
        for part in (gid, *full._parts(gid)):
            self.assertIn(full.glyphs[part], data)

    def test_letters_no_font_has_are_marked_and_explained(self):
        import pdflib
        self.assertEqual(pdflib.drawable("花瓶 v2 🎄"), "[...] v2 [...]")
        doc = pdflib.Doc("x")
        doc.new_page().text(40, 50, "花瓶")
        doc.new_page().text(40, 50, "Vase [...]")
        lines, fonts = self.read_pdf(doc.bytes())
        self.assertEqual(lines, ["[...]", pdflib._LOST_NOTE, "Vase [...]"])   # explained on its own page only
        self.assertEqual(fonts, [])                                           # Latin alone embeds nothing


if __name__ == "__main__":
    unittest.main()
