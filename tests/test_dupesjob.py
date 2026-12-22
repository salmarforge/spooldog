"""Checks for app/dupesjob.py: what /api/dupes answers, one run at a time, pause and resume, a run the site
lost to a restart, hiding a group and bringing it back, which copy is kept (some groups are asked straight of
the picker, with copies that were never planted), why a file cannot be moved to the trash, and /api/delete
refusing a file that changed since the list was made.

Runs against an isolated temp PRINTS_ROOT/DATA/CACHE and an in-process ThreadingHTTPServer, on a small
made-up library planted on purpose: the same model in three projects, a copy inside a pack in its own
project, copies inside another project's pack (one model with no other copy, one re-exported as OBJ), a
copy of a model waiting in the print queue, a copy of a model already printed, two copies inside a
read-only library, one of that model's copies also outside it, a model re-exported as OBJ, and a pack that
cannot be opened. Thousands of ordinary models are planted with them so a run lasts long enough to be
stopped part way through."""
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import ThreadingHTTPServer

OLD_T = 1765000000.0        # fixed times: which copy is the oldest never depends on when the test ran
NEW_T = OLD_T + 3600.0


def _box(w, d, h):
    """A made-up closed box of these sizes. Every size used below is its own model, in bytes and as a mesh."""
    v = [(0, 0, 0), (w, 0, 0), (w, d, 0), (0, d, 0), (0, 0, h), (w, 0, h), (w, d, h), (0, d, h)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (2, 3, 7), (2, 7, 6), (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5)]
    return v, t


def _stl(v, t):
    """A made-up model as a binary STL."""
    out = [b"made-up test model".ljust(80, b"\x00"), struct.pack("<I", len(t))]
    for a, b, c in t:
        p, q, r = v[a], v[b], v[c]
        u = (q[0] - p[0], q[1] - p[1], q[2] - p[2])
        w = (r[0] - p[0], r[1] - p[1], r[2] - p[2])
        n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
        ln = (sum(x * x for x in n) ** 0.5) or 1.0
        out.append(struct.pack("<3f", *(x / ln for x in n)))
        for i in (a, b, c):
            out.append(struct.pack("<3f", *v[i]))
        out.append(struct.pack("<H", 0))
    return b"".join(out)


def _obj(v, t):
    """The same model as an OBJ: print files stand a model up on Z and OBJ on Y, so this is what an
    exporter of it writes."""
    out = [b"# made-up test model\n"]
    out += [b"v %.9g %.9g %.9g\n" % (x, z, -y) for x, y, z in v]
    out += [b"f %d %d %d\n" % (a + 1, b + 1, c + 1) for a, b, c in t]
    return b"".join(out)


def _zip(entries):
    """A zip with fixed dates, so the same input gives the same bytes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            zi = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, data)
    return buf.getvalue()


def _gid(paths):
    """What the contract says a group's id is: twelve hex of sha1 over its paths, sorted, one per line."""
    return hashlib.sha1("\n".join(sorted(paths)).encode("utf-8")).hexdigest()[:12]


