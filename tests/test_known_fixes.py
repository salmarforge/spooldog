"""Settings lists with odd contents, and backups of folders whose names look like the name of a secret. A throwaway
folder; no printer."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import re
import unicodedata
import unittest
import urllib.error
import urllib.request
import zipfile
import zlib
from http.server import ThreadingHTTPServer
from unittest import mock

_TMP = tempfile.mkdtemp(prefix="spooldog-fixes-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent",
                  PRINTS_FILER="0", PRINTS_WARM="0")
os.environ.pop("SPOOLDOG_DEMO", None)
os.makedirs(os.environ["PRINTS_ROOT"])
os.makedirs(os.environ["PRINTS_DATA"])

import backup  # noqa: E402  (needs the temp folders above)
import config  # noqa: E402
from config import NotFound, ValidationError  # noqa: E402
import filer  # noqa: E402
import gcode  # noqa: E402
import library  # noqa: E402
import mcp  # noqa: E402
import mover  # noqa: E402
import printer  # noqa: E402
import queue_items  # noqa: E402
import queue_send  # noqa: E402
import server  # noqa: E402
import spoollabel  # noqa: E402
import store  # noqa: E402


class SpoolLabelLetters(unittest.TestCase):
    URL = "http://site.example/#l/abc123"

    def png(self, colour):
        return spoollabel.render({"colour": colour, "material": "PLA"}, self.URL, "50x30", "png")[0]

    def test_greek_and_cyrillic_are_drawn(self):
        # empty boxes look the same whatever the letter
        self.assertNotEqual(self.png("ЖЖЖ"), self.png("ЩЩЩ"))
        self.assertNotEqual(self.png("ξξξ"), self.png("ψψψ"))
        self.assertEqual(spoollabel.lost({"colour": "Жёлтый", "brand": "Ωμέγα é"}), "")

    def test_letters_no_font_has_are_named(self):
        self.assertEqual(spoollabel.lost({"colour": "红 red", "brand": "红"}), "红")
        self.assertEqual(self.png("红"), self.png("?"))


class SavedThingsStay(unittest.TestCase):
    TABLE = "| Colour | Hex | Brand |\n|---|---|---|\n| Red | #FF0000 | Caf\u00e9 |\n| Blue | #0000FF | b |\n"

    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=_TMP)

    def filaments(self, data):
        with open(os.path.join(self.dir, "Filaments.md"), "wb") as f:
            f.write(data)
        return store.FilamentStore(self.dir, "Filaments.md")

    def test_a_damaged_queue_file_is_kept_before_it_is_replaced(self):
        path = os.path.join(self.dir, "queue.json")
        cut = '{"version": 2, "items": [{"id": "aaaaaaaa", "path": "a.stl"}'
        with open(path, "w") as f:
            f.write(cut)
        q = store.QueueStore(path, lambda: {"version": 2, "items": []})
        q.mutate(lambda d: d["items"].append({"id": "bbbbbbbb"}))
        q.mutate(lambda d: d["items"].append({"id": "cccccccc"}))
        kept = [n for n in os.listdir(self.dir) if ".damaged-" in n]
        self.assertEqual(len(kept), 1)
        with open(os.path.join(self.dir, kept[0])) as f:
            self.assertEqual(f.read(), cut)

    def test_a_full_disk_leaves_the_filament_list_as_it_was(self):
        fil = self.filaments(self.TABLE.encode())
        with mock.patch.object(store.os, "fsync", side_effect=[OSError(28, "No space left on device"), None]):
            with self.assertRaisesRegex(ValidationError, "disk is full"):
                fil.edit({"op": "add", "row": {"colour": "Green", "hex": "#00FF00"}})
        with open(fil.path, "rb") as f:
            self.assertEqual(f.read(), self.TABLE.encode())

    def test_a_filament_list_saved_by_a_windows_editor_is_read(self):
        for enc in ("utf-8-sig", "cp1252", "utf-16"):
            fil = self.filaments(self.TABLE.replace("\n", "\r\n").encode(enc))
            rows = fil.edit({"op": "add", "row": {"colour": "Green", "hex": "#00FF00"}})[0]
            self.assertEqual([(r["colour"], r["brand"]) for r in rows],
                             [("Red", "Caf\u00e9"), ("Blue", "b"), ("Green", "")], enc)

    def test_one_bad_byte_leaves_the_other_letters_of_a_utf8_list(self):
        fil = self.filaments(self.TABLE.encode() + "| Grey | #888888 | Gr\u00fc".encode()[:-1])
        rows = fil.edit({"op": "add", "row": {"colour": "Green", "hex": "#00FF00"}})[0]
        self.assertEqual(rows[0]["brand"], "Caf\u00e9")

    def test_a_mistyped_setting_takes_the_default_at_start(self):
        env = dict(os.environ, PRINTS_LOG_LEVEL="warn", PRINTS_MAX_READ_FACES="8m", PRINTS_MAX_XML_MB="x")
        code = ("import logging, config, meshio; "
                "assert logging.getLogger().level == logging.WARNING; "
                "assert (meshio.MAX_MESH_FACES, meshio.MAX_3MF_XML_BYTES) == (8000000, 400 << 20)")
        subprocess.run([sys.executable, "-s", "-c", code], env=env, check=True, capture_output=True)

    def test_a_read_only_data_folder_still_shows_what_is_in_it(self):
        with open(os.path.join(self.dir, "queue.json"), "w") as f:
            f.write("{}")
        real = open

        def read_only(path, mode="r", *a, **k):
            if "w" in mode:
                raise OSError(30, "Read-only file system")
            return real(path, mode, *a, **k)
        with mock.patch.dict(os.environ, PRINTS_DATA=self.dir), mock.patch("builtins.open", read_only):
            self.assertEqual(config._resolve_data_dir(), self.dir)

    def test_an_empty_or_mistyped_number_setting_takes_the_default(self):
        for value in ("", "abc", "1.5M"):
            with mock.patch.dict(os.environ, PRINTS_MAX_FACES=value):
                self.assertEqual(config.env_int("PRINTS_MAX_FACES", 7), 7)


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

    def test_a_backup_by_hand_holds_what_is_ticked_and_says_that_time_lapses_stay(self):
        d = os.path.join(os.environ["PRINTS_DATA"], "timelapses", "ab12cd34")
        os.makedirs(d)
        self.addCleanup(shutil.rmtree, d)
        with open(os.path.join(d, "1.jpg"), "wb") as f:
            f.write(b"\xff\xd8\xff\xe0 a picture")
        with open(os.path.join(d, "timelapse.json"), "w", encoding="utf-8") as f:
            f.write("{}")
        names = {}
        for ticked in (True, False):
            names[ticked] = backup.create("manual", timelapses=ticked)["name"]
            with zipfile.ZipFile(os.path.join(backup.BACKUP_DIR, names[ticked])) as z:
                self.assertEqual("data/timelapses/ab12cd34/1.jpg" in z.namelist(), ticked)
        self.assertTrue([n for n in backup.preview({"name": names[False]})["notes"] if n.startswith("Time-lapses here now stay")])
        backup.restore({"name": names[False]})
        self.assertTrue(os.path.isfile(os.path.join(d, "1.jpg")))

    def test_a_backups_time_is_sent_free_of_the_servers_zone(self):
        made = backup.create("manual")
        ts = made["made_ts"]
        self.assertEqual(backup.preview({"name": made["name"]})["made_ts"], ts)
        self.assertEqual(backup.restore({"name": made["name"]})["made_ts"], ts)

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

class StoppedPrintGrams(unittest.TestCase):
    def test_history_shows_only_what_a_stopped_print_used(self):
        import queue_history
        item = {"id": "a", "path": "a.stl", "estimate": {"grams": 30}, "log": [
            {"t": "2026-01-02 10:00", "note": "", "outcome": "failed", "grams": 30},
            {"t": "2026-01-02 11:00", "note": "", "outcome": "cancelled", "grams": 30, "used_g": 4}]}
        self.assertEqual([r["grams"] for r in queue_history._history_rows([item])], [None, 4])


class SeeThroughReferencePhoto(unittest.TestCase):
    def test_it_turns_white(self):
        import library_photos
        from PIL import Image
        os.makedirs(os.path.join(library.ROOT, "Shed", "Clear", "source"), exist_ok=True)
        with open(os.path.join(library.ROOT, "Shed", "Clear", "source", "a.stl"), "w") as f:
            f.write("solid a\nendsolid a\n")
        raw = io.BytesIO()
        Image.new("RGBA", (20, 20), (0, 0, 0, 0)).save(raw, "PNG")
        got = library_photos.refs_add("Shed/Clear/source/a.stl", "clear.png", raw.getvalue())
        with Image.open(os.path.join(library.ROOT, got["items"][0]["path"])) as im:
            self.assertEqual(im.getpixel((5, 5)), (255, 255, 255))


class HugeModelAR(unittest.TestCase):
    def test_a_mesh_far_over_the_budget_is_thinned_first(self):
        import arscene
        import meshio
        import numpy as np
        x = np.linspace(0, 100, 101, dtype=np.float32)
        p = np.stack([*np.meshgrid(x, x), np.zeros((101, 101), np.float32)], -1)
        a, b, c, d = p[:-1, :-1], p[:-1, 1:], p[1:, :-1], p[1:, 1:]
        tris = np.concatenate([np.stack([a, b, d], 2).reshape(-1, 3, 3), np.stack([a, d, c], 2).reshape(-1, 3, 3)])
        with mock.patch.object(meshio, "simplify", wraps=meshio.simplify) as thin:
            arscene.build_glb([{"tris": tris}], max_faces=2000)
        self.assertEqual(thin.call_args_list[0].args[2], 4000)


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


class SpoolGramsLeft(unittest.TestCase):
    def test_more_than_the_spool_holds_is_refused_and_nothing_is_saved(self):
        fil = store.FILAMENT_STORE
        fil.edit({"op": "add", "row": {"colour": "Red", "hex": "#CC0000", "spool": "1 kg", "left_g": 500}})
        self.addCleanup(os.remove, fil.path)

        def save(**row):
            cur = fil.parse()[0][0]
            fil.edit({"op": "save", "line": cur["line"], "was": {"colour": "Red", "hex": cur["hex"]},
                      "row": {"colour": "Red", "hex": "#CC0000", "spool": "1 kg", **row}})

        with open(fil.path, encoding="utf-8") as f:
            before = f.read()
        for row in ({"left_g": 5000000}, {"left_g": 900, "spool": "250 g"}, {"left_g": 60000, "spool": ""}):
            with self.assertRaisesRegex(store.ValidationError, "more than"):
                save(**row)
        with open(fil.path, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)
        for row in ({"left_g": 1040}, {"left_g": 900, "spool": "250 g x 4"}, {"left_g": 2900, "full_g": 3000},
                    {"left_g": 800, "spool": "1 kg refill"}):
            save(**row)
            self.assertEqual(int(fil.parse()[0][0]["left_g"]), row["left_g"])


class CopiesMarkedByHand(unittest.TestCase):
    def test_plus_one_and_the_status_menu_take_grams_and_give_them_back(self):
        os.makedirs(os.path.join(os.environ["PRINTS_ROOT"], "Things"), exist_ok=True)
        with open(os.path.join(os.environ["PRINTS_ROOT"], "Things", "b.stl"), "w", encoding="utf-8") as f:
            f.write("solid b\nendsolid b\n")
        fil = store.FILAMENT_STORE
        fil.edit({"op": "add", "row": {"colour": "Red", "hex": "#CC0000", "left_g": 500}})
        self.addCleanup(os.remove, fil.path)
        item = queue_items.q_add({"path": "Things/b.stl", "copies": 3, "colours": [{"hex": "#CC0000"}],
                                  "estimate": {"grams": 30, "minutes": 9}})
        self.addCleanup(queue_items.q_delete, item["id"])
        change = lambda body: queue_items.q_change(item["id"], body)  # noqa: E731
        left = lambda: int(fil.parse()[0][0]["left_g"])  # noqa: E731

        got = change({"done": 1})
        self.assertEqual((left(), got["log"][-1]["note"]), (470, "Printed (marked by hand)."))
        change({"done": -1})
        self.assertEqual((left(), change({"done": 1})["copies_done"], left()), (500, 1, 470))
        change({"status": "printed"})                      # the two copies not counted yet
        self.assertEqual(left(), 410)
        change({"status": "printed"})
        self.assertEqual(left(), 410)
        change({"status": "queued"})
        self.assertEqual(left(), 470)
        change({"done": 2})
        change({"status": "printed"})                      # all counted with +1 already
        self.assertEqual(left(), 410)
        change({"status": "queued"})
        self.assertEqual(left(), 410)
        change({"done": -2})
        change({"status": "printed"})
        change({"done": -1})                               # the +1 copy goes back, then the two from the menu
        change({"status": "queued"})
        self.assertEqual(left(), 500)


class PrinterJobAfterPlusOne(unittest.TestCase):
    def setUp(self):
        os.makedirs(os.path.join(os.environ["PRINTS_ROOT"], "Things"), exist_ok=True)
        with open(os.path.join(os.environ["PRINTS_ROOT"], "Things", "c.stl"), "w", encoding="utf-8") as f:
            f.write("solid c\nendsolid c\n")
        self.fil = store.FILAMENT_STORE
        self.fil.edit({"op": "add", "row": {"colour": "Red", "hex": "#CC0000", "left_g": 500}})
        self.addCleanup(os.remove, self.fil.path)

    def add(self, copies, colours=({"hex": "#CC0000"},)):
        item = queue_items.q_add({"path": "Things/c.stl", "copies": copies, "colours": list(colours), "gcode": "c.gcode",
                                  "estimate": {"grams": 30, "minutes": 9}})
        self.addCleanup(queue_items.q_delete, item["id"])
        later = time.time() + 120       # the queue's times are to the minute: the job ends well after the item was added
        job = {"job_id": item["id"], "filename": "c.gcode", "status": "completed", "end_time": later,
               "print_duration": 60, "metadata": {"filament_weight_total": 32}}
        return item["id"], job

    def get(self, qid):
        return next(it for it in queue_items.q_list()["items"] if it["id"] == qid)

    def left(self):
        return int(self.fil.parse()[0][0]["left_g"])

    def read(self, job, after=0):
        printer.mark_finished([dict(job, job_id=f"{job['job_id']}{after}", end_time=job["end_time"] + after)],
                              queue_items.q_change)

    def marked(self, qid, body, job):
        with mock.patch("time.time", return_value=job["end_time"] + 10):
            queue_items.q_change(qid, body)

    def test_the_job_settles_the_marked_copy_and_a_second_print_counts(self):
        qid, job = self.add(3)
        self.marked(qid, {"done": 1}, job)
        self.read(job)
        got = self.get(qid)
        self.assertEqual((got["copies_done"], self.left()), (1, 468))       # the printer's own grams, once
        self.assertEqual(sum(e.get("outcome") == "printed" for e in got["log"]), 1)
        self.read(job, after=3600)
        self.assertEqual((self.get(qid)["copies_done"], self.left()), (2, 436))

    def test_the_only_copy_and_the_status_menu(self):
        for body in ({"done": 1}, {"status": "printed"}):
            before = self.left()
            qid, job = self.add(1)
            self.marked(qid, body, job)
            self.read(job)
            got = self.get(qid)
            self.assertEqual((got["copies_done"], got["status"], got["jobs"], self.left()),
                             (1, "printed", [qid + "0"], before - 32), body)

    def test_a_copy_that_took_nothing_off_a_spool_is_settled_too(self):
        qid, job = self.add(3, colours=())
        self.marked(qid, {"done": 1}, job)
        self.read(job)
        self.assertEqual(self.get(qid)["copies_done"], 1)

    def test_a_mark_taken_back_settles_nothing(self):
        qid, job = self.add(3)
        self.marked(qid, {"done": 1}, job)
        self.marked(qid, {"done": -1}, job)
        self.read(job)
        self.assertEqual((self.get(qid)["copies_done"], self.left()), (1, 468))


    def test_a_copy_changed_to_failed_stays_failed_when_its_job_is_read(self):
        for body in ({"done": 1}, {"outcome": "printed"}, {"status": "printed"}):
            before = self.left()
            qid, job = self.add(1)
            self.marked(qid, body, job)
            self.marked(qid, {"outcome": "failed", "relabel": True}, job)
            self.read(job)
            got = self.get(qid)
            self.assertEqual(([e["outcome"] for e in got["log"] if e.get("outcome")], got["outcome"], got["copies_done"],
                              got["status"] == "printed", self.left()), (["failed"], "failed", 0, False, before - 32), body)

    def test_how_did_it_end_counts_once_with_its_job(self):
        for colours in (({"hex": "#CC0000"},), ()):
            before = self.left()
            qid, job = self.add(3, colours=colours)
            self.marked(qid, {"outcome": "printed"}, job)
            self.read(job)
            got = self.get(qid)
            self.assertEqual((got["copies_done"], sum(e.get("outcome") == "printed" for e in got["log"]), self.left()),
                             (1, 1, before - (32 if colours else 0)))
            self.read(job, after=3600)
            self.assertEqual(self.get(qid)["copies_done"], 2)


class FileReplacedInPlace(unittest.TestCase):
    def test_its_estimate_is_worked_out_again(self):
        path = os.path.join(os.environ["PRINTS_ROOT"], "Things", "d.gcode")
        os.makedirs(os.path.dirname(path), exist_ok=True)

        def write_gcode(grams):
            with open(path, "w", encoding="utf-8") as f:
                f.write("G1 X1\n; estimated printing time (normal mode) = 10m 0s\n"
                        f"; total filament used [g] = {grams}\n")

        write_gcode(5)
        item = queue_items.q_add({"path": "Things/d.gcode"})
        self.addCleanup(queue_items.q_delete, item["id"])
        self.assertEqual(item["estimate"]["grams"], 5)
        write_gcode(125)
        got = next(it for it in queue_items.q_list()["items"] if it["id"] == item["id"])
        self.assertEqual(got["estimate"]["grams"], 125)


class PageDetails(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(os.path.dirname(server.__file__), "static", name), encoding="utf-8") as f:
            return f.read()

    def test_a_camera_that_answers_nothing_shows_no_broken_picture(self):
        self.assertIn('<img id="pstripCam" alt="" hidden>', self.read("index.html"))
        self.assertIn("shot.onerror = () => { shot.hidden = true; };", self.read("js/printer.js"))

    def test_a_long_spool_name_wraps_instead_of_running_under_the_buttons(self):
        self.assertRegex(self.read("css/06-filaments.css"), r"\.frow b \{[^}]*overflow-wrap: anywhere")

    def test_search_results_drop_the_folder_buttons(self):
        search = self.read("js/browse.js").split("export async function runSearch(", 1)[1]
        self.assertIn("for (const id of ['renBtn', 'moveBtn', 'delBtn']) $(id).hidden = true;",
                      search.split("const t = ++listToken;", 1)[0])

    def test_the_colour_picker_shows_whole_spool_names(self):
        css = self.read("css/09-viewer.css")
        self.assertIn(".chip span { max-width: 100%;", css)
        self.assertNotRegex(css, r"(\.chip span|#cname) \{[^}]*ellipsis")

    def test_sorting_and_flat_view_keep_packs_pictures_and_other_files(self):
        js = self.read("js/browse.js")
        grid = js[js.index("async function showGrid("):js.index("async function searchGrid(")]
        for part in ("!tbNarrowed(false) && (!tb.flat || !data.total)", "gridRest(path, plain, data, tb.flat)",
                     "packSection(rest.archives", "pictureSection(rest.pictures)", "fileRows(rest.files)"):
            self.assertIn(part, grid)

    def test_the_selection_bar_keeps_its_labels_and_count_readable(self):
        self.assertIn("#selbar .mini { flex: 1 1 28%;", self.read("css/13-toolbar.css"))
        css = self.read("css/12-cards-tags-planner.css")
        self.assertIn("#selCount { flex: 1 0 auto;", css)
        self.assertIn("width: max-content;", css)

    def test_add_files_stays_on_a_tablet_with_the_details_panel_open(self):
        self.assertRegex(self.read("details.css"),
                         r"max-width: 1299px\) \{\s*body\.dp-on \.add-label \{ display: none; \}")

    def test_the_selection_bar_stays_out_from_under_the_details_panel(self):
        self.assertRegex(self.read("details.css"), r"body\.dp-on #selbar \{ left: [^}]*var\(--dp-w\)")

    def test_closing_the_welcome_card_brings_back_the_empty_library_text(self):
        js = self.read("js/welcome.js")
        self.assertIn("e.hidden = true;", js)
        self.assertIn("e.hidden = false;", js)
        self.assertNotIn("e.remove()", js)

    def test_try_with_no_file_name_says_so(self):
        self.assertIn("Type a file name first.", self.read("js/setup.js"))

    def test_queue_and_history_on_a_phone_and_a_wide_screen(self):
        css = self.read("css/05-queue.css")
        self.assertIn(".qlpick { max-width: 100%;", css)
        self.assertIn("min-width: 0; max-width: 220px", css)
        self.assertIn("border-block: 6px solid transparent", css)
        self.assertIn("#histBody > :is(.hdtop, .hmonth) { grid-column: 1 / -1; }", self.read("css/10-dialogs-desktop.css"))
        js = self.read("js/queue.js")
        self.assertLess(js.index("each · ${Math.round"), js.index("if it starts now, done about ${doneAt"))


class ListFolderAndGcodeFaults(unittest.TestCase):
    def _page(self, name):
        with open(os.path.join(os.path.dirname(__file__), "..", "app", "static", name), encoding="utf-8") as f:
            return f.read()

    def test_back_to_search_results_keeps_the_place(self):
        self.assertIn("y: window.scrollY, n:", self._page("app.js"))
        self.assertIn("await runSearch({ y, n });", self._page("app.js"))
        page = self._page("js/browse.js")
        self.assertIn("data.items.length < back.n", page)
        self.assertEqual(page.count("window.scrollTo(0, back?.y || 0);"), 2)

    def test_an_added_folder_whose_drive_is_gone_says_so(self):
        import sources
        other = tempfile.mkdtemp(dir=_TMP)
        with mock.patch.object(library, "sources_changed"):
            sid = sources.add({"name": "Gone drive", "path": other})[1]["source"]["id"]
            self.addCleanup(sources.reload)
            self.addCleanup(sources.remove, sid)
            os.rmdir(other)
            for ask in (library.list_dir, library.grid):
                for path in ("Gone drive", "Gone drive/Sub"):
                    with self.assertRaises(NotFound) as e:
                        ask(path)
                    self.assertEqual(e.exception.code, "source_gone")
                    self.assertIn("drive or share", str(e.exception))

    def test_a_silent_gcode_file_with_a_size_is_explained(self):
        page = self._page("js/gcodesheet.js")
        self.assertNotIn("!dl.children.length", page)
        self.assertIn("const silent = !f.time && !f.grams", page)

    def test_keeping_what_silent_files_say_counts_no_change(self):
        import credits
        paths = ["a.stl", "b.stl"]
        out = credits.change({"paths": paths, "keep": True}, lambda p: True)
        self.assertEqual(out["changed"], 0)
        self.assertIn("bodyJson.keep && !r.changed", self._page("js/credits.js"))

    def test_a_job_with_no_colour_and_no_listed_spool_names_the_head_once(self):
        os.makedirs(os.path.join(os.environ["PRINTS_ROOT"], "Cat", "Proj"), exist_ok=True)
        open(os.path.join(os.environ["PRINTS_ROOT"], "Cat", "Proj", "bare.stl"), "wb").close()
        for heads in ([{"head": 1, "present": True, "hex": "#123456", "type": "PLA"}], []):
            with mock.patch.object(queue_send, "printer_loaded", return_value={"heads": heads}), \
                    mock.patch.object(queue_send, "_spool_row", return_value={}), \
                    mock.patch.object(queue_send.settings, "is_filed", return_value=True):
                plan = queue_send.send_plan({"path": "Cat/Proj/bare.stl"})
            self.assertEqual((plan["colour_name"], plan["gcode"], plan["project_name"]),
                             ("", "bare_SMOOTH.gcode", "bare (U1 slot 1, SMOOTH plate).3mf"))


@unittest.skipUnless(shutil.which("node"), "needs node")
class SortedFolder(unittest.TestCase):
    """What the page adds to a sorted folder, worked out by its own function from the server's two answers."""

    @classmethod
    def setUpClass(cls):
        root = os.environ["PRINTS_ROOT"]
        for name in ("Toys/Boat/hull.stl", "Toys/Boat/photos/a.jpg", "Toys/Car/files/car.stl", "Toys/Car/files/pic.jpg",
                     "Shelf/Robot/source/arm.stl", "Shelf/Robot/photos/b.jpg"):
            os.makedirs(os.path.dirname(os.path.join(root, name)), exist_ok=True)
            with open(os.path.join(root, name), "wb") as f:
                f.write(b"x")
        os.makedirs(os.path.join(root, "Toys", "New project"))
        with zipfile.ZipFile(os.path.join(root, "Toys", "pack.zip"), "w") as z:
            z.writestr("kit/part.stl", "x")
            z.writestr("kit/p.jpg", "x")
        library.build_index()

    def rest(self, path):
        plain, data = library.list_dir(path), library.grid(path, sort="size")
        with open(os.path.join(os.path.dirname(server.__file__), "static", "js", "browse.js"), encoding="utf-8") as f:
            fn = re.search(r"^export (function gridRest\(.*?^})", f.read(), re.M | re.S).group(1)
        js = fn + "\nconsole.log(JSON.stringify(gridRest(...JSON.parse(process.argv[1]), false)))"
        out = subprocess.run(["node", "-e", js, json.dumps([path, plain, data])], capture_output=True, text=True, check=True)
        return {k: [x["name"] for x in v] for k, v in json.loads(out.stdout).items()}

    def test_folders_without_models_stay(self):
        self.assertEqual(self.rest("Toys")["folders"], ["New project"])
        self.assertEqual(self.rest("Toys/Boat")["folders"], ["photos"])
        self.assertEqual(self.rest("Shelf/Robot")["folders"], ["photos"])

    def test_files_one_level_down_stay_inside_their_folder(self):
        for path in ("Toys/Car", "Toys/pack.zip"):
            self.assertEqual(self.rest(path), {"folders": [], "archives": [], "pictures": [], "files": []}, path)


