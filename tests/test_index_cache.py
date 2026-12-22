"""The library index: kept on disk for the next start, unchanged packs not opened again, a quiet pass keeps the
snapshot, and tags of untagged files without reading the tags file each time. Own small library, no printer."""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
_tmp = tempfile.mkdtemp()
for k in ("ROOT", "DATA", "CACHE"):
    os.environ["PRINTS_" + k] = os.path.join(_tmp, k.lower())
    os.makedirs(os.environ["PRINTS_" + k], exist_ok=True)
os.environ.setdefault("PRINTS_PRINTER_URL", "")

import catalogs  # noqa: E402
import index_cache  # noqa: E402
import library  # noqa: E402
import library_index as li  # noqa: E402
import tags  # noqa: E402

ROOT = os.path.realpath(os.environ["PRINTS_ROOT"])


def put(rel, data=b"solid a\nendsolid a\n"):
    full = os.path.join(ROOT, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    if rel.endswith(".zip") and data is not None and not isinstance(data, bytes):
        with zipfile.ZipFile(full, "w") as z:
            for n in data:
                z.writestr(n, "solid a\nendsolid a\n")
    else:
        with open(full, "wb") as f:
            f.write(data)
    return full


def restart():
    """What a new process starts from: nothing in memory, only the files."""
    li._parts.clear()
    li._main_cat[:] = [{}, b'{"rows": null}', {}, None]
    li._made_of[0] = li._saved[0] = index_cache._last[0] = None
    li._index = li.IndexSnapshot()


def aged():
    """As if the last pass was read well after the files were written, and saved so."""
    li._parts["main"]["read"] += 5
    li._saved[0] = None
    li._save_index()


def shown():
    s = li.get_index()
    return s.entries, s.recent, s.stats, catalogs._built.packs, catalogs._built.dirs


class IndexCache(unittest.TestCase):
    def setUp(self):
        put("Toys/Boat/source/hull.stl")
        put("Toys/Boat/source/plate.gcode", b"G28\n")
        put("Toys/kit.zip", ["a/one.stl", "a/two.stl", "readme.txt"])
        put("Toys/kit2.zip", ["three.stl"])
        put("Toys/broken.zip", b"not a zip")
        put("Archive/old.stl")
        library.build_index()

    def test_restart_serves_the_last_index(self):
        aged()
        before = shown()
        self.assertIn("Toys/kit.zip/a/two.stl", before[2])
        self.assertNotIn("Archive/old.stl", [r["path"] for r in before[1]])
        restart()
        self.assertIsNone(library.library_counts())
        self.assertTrue(li.load_saved_index())
        self.assertEqual(shown(), before)
        self.assertEqual(library.library_counts()["models"], 4)      # hull, one, two, three
        snap = li.get_index()
        opened = []
        real = li.archive_index
        with mock.patch.object(li, "archive_index", lambda p, t: opened.append(os.path.basename(p)) or real(p, t)):
            library.build_index()
        self.assertEqual(opened, ["broken.zip"])        # only what could not be read is tried again
        self.assertIs(li.get_index(), snap)             # nothing changed: nothing is worked out again

    def test_changes_while_off_are_read(self):
        restart()               # the pack ends up as long as it was, and most often in the same second
        put("Toys/kit.zip", ["a/one.stl", "a/new_part.stl", "b.stl"])
        os.remove(os.path.join(ROOT, "Toys/Boat/source/hull.stl"))
        put("Toys/Car/source/car.stl")
        self.assertTrue(li.load_saved_index())
        library.build_index()
        paths = {e[1] for e in li.get_index().entries}
        self.assertTrue({"Toys/kit.zip/a/new_part.stl", "Toys/kit.zip/b.stl", "Toys/Car/source/car.stl"} <= paths)
        self.assertFalse({"Toys/kit.zip/a/two.stl", "Toys/Boat/source/hull.stl"} & paths)
        want = shown()
        restart()
        library.build_index()                           # the same as reading everything from nothing
        self.assertEqual(shown(), want)
        os.remove(os.path.join(ROOT, "Toys/Car/source/car.stl"))
        library.build_index()

    def test_a_pack_written_twice_in_one_second(self):
        put("Toys/kit3.zip", ["aa.stl"])
        library.build_index()
        put("Toys/kit3.zip", ["bb.stl"])                # the same size, most often the same second
        library.build_index()
        self.assertIn("Toys/kit3.zip/bb.stl", li.get_index().stats)
        os.remove(os.path.join(ROOT, "Toys/kit3.zip"))
        library.build_index()

    def test_a_bad_or_foreign_copy_is_passed_over(self):
        with open(index_cache.FILE, "rb") as f:
            good = f.read()
        head = json.loads(good.split(b"\n", 1)[0])
        other = json.dumps(dict(head, root="/elsewhere")).encode() + b"\n" + good.split(b"\n", 1)[1]
        for bad in (b"", b"{", b"[]\n", good[:len(good) // 2], other):
            restart()
            with open(index_cache.FILE, "wb") as f:
                f.write(bad)
            self.assertFalse(li.load_saved_index())
            self.assertEqual(li.get_index().entries, ())
        os.remove(index_cache.FILE)
        self.assertFalse(li.load_saved_index())
        library.build_index()
        self.assertTrue(os.path.exists(index_cache.FILE))

    def test_a_renamed_source_shows_its_new_name(self):
        """Also when a pass publishes after the new name is saved and before the paths have moved to it."""
        src = {"id": "s1", "name": "New", "path": _tmp, "on": True}
        li._parts["s1"] = {"items": [("model", "Old/a.stl", "1-1")], "recent": [(1.0, "Old/a.stl", "model", "1-1")],
                           "notes": [], "stats": {"Old/a.stl": (1, 1, 1)}, "found": {}, "files": 1, "read": 0}
        try:
            with mock.patch.object(li.sources, "extras", lambda: [src]), mock.patch.object(li, "repath"):
                li._publish()
                li.source_renamed("s1", "Old", "New")
                li._publish()
                paths = {e[1] for e in li.get_index().entries}
            self.assertIn("New/a.stl", paths)
            self.assertNotIn("Old/a.stl", paths)
        finally:
            li._parts.pop("s1", None)
            li._publish()

    def test_untagged_files_do_not_read_the_tags_again(self):
        tags.change_tags({"paths": ["Toys/Boat"], "add": ["water"]}, library.path_exists)
        ov = tags.overlay(li.get_index())
        with mock.patch.object(tags.TAG_STORE, "load", side_effect=AssertionError("read again")):
            self.assertEqual(ov.effective("Toys/kit.zip"), [])
            self.assertEqual(ov.effective("Toys/Boat/photo.jpg"), ["water"])
        tags.change_tags({"paths": ["Toys/Boat"], "remove": ["water"]}, library.path_exists)
        self.assertEqual(tags.overlay(li.get_index()).effective("Toys/Boat/photo.jpg"), [])


if __name__ == "__main__":
    unittest.main()