TRAY = "Widgets/Tray/source/tray.stl"
TRAY_COPY = "Widgets/Tray/source/tray copy.stl"
TRAY_OBJ = "Widgets/Tray/source/tray reexport.obj"
TRAY_PACK = "Widgets/Tray/tray pack.zip/tray.stl"
CUP = "Gadgets/Cup/source/cup.stl"
CUP_KEPT = "Gadgets/Cup/source/cup spare.stl"
TIE_A = "Gadgets/Tie/source/aaa.stl"
TIE_B = "Gadgets/Tie/source/bbbbbbb.stl"
SHELF = "Library/Read-only shelf/Book A/source/shelf book.stl"
SHELF_COPY = "Spares/Shelf Spare/source/shelf book.stl"
SHELF_B = "Library/Read-only shelf/Book B/source/model b.stl"
SHELF_B_COPY = "Library/Read-only shelf/Book B/source/model b copy.stl"
QUEUED = "Gadgets/Queued model/source/queued.stl"
QUEUED_COPY = "Spares/Queue Spare/source/queued.stl"
SPARE_PACK = "Spares/Spare pack/spare parts.zip"
CLIP = "Gadgets/Clip/source/clip.stl"
CLIP_COPY = "Gadgets/Clip/source/clip copy.stl"
CLIP_PACK = "Spares/Spare pack/spare parts.zip/clip.stl"
BAG_CLIP = "Gadgets/Bag clip/source/bag clip.stl"
BAG_CLIP_PACK = "Spares/Spare pack/spare parts.zip/bag clip.stl"
EXPORT_OBJ = "Gadgets/Loose export/source/export obj.obj"
EXPORT_PACK = "Spares/Spare pack/spare parts.zip/export obj.stl"
PRINTED = "Gadgets/Printed model/source/printed.stl"
PRINTED_COPY = "Spares/Printed Spare/source/printed.stl"
TRAY_TURNED = "Spares/Tray Turned/source/tray turned.stl"
BROKEN_PACK = "Spares/broken pack.zip"
FILLER = 4000
OTHER_PACK_WHY = "A copy here is inside a pack in another project, which can only be moved to the trash as a whole"
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
FILE_KEYS = {"path", "bytes", "mtime", "in_pack", "deletable", "why_not"}
GROUP_KEYS = {"id", "tier", "label", "certain", "bytes", "files", "keep", "why"}
LIKELY_KEYS = {"moved": GROUP_KEYS | {"how"}, "shape": GROUP_KEYS | {"how", "score"}}


class DupesJobTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="spooldog-dupesjob-")
        cls.root = os.path.join(cls.tmp, "root")
        cls.data = os.path.join(cls.tmp, "data")
        cls.cache = os.path.join(cls.tmp, "cache")
        for d in (cls.root, cls.data, cls.cache, os.path.join(cls.cache, "thumbs"), os.path.join(cls.cache, "mesh")):
            os.makedirs(d, exist_ok=True)
        os.environ.update(PRINTS_ROOT=cls.root, PRINTS_DATA=cls.data, PRINTS_CACHE=cls.cache,
                          PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent", PRINTS_FILER="0", PRINTS_WARM="0")
        os.environ.pop("SPOOLDOG_DEMO", None)

        app_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app"))
        if app_dir not in sys.path:
            sys.path.insert(0, app_dir)

        import dupesjob
        import server
        cls.dupesjob, cls.server = dupesjob, server

        with open(os.path.join(cls.data, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"categories": [{"name": "Gadgets"}, {"name": "Widgets"}, {"name": "Spares"},
                                      {"name": "Library"}],
                       "protected": [{"path": "Library/Read-only shelf", "label": "Read-only shelf",
                                      "inbox": "_Unsorted uploads", "projects": "Library"}]}, f)
        with open(os.path.join(cls.data, "queue.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 2, "items": [{"id": "q-waiting", "path": QUEUED, "status": "queued"},
                                               {"id": "q-done", "path": PRINTED, "status": "printed"}]}, f)

        def put(rel, data, when=None):
            p = os.path.join(cls.root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)
            if when is not None:
                os.utime(p, (when, when))

        def model(w, d, h):
            return _stl(*_box(w, d, h))

        cls.put = staticmethod(put)
        tray, cup, tie = model(21, 22, 23), model(31, 32, 33), model(41, 42, 43)
        shelf, bookb = model(51, 52, 53), model(61, 62, 63)
        queued, printed = model(71, 72, 73), model(81, 82, 83)

        # one model three times over - loose, copied loose, and inside a pack - and again as an OBJ
        put(TRAY, tray, OLD_T)
        put(TRAY_COPY, tray, NEW_T)
        put(TRAY_OBJ, _obj(*_box(21, 22, 23)), NEW_T)
        put(TRAY_TURNED, model(22, 21, 23), NEW_T)          # the tray turned a quarter: only the same shape
        put("Widgets/Tray/tray pack.zip", _zip([("tray.stl", tray)]))
        # two loose copies: the older one is the copy to keep
        put(CUP, cup, NEW_T)
        put(CUP_KEPT, cup, OLD_T)
        # two loose copies of the same age: the shorter path is the copy to keep
        put(TIE_A, tie, OLD_T)
        put(TIE_B, tie, OLD_T)
        # a copy of a model from the read-only library, and a model whose only copies are inside it
        put(SHELF, shelf, OLD_T)
        put(SHELF_COPY, shelf, NEW_T)
        put(SHELF_B, bookb, OLD_T)
        put(SHELF_B_COPY, bookb, OLD_T)
        # a copy of a model waiting in the print queue, and a copy of one already printed
        put(QUEUED, queued, OLD_T)
        put(QUEUED_COPY, queued, NEW_T)
        put(PRINTED, printed, OLD_T)
        put(PRINTED_COPY, printed, NEW_T)
        # copies filed in a project, with copies of them inside another project's pack (which holds
        # other spares too): the only copies of one model, and a model whose copies differ in bytes
        clip, bagclip, exported, spare = model(212, 33, 9), model(157, 71, 126), model(48, 190, 63), model(9, 340, 17)
        put(CLIP, clip, OLD_T)
        put(CLIP_COPY, clip, NEW_T)
        put(BAG_CLIP, bagclip, OLD_T)
        put(EXPORT_OBJ, _obj(*_box(48, 190, 63)), OLD_T)
        put(SPARE_PACK, _zip([("bag clip.stl", bagclip), ("clip.stl", clip),
                              ("export obj.stl", exported), ("hinge.stl", spare)]))
        # a pack that cannot be opened
        put(BROKEN_PACK, b"this is not a zip at all, not even a little")
        # ordinary models, none of them a copy of another: enough of them that a run can be stopped mid-way
        for i in range(FILLER):
            put(f"Spares/Filler/source/f{i:04d}.stl", model(100 + i * 0.1, 20, 30), OLD_T + i)

        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.dupesjob._go.set()
        if cls.dupesjob._thread is not None:
            cls.dupesjob._thread.join(timeout=60)
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.dupesjob._go.set()
        self.dupesjob._thread = None
        self.dupesjob._STATE = None
        try:
            os.remove(os.path.join(self.data, "dupes.json"))
        except OSError:
            pass

    def tearDown(self):
        self.dupesjob._go.set()
        if self.dupesjob._thread is not None:
            self.dupesjob._thread.join(timeout=60)

    def req(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        hdrs = {}
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        return resp.status, json.loads(raw.decode("utf-8"))

    def get(self, path="/api/dupes"):
        st, body = self.req("GET", path)
        self.assertEqual(st, 200)
        return body

    def analyze(self):
        st, body = self.req("POST", "/api/dupes/analyze")
        self.assertEqual((st, body), (202, {"state": "running"}))
        return body

    def finish(self, timeout=300):      # a first scan signs every model (the shape tiers); a busy machine is slow
        end = time.time() + timeout
        while time.time() < end:
            body = self.get()
            if body["state"] == "done":
                return body
            if body["state"] == "failed":
                self.fail("the search stopped: " + str(body["message"]))
            time.sleep(0.01)
        self.fail("the run never finished")

    def scan(self):
        """Analyze and wait for the answer."""
        self.analyze()
        out = self.finish()
        for g in out["groups"]:
            self.assertEqual(set(g), LIKELY_KEYS.get(g["tier"], GROUP_KEYS))
            self.assertRegex(g["id"], r"^[0-9a-f]{12}$")
            for f in g["files"]:
                self.assertEqual(set(f), FILE_KEYS)
                self.assertRegex(f["mtime"], ISO)
        return out

    def group(self, out, *paths):
        """The one certain group holding all of these paths."""
        found = [g for g in out["groups"] if g["certain"] and set(paths) <= {f["path"] for f in g["files"]}]
        self.assertEqual(len(found), 1, "want one group with " + ", ".join(paths) + ", got " + str(len(found)))
        return found[0]

    def file(self, g, path):
        return next(f for f in g["files"] if f["path"] == path)

    def test_a_run_reports_the_library_and_every_group_it_found(self):
        self.assertEqual(self.get()["state"], "never")     # nothing has been asked for yet
        out = self.scan()
        self.assertEqual(out["state"], "done")
        self.assertEqual(out["done"], out["total"])
        self.assertGreater(out["total"], FILLER)
        self.assertRegex(out["started"], ISO)
        self.assertRegex(out["finished"], ISO)
        self.assertIsNone(out["message"])
        self.assertEqual(out["dismissed"], 0)
        self.assertTrue(out["groups"])
        self.assertLessEqual({"exact", "mesh"}, {g["tier"] for g in out["groups"]})

    def test_the_same_copies_are_reported_as_a_group_of_their_own_tier(self):
        out = self.scan()
        exact = self.group(out, TRAY, TRAY_COPY, TRAY_PACK)
        self.assertEqual(exact["tier"], "exact")
        self.assertEqual(exact["label"], "Exact copies")
        self.assertEqual({f["path"] for f in exact["files"]}, {TRAY, TRAY_COPY, TRAY_PACK})
        self.assertEqual(exact["bytes"], os.path.getsize(os.path.join(self.root, TRAY)))
        self.assertEqual(exact["id"], _gid([TRAY, TRAY_COPY, TRAY_PACK]))
        mesh = self.group(out, TRAY_OBJ)
        self.assertEqual(mesh["tier"], "mesh")
        self.assertEqual(mesh["label"], "Same model, another file")
        # byte copies inside a mesh group collapse to one representative, so this is the OBJ and one STL
        self.assertEqual(len(mesh["files"]), 2)
        self.assertIn(TRAY_OBJ, {f["path"] for f in mesh["files"]})
        self.assertGreater(mesh["bytes"], 0)

    def test_which_copy_is_kept_and_why(self):
        out = self.scan()
        # a copy inside a pack is kept even though the loose copy in the project is older
        g = self.group(out, TRAY, TRAY_COPY, TRAY_PACK)
        self.assertEqual(g["keep"], TRAY_PACK)
        self.assertEqual(g["why"], "Inside a pack")
        # otherwise it is the oldest copy
        g = self.group(out, CUP, CUP_KEPT)
        self.assertEqual(g["keep"], CUP_KEPT)
        self.assertEqual(g["why"], "Oldest copy")
        self.assertEqual(self.file(g, CUP)["mtime"], self._mtime(CUP))
        self.assertEqual(self.file(g, CUP_KEPT)["mtime"], self._mtime(CUP_KEPT))
        # and of two copies of the same age, the one with the shorter path
        g = self.group(out, TIE_A, TIE_B)
        self.assertEqual(g["keep"], TIE_A)
        self.assertEqual(g["why"], "Oldest copy")
        self.assertEqual(self.file(g, TIE_A)["mtime"], self.file(g, TIE_B)["mtime"])
        # when nothing in the group could be moved to the trash, no copy is picked
        g = self.group(out, SHELF_B, SHELF_B_COPY)
        self.assertIsNone(g["keep"])
        self.assertEqual(g["why"], "Nothing here can be moved to the trash")

    def test_a_pack_copy_in_another_project_is_not_the_copy_to_keep(self):
        out = self.scan()
        # the pack sits in a project of its own, so the copies filed in the model's own project are kept
        # and the pack copy stays where it is: a pack member only goes with its whole pack
        g = self.group(out, CLIP, CLIP_COPY, CLIP_PACK)
        self.assertEqual(g["tier"], "exact")
        self.assertEqual(g["keep"], CLIP)
        self.assertEqual(g["why"], "Filed copy")
        self.assertTrue(self.file(g, CLIP)["deletable"])
        self.assertTrue(self.file(g, CLIP_COPY)["deletable"])
        self.assertFalse(self.file(g, CLIP_PACK)["deletable"])
        self.assertEqual(self.file(g, CLIP_PACK)["why_not"], "Inside a pack")
        # a project's only model is never thrown away for a pack copy sitting in another project, and
        # nothing left here can be moved to the trash one by one: the group is shown without a recommendation
        g = self.group(out, BAG_CLIP, BAG_CLIP_PACK)
        self.assertTrue(g["certain"])
        self.assertIsNone(g["keep"])
        self.assertEqual(g["why"], OTHER_PACK_WHY)
        self.assertTrue(self.file(g, BAG_CLIP)["deletable"])
        self.assertFalse(self.file(g, BAG_CLIP_PACK)["deletable"])
        # the same-mesh tier picks its copy the same way
        g = self.group(out, EXPORT_OBJ, EXPORT_PACK)
        self.assertEqual(g["tier"], "mesh")
        self.assertIsNone(g["keep"])
        self.assertEqual(g["why"], OTHER_PACK_WHY)
        self.assertTrue(self.file(g, EXPORT_OBJ)["deletable"])
        self.assertFalse(self.file(g, EXPORT_PACK)["deletable"])

    def test_the_copy_filed_in_a_project_is_kept_over_an_older_copy_outside_one(self):
        # (asked straight of the picker: it only needs to know where each copy is and whether it could move)
        outside = "Kitchen/clip.stl"                          # older, lying outside any project
        top = "clip.stl"                                      # the same, at the top of the library
        filed = "Kitchen/Bag/source/clip.stl"                 # the only copy the Bag project holds
        pack_copy = "Workshop/Spare/Spare.zip/clip.stl"       # a copy in another project's pack
        keep, why = self.dupesjob._keeper([self._copy(outside), self._copy(filed, NEW_T),
                                           self._copy(pack_copy, in_pack=True, deletable=False)])
        self.assertEqual((keep, why), (filed, "Filed copy"))
        keep, why = self.dupesjob._keeper([self._copy(top), self._copy(filed, NEW_T),
                                           self._copy(pack_copy, in_pack=True, deletable=False)])
        self.assertEqual((keep, why), (filed, "Filed copy"))
        keep, why = self.dupesjob._keeper([self._copy(outside), self._copy(filed, NEW_T)])
        self.assertEqual((keep, why), (filed, "Filed copy"))
        # and when no copy here belongs to a project, the oldest of them is still the one kept
        keep, why = self.dupesjob._keeper([self._copy(outside, NEW_T), self._copy("Workshop/clip.stl")])
        self.assertEqual((keep, why), ("Workshop/clip.stl", "Oldest copy"))

    def test_a_group_with_a_read_only_copy_still_gets_a_copy_to_keep(self):
        filed = "Kitchen/Bag/source/clip.stl"                         # older, can be moved to the trash
        read_only = "Library/Read-only shelf/Book/source/clip.stl"   # newer, and only read
        keep, why = self.dupesjob._keeper([self._copy(filed), self._copy(read_only, NEW_T, deletable=False)])
        self.assertEqual((keep, why), (filed, "Oldest copy"))

    def test_a_likely_group_is_not_certain_and_has_no_copy_to_keep(self):
        out = self.scan()
        found = [g for g in out["groups"] if TRAY_TURNED in {f["path"] for f in g["files"]}]
        self.assertEqual(len(found), 1)
        g = found[0]
        self.assertEqual((g["tier"], g["label"], g["certain"], g["keep"], g["why"]),
                         ("shape", "Same shape", False, None, None))
        self.assertEqual(g["how"], "Turned 90°")
        self.assertEqual({f["path"] for f in g["files"]}, {TRAY, TRAY_TURNED})     # the tray's copies stand as one
        self.assertTrue(all(f["deletable"] for f in g["files"]))
        self.assertTrue(all(x["certain"] for x in out["groups"] if x["tier"] in ("exact", "mesh")))

    def test_a_file_that_cannot_be_moved_to_the_trash_is_shown_as_such(self):
        out = self.scan()
        g = self.group(out, TRAY, TRAY_PACK)
        self.assertFalse(self.file(g, TRAY_PACK)["deletable"])
        self.assertEqual(self.file(g, TRAY_PACK)["why_not"], "Inside a pack")
        self.assertTrue(self.file(g, TRAY)["deletable"])
        self.assertIsNone(self.file(g, TRAY)["why_not"])
        g = self.group(out, SHELF, SHELF_COPY)
        self.assertEqual(self.file(g, SHELF)["why_not"], "This library is only read")
        self.assertFalse(self.file(g, SHELF)["deletable"])
        self.assertTrue(self.file(g, SHELF_COPY)["deletable"])
        g = self.group(out, QUEUED, QUEUED_COPY)
        self.assertEqual(self.file(g, QUEUED)["why_not"], "In the print queue")
        self.assertTrue(self.file(g, QUEUED_COPY)["deletable"])
        # a model that has already been printed is not held by the queue
        g = self.group(out, PRINTED, PRINTED_COPY)
        self.assertIsNone(self.file(g, PRINTED)["why_not"])
        self.assertTrue(self.file(g, PRINTED)["deletable"] and self.file(g, PRINTED_COPY)["deletable"])
        self.assertEqual(self.group(out, SHELF_B, SHELF_B_COPY)["files"][0]["why_not"], "This library is only read")
        # a pack that cannot be opened is reported as skipped, with a reason
        skipped = {s["path"]: s["reason"] for s in out["skipped"]}
        self.assertEqual(skipped.get(BROKEN_PACK), "This pack can't be opened.")

    def test_only_one_run_at_a_time(self):
        self.analyze()
        st, body = self.req("POST", "/api/dupes/analyze")
        self.assertEqual(st, 409)
        self.assertEqual(body["error"], "running")
        self.assertEqual(body["message"], "Already looking for duplicates.")
        st, body = self.req("POST", "/api/dupes/pause")
        self.assertEqual((st, body), (200, {"state": "paused"}))
        st, body = self.req("POST", "/api/dupes/analyze")
        self.assertEqual((st, body["error"]), (409, "running"))
        st, body = self.req("POST", "/api/dupes/resume")
        self.assertEqual((st, body), (200, {"state": "running"}))
        self.finish()

    def test_pause_holds_a_run_and_resume_carries_on_from_where_it_stopped(self):
        self.analyze()
        total = 0
        while not total:                # the library is listed before any file is compared
            body = self.get()
            self.assertEqual(body["state"], "running")
            total = body["total"]
            time.sleep(0.005)
        target = int(total * 0.7)
        while True:                     # wait until most of the library has been compared
            body = self.get()
            if body["state"] != "running":
                self.fail("the scan finished before it could be stopped")
            if body["done"] >= target:
                break
            time.sleep(0.002)
        held_done = body["done"]
        st, body = self.req("POST", "/api/dupes/pause")
        self.assertEqual((st, body), (200, {"state": "paused"}))
        time.sleep(0.2)                 # the file it was on is finished; then it waits there
        held = self.get()
        self.assertEqual(held["state"], "paused")
        self.assertGreaterEqual(held["done"], held_done)
        self.assertEqual(held["groups"], [])
        time.sleep(0.4)
        again = self.get()
        self.assertEqual(again["state"], "paused")
        self.assertEqual(again["done"], held["done"])          # it is waiting where the scan stood
        self.assertEqual(again["total"], held["total"])
        st, body = self.req("POST", "/api/dupes/resume")
        self.assertEqual((st, body), (200, {"state": "running"}))
        self.assertEqual(self.get()["state"], "running")
        self.assertGreaterEqual(self.get()["done"], held["done"])
        out = self.finish()
        self.assertEqual(out["state"], "done")
        self.assertEqual(out["done"], out["total"])
        self.assertTrue(out["groups"])

    def test_a_run_the_site_lost_reads_as_paused_and_resumes_as_a_new_run(self):
        out = self.scan()                       # a run that finished, whose groups the page still shows
        path = os.path.join(self.data, "dupes.json")
        with open(path, encoding="utf-8") as f:
            died = json.load(f)
        died["state"], died["done"], died["finished"] = "running", 120, None      # as the file is left by a crash
        with open(path, "w", encoding="utf-8") as f:
            json.dump(died, f)
        self.dupesjob._STATE = None           # a fresh process, with no run of its own
        body = self.get()
        self.assertEqual(body["state"], "paused")
        self.assertEqual(body["message"], "Stopped by a restart. Resume starts again from the beginning.")
        self.assertEqual(body["done"], 120)
        self.assertIsNone(body["finished"])
        self.assertTrue(body["groups"])
        st, body = self.req("POST", "/api/dupes/resume")
        self.assertEqual((st, body), (200, {"state": "running"}))
        self.assertLess(self.get()["done"], 120)               # it starts again from the beginning
        out = self.finish()
        self.assertEqual(out["state"], "done")
        self.assertEqual(out["done"], out["total"])

    def test_a_dismissed_group_stays_dismissed_until_it_is_brought_back(self):
        a, b = "Spares/Hidden Spare/source/hidden a.stl", "Spares/Hidden Spare/source/hidden b.stl"
        self._plant_pair(a, b, 121, 122, 123)
        out = self.scan()
        gid = self.group(out, a, b)["id"]
        st, body = self.req("POST", "/api/dupes/dismiss", {"ids": [gid]})
        self.assertEqual((st, body), (200, {"dismissed": 1}))
        body = self.get()
        self.assertEqual(body["dismissed"], 1)
        self.assertNotIn(gid, {g["id"] for g in body["groups"]})
        # (the box may still look like another one in a "same shape" group: hiding these copies says nothing of that)
        self.assertNotIn(a, {f["path"] for g in body["groups"] if g["certain"] for f in g["files"]})
        out = self.scan()                       # a re-scan of the same copies keeps it hidden
        self.assertEqual(out["dismissed"], 1)
        self.assertNotIn(gid, {g["id"] for g in out["groups"]})
        st, body = self.req("POST", "/api/dupes/undismiss", {"ids": [gid]})
        self.assertEqual((st, body), (200, {"dismissed": 0}))
        out = self.get()
        self.assertEqual(out["dismissed"], 0)
        self.assertIn(gid, {g["id"] for g in out["groups"]})

    def test_deleting_a_file_that_changed_since_the_list_was_made_is_refused(self):
        a, b = "Spares/Changed Spare/source/changed a.stl", "Spares/Changed Spare/source/changed b.stl"
        self._plant_pair(a, b, 131, 132, 133)
        out = self.scan()
        shown = self.file(self.group(out, a, b), a)
        os.utime(os.path.join(self.root, a), (NEW_T, NEW_T))       # someone changed it in the meantime
        st, body = self.req("POST", "/api/delete", {"path": a, "mtime": shown["mtime"]})
        self.assertEqual(st, 409)
        self.assertEqual(body["error"], "changed")
        self.assertEqual(body["message"], "This file changed since the list was made. Analyze again.")
        self.assertTrue(os.path.isfile(os.path.join(self.root, a)))
        st, body = self.req("POST", "/api/delete", {"path": a})    # a delete asked some other way is not refused
        self.assertEqual(st, 200)
        self.assertEqual(body["was"], a)
        self.assertFalse(os.path.isfile(os.path.join(self.root, a)))

    def test_a_deleted_file_leaves_the_group_and_a_group_of_one_disappears(self):
        a, b, c = ("Spares/Kept Spare/source/kept a.stl", "Spares/Kept Spare/source/kept b.stl",
                   "Spares/Kept Spare/source/kept c.stl")
        x, y = "Spares/Last Spare/source/last a.stl", "Spares/Last Spare/source/last b.stl"
        self._plant_pair(a, b, 141, 142, 143, extra=c)
        self._plant_pair(x, y, 151, 152, 153)
        out = self.scan()
        three, two = self.group(out, a, b, c), self.group(out, x, y)
        st, body = self.req("POST", "/api/delete",
                            {"path": a, "mtime": self.file(three, a)["mtime"]})
        self.assertEqual(st, 200)
        st, body = self.req("POST", "/api/delete",
                            {"path": x, "mtime": self.file(two, x)["mtime"]})
        self.assertEqual(st, 200)
        out = self.get()
        self.assertNotIn(a, {f["path"] for g in out["groups"] for f in g["files"]})     # deleted: listed nowhere
        # (a box can still look like another box in a "same shape" group: that is not this pair any more)
        paths = {f["path"] for g in out["groups"] if g["certain"] for f in g["files"]}
        self.assertEqual({f["path"] for f in self.group(out, b, c)["files"]}, {b, c})
        self.assertNotIn(y, paths)                                  # a group with one file left is gone
        self.assertTrue(os.path.isfile(os.path.join(self.root, y)))
        self.assertIn(TRAY, paths)

    def _copy(self, rel, when=OLD_T, deletable=True, in_pack=False):
        """One copy of a group as the picker sees it, without planting a file for it."""
        return {"path": rel, "bytes": 100, "mtime": when, "in_pack": in_pack, "deletable": deletable,
                "why_not": None if deletable else "This library is only read"}

    def _plant_pair(self, a, b, w, d, h, extra=None):
        data = _stl(*_box(w, d, h))
        for rel in (a, b) + ((extra,) if extra else ()):
            self.put(rel, data, OLD_T)

    def _mtime(self, rel):
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(os.stat(os.path.join(self.root, rel)).st_mtime))


if __name__ == "__main__":
    unittest.main(verbosity=2)