@unittest.skipUnless(shutil.which("node"), "needs node")
class LibraryPageTest(unittest.TestCase):
    """Small functions of the library pages, run as they are written."""

    def run_js(self, file, name, args, before=""):
        with open(os.path.join(os.path.dirname(server.__file__), "static", "js", file), encoding="utf-8") as f:
            fn = re.search(r"^export (function %s\(.*?^})" % name, f.read(), re.M | re.S).group(1)
        js = before + fn + "\nconsole.log(JSON.stringify(%s(...JSON.parse(process.argv[1]))))" % name
        out = subprocess.run(["node", "-e", js, json.dumps(args)], capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_details_of_a_found_file_name_its_format_and_size(self):
        stub = "const fmtSize = (n) => n + ' B';\n"
        facts = lambda *a: self.run_js("details.js", "factsOf", list(a), stub)
        self.assertEqual(facts("Toys/Car/car.stl", "Toys/Car", "84"), ["STL", "84 B"])
        self.assertEqual(facts("Toys/Car/car.stl", "STL \u00b7 12 KB", None), ["STL", "12 KB"])
        self.assertEqual(facts("Toys/Car/car.3mf", "Toys/Car", None), ["3MF", ""])

    def test_the_search_answers_with_each_files_size(self):
        os.makedirs(os.path.join(os.environ["PRINTS_ROOT"], "Sized", "Cog"), exist_ok=True)
        with open(os.path.join(os.environ["PRINTS_ROOT"], "Sized", "Cog", "sizedcog.stl"), "wb") as f:
            f.write(b"xyz")
        library.build_index()
        self.assertEqual([r.get("size") for r in library.search("sizedcog") if r["kind"] == "model"], [3])

    def test_the_selection_bar_counts_what_is_no_longer_listed(self):
        self.assertEqual(self.run_js("tags.js", "selText", [["a", "b"], ["b", "c"]]), "2 selected, 1 not shown")
        self.assertEqual(self.run_js("tags.js", "selText", [["a"], ["a"]]), "1 selected")

    def test_folders_without_models_take_their_place_by_name(self):
        rows = self.run_js("browse.js", "folderRows", [[{"name": "bins"}, {"name": "Stand"}], [{"name": "Old"}]])
        self.assertEqual([r["name"] for r in rows], ["bins", "Old", "Stand"])

    def test_a_folder_that_is_not_there_offers_no_folder_buttons(self):
        with open(os.path.join(os.path.dirname(server.__file__), "static", "js", "browse.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertEqual(js.count("crumbs(path, e.notFound);"), 2)
        self.assertIn("const target = gone ? '' : currentFolderTarget(path);", js)


class SheetNamesTest(unittest.TestCase):
    """A list's name on its PDF sheet, and as the name of the files it downloads as."""

    def test_letters_keep_their_shape_in_names(self):
        import names
        import pdflib
        self.assertEqual(pdflib.drawable("Święta mała łódź Đorđe ışık é ø"), "Swieta mala lódz Dorde isik é ø")
        self.assertEqual(pdflib.drawable("5½″ × 3′"), "5½\" × 3'")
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


class OddNames(unittest.TestCase):
    """File names from old computers, and accents written the way a Mac writes them."""

    def setUp(self):
        import library
        self.root = os.environ["PRINTS_ROOT"]
        self.dir = os.path.join(self.root, "Shelf", "Odd", "source")
        os.makedirs(self.dir)
        self.library = library

    def tearDown(self):
        shutil.rmtree(os.path.join(self.root, "Shelf"))
        self.library.build_index()

    def put(self, name, body=b"solid x\nendsolid x\n"):
        with open(os.path.join(os.fsencode(self.dir), name if isinstance(name, bytes) else os.fsencode(name)), "wb") as f:
            f.write(body)

    def test_a_name_that_is_not_utf8_does_not_stop_its_folder(self):
        import filer
        import scanner
        self.put(b"caf\xe9.stl")
        self.put("good.stl")
        os.makedirs(os.path.join(os.fsencode(self.dir), b"d\xe9j\xe0"))
        self.library.build_index()
        got = self.library.list_dir("Shelf/Odd/source")
        self.assertEqual([m["name"] for m in got["models"]], ["good.stl"])
        self.assertEqual(got["folders"], [])
        json.dumps([got, self.library.recent(), self.library.search("odd"), self.library.grid(flat=True)],
                   ensure_ascii=False).encode()
        left = [i["path"] for i in scanner.issues()["items"]]
        self.assertIn("Shelf/Odd/source/caf\ufffd.stl", left)
        self.assertIn("Shelf/Odd/source/d\ufffdj\ufffd", left)
        top = os.path.join(os.fsencode(self.root), b"\xe9.stl")
        with open(top, "wb") as f:
            f.write(b"solid x\nendsolid x\n")
        self.addCleanup(os.remove, top)
        self.assertEqual(filer.pending(self.root, os.environ["PRINTS_DATA"]), [])
        json.dumps(self.library.list_dir(""), ensure_ascii=False).encode()

    def test_a_file_with_such_a_name_in_a_pack_opens(self):
        import tarfile
        with tarfile.open(os.path.join(self.dir, "old.tar"), "w", encoding="latin-1", format=tarfile.GNU_FORMAT) as t:
            info = tarfile.TarInfo("caf\xe9.stl")
            info.size = 5
            t.addfile(info, io.BytesIO(b"solid"))
        got = self.library.list_dir("Shelf/Odd/source/old.tar")["models"]
        self.assertEqual([m["name"] for m in got], ["caf\ufffd.stl"])
        self.assertEqual(self.library.read_bytes(got[0]["path"]), b"solid")

    def test_search_finds_an_accent_written_either_way(self):
        import wishes
        self.put(unicodedata.normalize("NFD", "\xe9tui.stl"))
        self.put("caf\xe9.stl")
        self.library.build_index()
        for q in ("\xe9tui", "caf\xe9"):
            for form in ("NFC", "NFD"):
                word = unicodedata.normalize(form, q)
                self.assertEqual(len(self.library.search(word)), 1, (q, form))
                self.assertEqual(self.library.grid(flat=True, q=word)["total"], 1, (q, form))
                self.assertEqual(wishes.models(word)["total"], 1, (q, form))

    def test_a_damaged_pack_says_so(self):
        self.put("bad.zip", b"not a zip")
        with self.assertRaises(server.AppError) as e:
            self.library.list_dir("Shelf/Odd/source/bad.zip")
        self.assertEqual((str(e.exception), e.exception.code), ("The zip is damaged and can't be opened.", "bad_archive"))


class RestoreIntoRunningSite(unittest.TestCase):
    """A restore reaches what the running site keeps in memory, and keeps this site's own keys."""

    def test_extra_folders_and_scan_choices_come_back_at_once(self):
        import scanner
        import sources
        extra = os.path.join(_TMP, "extra")
        os.makedirs(extra, exist_ok=True)
        write("sources.json", {"sources": [{"id": "s1", "name": "Second", "path": extra, "on": True}]})
        write("scan_issues.json", {"ignored": {"A/x.stl": "1-2"}})
        write("scan_state.json", {"paused": True})
        made = backup.create("manual")["name"]
        for n in ("sources.json", "scan_issues.json", "scan_state.json"):
            os.remove(os.path.join(os.environ["PRINTS_DATA"], n))
        sources.reload()
        scanner.reload()
        self.assertEqual((sources.extras(), scanner.paused()), ([], False))
        try:
            backup.restore({"name": made})
            self.assertEqual([s["name"] for s in sources.extras()], ["Second"])
            self.assertTrue(scanner.paused())
            self.assertEqual(scanner._ignored_map(), {"A/x.stl": "1-2"})
        finally:
            for n in ("sources.json", "scan_issues.json", "scan_state.json"):
                os.remove(os.path.join(os.environ["PRINTS_DATA"], n))
            sources.reload()
            scanner.reload()

    def test_the_key_of_the_ai_address_stays(self):
        import settings
        had = settings.load()
        self.addCleanup(settings._save, dict(had))
        settings._save({"siteUrl": "http://old.example"})
        before_ai = backup.create("manual")["name"]
        settings.update({"ai": {"on": True, "url": "http://ai.example/v1", "model": "m", "api_key": "k1"}})
        made = backup.create("manual")["name"]
        backup.restore({"name": made})
        self.assertEqual(settings.ai()["api_key"], "k1")
        undo = backup.restore({"name": before_ai})["before"]
        self.assertFalse(settings.ai()["on"])
        self.assertEqual(settings.ai()["api_key"], "")
        backup.restore({"name": undo})
        self.assertEqual(settings.ai()["api_key"], "k1")
        settings.update({"ai": {"url": "http://other.example/v1", "api_key": "k2"}})
        backup.restore({"name": made})          # a key is never used for another address
        self.assertEqual((settings.ai()["url"], settings.ai()["api_key"]), ("http://ai.example/v1", ""))

    def test_a_folder_just_added_is_waiting_until_it_is_read(self):
        import sources
        other = tempfile.mkdtemp(dir=_TMP)
        with mock.patch.object(library, "sources_changed"):
            st, out = sources.add({"name": "Just added", "path": other})
            sid = out["source"]["id"]
            self.addCleanup(sources.reload)
            self.addCleanup(sources.remove, sid)
            self.assertEqual((st, out["source"]["state"]), (201, "waiting"))
            sources.read_done(sid, 3)
            self.assertEqual(sources._entry(sources.get(sid))["state"], "ok")
            sources.change(sid, {"on": False})
            self.assertEqual(sources.change(sid, {"on": True})[1]["source"]["state"], "waiting")

    def test_a_broken_amf_says_it_is_damaged(self):
        import meshio
        with self.assertRaises(meshio.MeshError) as e:
            meshio.read_mesh(b'<amf><object id="1">', ".amf")
        self.assertEqual(str(e.exception), meshio.DAMAGED)


class SixSmallFaults(unittest.TestCase):
    def test_an_oddly_typed_spool_field_keeps_every_spool(self):
        import spoolman
        odd = [{"id": 1, "filament": {"name": 7, "material": ["PLA"], "color_hex": 123456, "vendor": "Acme"},
                "comment": {"a": 1}}, {"id": 2, "filament": "PLA"}, {"id": 3, "filament": {"name": "Red"}}]
        with mock.patch.object(spoolman, "url", return_value="http://spools.example"), \
                mock.patch.object(spoolman, "_get_spools", return_value=odd):
            rows, msg = spoolman.spools(fresh=True)
        spoolman.forget()
        self.assertEqual(([r["spool"] for r in rows], msg), (["#1", "#2", "#3"], ""))
        self.assertEqual((rows[0]["colour"], rows[0]["material"], rows[0]["brand"], rows[2]["colour"]),
                         ("7", "", "", "Red"))

    def test_a_send_the_helper_lost_says_so_and_is_not_sent_again(self):
        import queue_send
        self.addCleanup(queue_send.QUEUE_STORE.save, queue_send.QUEUE_STORE.load())
        queue_send.QUEUE_STORE.save({"version": 1, "items": [{"id": "0000abcd", "sending": {"job": "send-1"}}]})
        with mock.patch.object(queue_send.estimate, "result", return_value=None), \
                mock.patch.object(queue_send.estimate, "configured", return_value=True), \
                mock.patch.object(queue_send.estimate, "submit_send") as again, \
                mock.patch.object(queue_send, "SEND_POLL_S", 0), mock.patch.object(queue_send, "SEND_LOST_S", 0), \
                mock.patch.object(queue_send, "q_change") as change:
            queue_send._send_watch("0000abcd", "send-1")
        self.assertNotIn("sending", queue_send.QUEUE_STORE.load()["items"][0])
        self.assertIn("did not go out", change.call_args[0][1]["info"])
        again.assert_not_called()

    def test_a_tag_past_the_limit_is_said(self):
        import tags
        self.addCleanup(tags.TAG_STORE.save, tags.TAG_STORE.load())
        full = [f"t{i}" for i in range(tags.MAX_TAGS)]
        tags.TAG_STORE.save({"version": 1, "paths": {"a.stl": full}, "orphaned": []})
        out = tags.change_tags({"paths": ["a.stl"], "add": ["one more"]}, lambda p: True)
        self.assertEqual(out["items"][0]["own"], full)
        self.assertIn("40 tags", out["message"])
        self.assertNotIn("message", tags.change_tags({"paths": ["a.stl"], "add": ["T1"]}, lambda p: True))

    def test_a_cut_off_stl_is_known_as_one(self):
        import meshio
        import struct
        facet = struct.pack("<12fH", *([0.0] * 3 + [0, 0, 0, 1, 0, 0, 0, 1, 0]), 0)
        whole = b"\0" * 80 + struct.pack("<I", 4) + facet * 4
        self.assertFalse(meshio.cut_off(whole, ".stl"))
        self.assertTrue(meshio.cut_off(whole[:-70], ".stl"))
        text = (b"solid x\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\n"
                b"endloop\nendfacet\n")
        self.assertTrue(meshio.cut_off(text, ".stl"))
        self.assertFalse(meshio.cut_off(text + b"endsolid x\n", ".stl"))
        mesh = meshio.encode(*meshio.read_mesh(whole[:-70], ".stl"), 2, cut=True)
        self.assertIn(b'"cut": true', mesh)

    def test_a_file_with_no_model_says_one_plain_line(self):
        import dupes
        import io
        import meshio
        import zipfile
        empty3mf = io.BytesIO()
        with zipfile.ZipFile(empty3mf, "w") as z:
            z.writestr("3D/3dmodel.model", "<model><resources/><build/></model>")
        for data, ext in ((b"", ".3mf"), (b"", ".stl"), (b"v 0 0 0\n", ".obj"), (b"solid x\nendsolid x\n", ".stl"),
                          (empty3mf.getvalue(), ".3mf")):
            with self.assertRaises(meshio.MeshError) as e:
                meshio.read_mesh(data, ext)
            self.assertEqual((str(e.exception), dupes._reason(e.exception)), (meshio.NO_MODEL,) * 2, (ext, data[:20]))


class DoorSendAndFiling(unittest.TestCase):
    AGENT = {"id": "a1", "name": "helper", "perms": ["queue", "lists"], "mode": "trusted"}

    def setUp(self):
        self.root = os.environ["PRINTS_ROOT"]
        os.makedirs(os.path.join(self.root, "Cat", "Proj"), exist_ok=True)
        with open(os.path.join(self.root, "Cat", "Proj", "part.stl"), "wb") as f:
            f.write(b"solid x\nendsolid x\n")
        had = store.QUEUE_STORE.load()
        self.addCleanup(store.QUEUE_STORE.save, had)

    def tool(self, name, args):
        res = mcp.call_tool(self.AGENT, name, args)
        return res.get("isError", False), res["content"][0]["text"]

    def test_a_note_left_out_does_not_empty_the_note(self):
        it = queue_items.q_add({"path": "Cat/Proj/part.stl", "note": "keep me"})
        self.assertTrue(self.tool("propose_note", {"queue_item": it["id"]})[0])
        self.assertEqual([x["note"] for x in store.QUEUE_STORE.load()["items"] if x["id"] == it["id"]], ["keep me"])

    def test_a_folder_is_not_a_job(self):
        n = len(store.QUEUE_STORE.load()["items"])
        with self.assertRaises(ValidationError):
            queue_items.q_add({"path": "Cat/Proj"})
        self.assertIn("folder", self.tool("propose_queue_add", {"path": "Cat"})[1])
        self.assertEqual(len(store.QUEUE_STORE.load()["items"]), n)

    def test_wrong_values_get_a_plain_line(self):
        n = len(store.QUEUE_STORE.load()["items"])
        for copies in (0, 2.7, float("inf")):
            err, said = self.tool("propose_queue_add", {"path": "Cat/Proj/part.stl", "copies": copies})
            self.assertTrue(err and said.startswith("Copies must"), said)
        err, said = self.tool("propose_tags", {"paths": ["Cat"], "add": {"a": 1}})
        self.assertTrue(err and said == "Give the tags as text.", said)
        self.assertFalse(self.tool("search_library", {"words": "part", "limit": float("inf")})[0])
        self.assertEqual(len(store.QUEUE_STORE.load()["items"]), n)

    def test_marked_printed_while_sliced_stays_printed(self):
        it = queue_items.q_add({"path": "Cat/Proj/part.stl"})
        q = store.QUEUE_STORE.load()
        row = next(x for x in q["items"] if x["id"] == it["id"])
        row.update(status="printed", sending={"job": "send-1", "t0": time.time()})
        store.QUEUE_STORE.save(q)
        done = {"ok": True, "grams": 5, "minutes": 9, "head": 1, "gcode": "part.gcode", "project": "p.3mf"}
        with mock.patch.object(queue_send, "estimate") as helper:
            helper.result.return_value = done
            queue_send._send_watch(it["id"], "send-1")
        row = next(x for x in store.QUEUE_STORE.load()["items"] if x["id"] == it["id"])
        self.assertEqual((row["status"], row.get("estimate"), row["gcode"]), ("printed", None, "part.gcode"))

    def test_an_upload_filed_meanwhile_is_refused_plainly(self):
        src = os.path.join(self.root, "twice.stl")
        open(src, "wb").close()

        class OtherWinsFirst:
            def __enter__(self):
                os.remove(src)

            def __exit__(self, *a):
                return False

        with mock.patch.object(filer, "_lock", OtherWinsFirst()), self.assertRaisesRegex(ValueError, "not an upload"):
            filer.file_one(self.root, os.environ["PRINTS_DATA"], "twice.stl", "Cat", targets={"Cat": ""})


class AskedTwice(unittest.TestCase):
    def test_the_same_wish_is_one_wish(self):
        import wishes
        path = "Toys/top.stl"
        self.addCleanup(wishes.WISH_STORE.save, wishes.WISH_STORE.load())
        with mock.patch.object(wishes, "shown", return_value={path: (0, "")}):
            for who in ("Sam", " sam ", "Kim"):
                wishes.add({"path": path, "who": who})
        self.assertEqual([w["who"] for w in wishes.WISH_STORE.load()["wishes"]], ["Sam", "Kim"])

    def test_a_file_listed_twice_in_a_catalog_is_one_part(self):
        import catalogs
        self.addCleanup(catalogs.STORE.save, catalogs.STORE.load())
        catalogs.STORE.save({"version": 1, "catalogs": [{"id": "0000abcd", "kind": "hand", "name": "Set",
                                                         "files": ["S/a.stl", "S/b.stl", "S/a.stl"]}]})
        with mock.patch.object(catalogs, "_names", return_value=("a.stl", "b.stl")):
            self.assertEqual(catalogs.live().cats["@catalog/0000abcd"]["parts"], ["S/a.stl", "S/b.stl"])


class OldFaults(unittest.TestCase):
    CORNERS = ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1))

    def threemf(self, name, unit, corners=CORNERS):
        v = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in corners)
        t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in ((0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)))
        with zipfile.ZipFile(os.path.join(os.environ["PRINTS_ROOT"], name), "w") as z:
            z.writestr("3D/3dmodel.model", f'<model unit="{unit}"><resources><object id="1"><mesh><vertices>{v}</vertices>'
                       f'<triangles>{t}</triangles></mesh></object></resources><build><item objectid="1"/></build></model>')

    def test_an_estimate_made_with_the_wrong_unit_is_worked_out_again(self):
        import estimate
        import queue_estimate
        out = tempfile.mkdtemp(dir=_TMP)
        for d in ("req", "done", "out"):
            os.mkdir(os.path.join(out, d))
        with mock.patch.object(estimate, "ESTIMATE_DIR", out), mock.patch.object(queue_estimate, "estimate", estimate), \
                mock.patch.object(estimate, "configured", return_value=True), \
                mock.patch.object(estimate, "available", return_value=True):
            for unit, state in (("inch", "pending"), ("millimeter", "ready")):
                name = f"old-{unit}.3mf"
                self.threemf(name, unit)
                old = estimate.job_id(f"{name}|{library.version_of(name)}", 100, "project")
                with open(os.path.join(out, "done", old + ".json"), "w") as f:
                    json.dump({"ok": True, "grams": 1}, f)
                got = queue_estimate.estimate_start(name, 100, "standard")
                self.assertEqual(got["state"], state, unit)
                self.assertEqual(queue_estimate.estimate_start(name, 100, "standard")["id"], got["id"])

    def test_ar_of_a_flat_model_says_what_is_wrong(self):
        import arscene
        import meshio
        import numpy as np
        with self.assertRaisesRegex(meshio.MeshError, "all its triangles are flat"):
            arscene.build_both([{"tris": np.zeros((2, 3, 3), np.float32)}])

    def test_unknown_addresses_answer_in_plain_words(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        for path, status, words in (("/api/nothing", 404, "not_found"), ("/api", 404, "not_found"),
                                    ("/a%00b", 400, "zero byte"), ("/api/list?path=a%00b", 400, "zero byte")):
            with self.assertRaises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_port}{path}", timeout=10)
            self.assertEqual(err.exception.code, status, path)
            self.assertIn(words, err.exception.read().decode(), path)

    def test_a_host_name_that_cannot_be_encoded_was_not_reached(self):
        import notify
        with self.assertRaisesRegex(notify.SendError, "could not be reached"):
            notify._post("http://a..b/hook", b"{}", "application/json")


