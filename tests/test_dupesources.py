"""Checks for the duplicate finder with an extra folder that is only read (sources.py) beside the library: its
copies are found and shown, never offered for the trash, and the kept copy says where it is.

One scan over a small made-up library in a temp folder, no server."""
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile

OLD_T = 1765000000.0
NEW_T = OLD_T + 3600.0
DRIVE = "Second drive"
LOCKED = DRIVE + " is only read"


def _stl(w, d, h):
    """A made-up closed box as a binary STL; every size is a model of its own."""
    v = [(0, 0, 0), (w, 0, 0), (w, d, 0), (0, d, 0), (0, 0, h), (w, 0, h), (w, d, h), (0, d, h)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (2, 3, 7), (2, 7, 6), (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5)]
    out = [b"made-up test model".ljust(80, b"\x00"), struct.pack("<I", len(t))]
    for tri in t:
        out.append(struct.pack("<3f", 0, 0, 0) + b"".join(struct.pack("<3f", *v[i]) for i in tri) + b"\x00\x00")
    return b"".join(out)


class DupeSourcesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="spooldog-dupesources-")
        cls.root, cls.drive, data, cache = (os.path.join(cls.tmp, d) for d in ("root", "drive", "data", "cache"))
        for d in (cls.root, cls.drive, data, cache):
            os.makedirs(d)
        os.environ.update(PRINTS_ROOT=cls.root, PRINTS_DATA=data, PRINTS_CACHE=cache, PRINTS_PRINTER_URL="",
                          PRINTS_ESTIMATE="/nonexistent", PRINTS_FILER="0", PRINTS_WARM="0")
        os.environ.pop("SPOOLDOG_DEMO", None)
        sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app")))
        with open(os.path.join(data, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"categories": [{"name": "Gadgets"}, {"name": "Spares"}]}, f)
        with open(os.path.join(data, "sources.json"), "w", encoding="utf-8") as f:
            json.dump({"sources": [{"id": "s1", "name": DRIVE, "path": cls.drive, "on": True},
                                   {"id": "s2", "name": "Gone drive", "path": os.path.join(cls.tmp, "gone"),
                                    "on": True}]}, f)

        def put(base, rel, body, when):
            p = os.path.join(base, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(body)
            os.utime(p, (when, when))

        # one copy on each side, both ways round, and as old as each other
        put(cls.root, "Gadgets/Cup/source/cup.stl", _stl(31, 12, 93), NEW_T)
        put(cls.drive, "Kitchen/Cup/source/cup.stl", _stl(31, 12, 93), OLD_T)
        put(cls.root, "Gadgets/Tie/source/tie.stl", _stl(5, 52, 43), OLD_T)
        put(cls.drive, "tie.stl", _stl(5, 52, 43), NEW_T)
        put(cls.root, "Gadgets/A long project name/source/same age.stl", _stl(77, 78, 4), OLD_T)
        put(cls.drive, "age.stl", _stl(77, 78, 4), OLD_T)
        # two copies in the library and an older one on the drive
        put(cls.root, "Gadgets/Hook/source/hook.stl", _stl(9, 140, 21), OLD_T + 60)
        put(cls.root, "Spares/Hook/source/hook.stl", _stl(9, 140, 21), NEW_T)
        put(cls.drive, "hook.stl", _stl(9, 140, 21), OLD_T)
        # copies on the drive only
        put(cls.drive, "one/lid.stl", _stl(200, 201, 3), OLD_T)
        put(cls.drive, "two/lid.stl", _stl(200, 201, 3), OLD_T)
        # an older copy inside a pack on the drive
        put(cls.root, "Gadgets/Peg/source/peg.stl", _stl(3, 4, 99), NEW_T)
        with zipfile.ZipFile(os.path.join(cls.drive, "pegs.zip"), "w") as z:
            z.writestr(zipfile.ZipInfo("peg.stl", (2020, 1, 1, 0, 0, 0)), _stl(3, 4, 99))
            z.writestr(zipfile.ZipInfo("wedge.stl", (2020, 1, 1, 0, 0, 0)), _stl(60, 7, 310))
        # a whole folder on both sides, the drive's older
        for i in range(3):
            put(cls.root, f"Gadgets/Set/source/part{i}.stl", _stl(11 + i, 300, 47 + 30 * i), NEW_T)
            put(cls.drive, f"Sets/Set/part{i}.stl", _stl(11 + i, 300, 47 + 30 * i), OLD_T)

        import dupesjob
        import sources
        cls.dupesjob, cls.sources = dupesjob, sources
        sources.reload()
        dupesjob.analyze()
        dupesjob._thread.join(120)
        cls.out = dupesjob.status()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def group(self, path):
        found = [g for g in self.out["groups"] if g["certain"] and path in {f["path"] for f in g["files"]}]
        self.assertEqual(len(found), 1, path)
        return found[0]

    def kept(self, path):
        g = self.group(path)
        return g["keep"], g["why"], g.get("keep_source")

    def test_an_older_copy_on_the_drive_is_kept_and_says_where_it_is(self):
        self.assertEqual(self.kept("Gadgets/Cup/source/cup.stl"),
                         (DRIVE + "/Kitchen/Cup/source/cup.stl", "Oldest copy, in Second drive", DRIVE))
        files = {f["path"]: f for f in self.group("Gadgets/Cup/source/cup.stl")["files"]}
        self.assertTrue(files["Gadgets/Cup/source/cup.stl"]["deletable"])
        self.assertNotIn("source", files["Gadgets/Cup/source/cup.stl"])

    def test_an_older_copy_in_the_library_is_kept_and_nothing_is_offered(self):
        g = self.group("Gadgets/Tie/source/tie.stl")
        self.assertEqual(self.kept("Gadgets/Tie/source/tie.stl"),
                         ("Gadgets/Tie/source/tie.stl", "Oldest copy, in the main library", None))
        self.assertEqual([f["path"] for f in g["files"] if f["deletable"] and f["path"] != g["keep"]], [])

    def test_the_library_wins_when_both_are_as_old_or_the_other_is_in_a_pack(self):
        self.assertEqual(self.kept("Gadgets/A long project name/source/same age.stl"),
                         ("Gadgets/A long project name/source/same age.stl", "Oldest copy, in the main library", None))
        self.assertEqual(self.kept("Gadgets/Peg/source/peg.stl"),
                         ("Gadgets/Peg/source/peg.stl", "In the main library", None))

    def test_a_drive_does_not_change_which_of_two_library_copies_is_kept(self):
        self.assertEqual(self.kept("Gadgets/Hook/source/hook.stl"),
                         ("Gadgets/Hook/source/hook.stl", "Oldest copy, in the main library", None))

    def test_no_copy_on_the_drive_is_ever_offered_or_deleted(self):
        seen = 0
        for g in self.out["groups"]:
            for f in g["files"] + g.get("sides", []):
                if f["path"].startswith(DRIVE + "/"):
                    seen += 1
                    self.assertEqual((f["deletable"], f["why_not"], f["source"]), (False, LOCKED, DRIVE))
        self.assertGreaterEqual(seen, 8)
        self.assertEqual(self.kept(DRIVE + "/one/lid.stl"), (None, self.dupesjob.NOTHING_KEEP, None))
        with self.assertRaises(self.sources.ReadOnlySource):
            self.dupesjob.delete_checked(DRIVE + "/one/lid.stl")
        self.assertTrue(os.path.isfile(os.path.join(self.drive, "one/lid.stl")))

    def test_a_folder_on_both_sides_is_one_card(self):
        g = self.group("Gadgets/Set/source/part0.stl")
        self.assertEqual((g["tier"], g["keep"], g["why"], g["keep_source"]),
                         ("folder", DRIVE + "/Sets/Set", "Oldest copy, in Second drive", DRIVE))
        self.assertEqual(g["bytes"], 6 * len(_stl(1, 1, 1)))

    def test_a_drive_that_is_away_is_reported_and_the_rest_is_read(self):
        self.assertEqual(self.out["state"], "done")
        self.assertIn("Gone drive", {s["path"] for s in self.out["skipped"]})

    def test_a_drive_switched_off_takes_its_copies_off_the_list(self):
        self.sources._list[0]["on"] = False
        try:
            paths = {f["path"] for g in self.dupesjob.status()["groups"] for f in g["files"]}
        finally:
            self.sources._list[0]["on"] = True
        self.assertFalse([p for p in paths if p.startswith(DRIVE + "/")])
        self.assertIn("Spares/Hook/source/hook.stl", paths)


if __name__ == "__main__":
    unittest.main(verbosity=2)