class BackupsHoldEverything(unittest.TestCase):
    """What a backup leaves out or writes over must not be lost by putting one back."""

    def put(self, rel, data):
        full = os.path.join(config.DATA, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.addCleanup(lambda: os.path.exists(full) and os.remove(full))
        return full

    @staticmethod
    def read(full):
        with open(full, "rb") as f:
            return f.read()

    def test_a_folder_named_like_a_secret_keeps_what_was_set_aside(self):
        for section in ("dismissed", "ignored", "asked"):
            self.assertEqual(backup.scrub({section: {"Games/Board Token": ["a.stl"]}, "api_key": "x"}),
                             {section: {"Games/Board Token": ["a.stl"]}})
            self.assertEqual(backup.keep_secrets({section: {}}, {section: {"Board Token": "1"}}), {section: {}})

    def test_a_restore_can_be_taken_back_whole(self):
        jpg = b"\xff\xd8\xff\xe0"
        info, cover = "timelapses/aaaaaaaa/info.json", "catalog-covers/" + "a" * 20 + ".jpg"
        self.put(info, {"keep": False})
        full = self.put(cover, jpg + b"old")
        with mock.patch.object(backup, "schedule", lambda: {"every": "off", "keep": 9, "pictures": False, "timelapses": False}):
            old = backup.create(pictures=True, timelapses=True)
            now = self.put(info, {"keep": True})
            self.put(cover, jpg + b"new")
            done = backup.restore({"name": old["name"]})
            self.assertEqual((json.loads(self.read(now)), self.read(full)), ({"keep": False}, jpg + b"old"))
            backup.restore({"name": done["before"]})
            self.assertEqual((json.loads(self.read(now)), self.read(full)), ({"keep": True}, jpg + b"new"))

    def test_a_backup_damaged_in_the_middle_says_so_and_is_not_kept(self):
        self.put("odd.json", {"n": [zlib.crc32(b"%d" % i) for i in range(2000)]})
        with open(backup.backup_path(backup.create()["name"]), "rb") as f:
            raw = f.read()
        at = raw.index(b"data/odd.json")
        for off in range(at + 40, at + 4000, 40):
            bad = bytearray(raw)
            bad[off] ^= 0xFF
            with self.assertRaisesRegex(ValidationError, "damaged"):
                backup.preview({"token": backup.receive(io.BytesIO(bad), len(bad))})
        self.assertEqual([n for n in os.listdir(backup.BACKUP_DIR) if n.startswith(".upload-")], [])


class ConvertLongNames(unittest.TestCase):
    def test_the_copy_of_a_long_name_fits_the_disk(self):
        import convert_write
        for stem in ("n" * 250, "Ж" * 125):
            name = os.path.basename(convert_write.default_out_path(f"/x/{stem}.3mf", {"printer": "Printer (0.4 nozzle)"}))
            self.assertLessEqual(len(name.encode()), 247)
            self.assertTrue(name.endswith(" (for Printer).3mf"), name)
        self.assertEqual(convert_write.default_out_path("/x/a.3mf", {"printer": "Printer"}), "/x/a (for Printer).3mf")


class QueueColoursAndMoves(unittest.TestCase):
    def test_a_queue_file_of_the_wrong_shape_is_read_as_damaged(self):
        for bad in ('{"version": 2, "items": null}', '{"items": [null]}', '{"items": [], "lists": [1]}',
                    '{"version": "2", "items": []}'):
            path = os.path.join(tempfile.mkdtemp(dir=_TMP), "queue.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write(bad)
            q = store.QueueStore(path, lambda: {"version": 2, "items": []})
            self.assertEqual(q.load()["items"], [], bad)
            q.save(q.load())
            kept = [n for n in os.listdir(os.path.dirname(path)) if ".damaged-" in n]
            self.assertEqual(len(kept), 1, bad)

    def test_an_empty_colour_keeps_its_slot(self):
        out = gcode.parse(b"; filament used [g] = 1,2,3\n; filament_colour = #FF0000;;#0000FF\n"
                          b"; filament_type = PLA;;PETG\n", b"")
        self.assertEqual([(f.get("colour"), f.get("type")) for f in out["filaments"]],
                         [("#FF0000", "PLA"), (None, None), ("#0000FF", "PETG")])

    def test_adding_a_file_just_moved_says_where_it_went(self):
        root = os.environ["PRINTS_ROOT"]
        for name in ("Moved/From/cube.stl", "Moved/To/other.stl"):
            os.makedirs(os.path.dirname(os.path.join(root, name)), exist_ok=True)
            with open(os.path.join(root, name), "wb") as f:
                f.write(b"x")
        mover.move({"paths": ["Moved/From/cube.stl"], "to": "Moved/To"})
        with self.assertRaisesRegex(NotFound, "moved to Moved/To"):
            queue_items.q_add({"path": "Moved/From/cube.stl"})
        with self.assertRaisesRegex(NotFound, "never.stl is not there"):
            queue_items.q_add({"path": "Moved/never.stl"})


class SwappedPack(unittest.TestCase):
    """A pack put in another's place by a copy that keeps dates."""

    def put(self, name, text):
        path = os.path.join(config.ROOT, "Swap", "pack.zip")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with zipfile.ZipFile(path, "w") as z:
            z.writestr(name, text)
        os.utime(path, (1_600_000_000, 1_600_000_000))
        time.sleep(0.05)     # change times move in small steps

    def test_new_contents_show_and_an_unchanged_pack_is_read_once(self):
        seen = []
        for name, text in (("one.txt", "first"), ("two.txt", "other"), ("three.txt", "a longer one")):
            self.put(name, text)
            self.assertEqual(library.read_bytes(f"Swap/pack.zip/{name}"), text.encode())
            seen.append(library.version_of("Swap/pack.zip"))
        self.assertEqual(len(set(seen)), 3, "what is kept by version is made again")
        reads = library.archive_index.cache_info().misses
        library.read_bytes("Swap/pack.zip/three.txt")
        self.assertEqual(library.archive_index.cache_info().misses, reads)
        self.assertTrue(config.same_version("1600000000-9", "1600000000-9-5"), "saved before: not redone")
        self.assertFalse(config.same_version("1600000000-9-4", "1600000000-9-5"))


if __name__ == "__main__":
    unittest.main()
