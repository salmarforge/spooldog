"""Checks for app/dupes.py: the size cut, byte-identical copies (loose and inside a zip pack),
identical meshes across STL (binary and text) and OBJ, a near miss that must not match, and files
that cannot be read landing in "skipped". A throwaway library under a temp folder; no server."""
import io
import os
import shutil
import struct
import tempfile
import unittest
import zipfile

import numpy as np

os.environ.setdefault("PRINTS_CACHE", os.path.join(tempfile.gettempdir(), "spooldog-dupes-cache"))

import dupes  # noqa: E402  (needs the temp cache path above)


def _stl_binary(v, t):
    """A made-up model as a binary STL."""
    out = [b"made-up test model".ljust(80, b"\x00"), struct.pack("<I", len(t))]
    for a, b, c in t:
        n = np.cross(np.subtract(v[b], v[a]), np.subtract(v[c], v[a]))
        n = n / (np.linalg.norm(n) or 1.0)
        out.append(struct.pack("<3f", *[float(x) for x in n]))
        for i in (a, b, c):
            out.append(struct.pack("<3f", *[float(x) for x in v[i]]))
        out.append(struct.pack("<H", 0))
    return b"".join(out)


def _stl_text(v, t):
    """The same model as a text STL."""
    out = ["solid testmodel\n"]
    for a, b, c in t:
        n = np.cross(np.subtract(v[b], v[a]), np.subtract(v[c], v[a]))
        n = n / (np.linalg.norm(n) or 1.0)
        out.append("  facet normal %.6f %.6f %.6f\n    outer loop\n" % (n[0], n[1], n[2]))
        for i in (a, b, c):
            out.append("      vertex %.6f %.6f %.6f\n" % tuple(v[i]))
        out.append("    endloop\n  endfacet\n")
    out.append("endsolid testmodel\n")
    return "".join(out).encode()


def _obj(v, t):
    """The same model as an OBJ. Print files are Z-up and OBJ is Y-up; the site's mesh reader turns
    OBJ back to Z-up, so these are the coordinates an exporter would write."""
    out = [b"# made-up test model\n"]
    for x, y, z in v:
        out.append(b"v %.9g %.9g %.9g\n" % (x, z, -y))
    for a, b, c in t:
        out.append(b"f %d %d %d\n" % (a + 1, b + 1, c + 1))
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


def _put(root, rel, data):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _tray():
    """A made-up model: a 40 x 30 x 12 mm open box with a sunken base, 16 triangles."""
    v = [(0, 0, 0), (40, 0, 0), (40, 30, 0), (0, 30, 0),
         (0, 0, 12), (40, 0, 12), (40, 30, 12), (0, 30, 12),
         (4, 4, 12), (36, 4, 12), (36, 26, 12), (4, 26, 12)]
    t = [(0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7),
         (4, 5, 8), (5, 9, 8), (5, 6, 9), (6, 10, 9), (6, 7, 10), (7, 11, 10), (7, 4, 11), (4, 8, 11)]
    return v, t


class DupesTest(unittest.TestCase):
    TRAY = "Widgets/tray/source/tray.stl"
    COPY = "Other/tray copy.stl"
    IN_PACK = "Packs/tray pack.zip/tray.stl"
    OBJ = "Widgets/tray/source/tray_reexport.obj"
    TEXT = "Widgets/tray/source/tray_text.stl"
    MISS = "Gadgets/near_miss.stl"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="spooldog-dupes-")
        cls.root = os.path.join(cls.tmp, "root")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        v, t = _tray()
        moved = [list(p) for p in v]
        moved[1][0] += 0.5                     # one corner half a millimetre out: same size, wrong mesh
        cls.binary = _stl_binary(v, t)
        put = lambda rel, data: _put(cls.root, rel, data)
        put(cls.TRAY, cls.binary)
        put(cls.COPY, cls.binary)                                   # an exact copy
        put("Packs/tray pack.zip", _zip([("tray.stl", cls.binary)]))     # the same model, inside a pack
        put(cls.OBJ, _obj(v, t))                                    # re-exported, same mesh
        put(cls.TEXT, _stl_text(v, t))                              # the same mesh as a text STL
        put(cls.MISS, _stl_binary(moved, t))                        # near miss: must not match
        put("Widgets/gcode/tray.gcode", b"; made-up sliced tray\nG1 X10\n" * 40)
        put("Widgets/gcode/tray copy.gcode", b"; made-up sliced tray\nG1 X10\n" * 40)
        put("Widgets/tray/source/photo.png", b"\x89PNG\r\n\x1a\n" + b"x" * 200)
        put("Other/photo copy.png", b"\x89PNG\r\n\x1a\n" + b"x" * 200)      # pictures are ignored
        put(".trash/2026-12-01/tray.stl", cls.binary)              # trashed copies are ignored
        put("Other/broken.stl", b"this is not a model at all")
        put("Other/broken.zip", b"this is not a pack either")
        put("Other/junk.zip", _zip([("broken.stl", b"not a model inside a pack either")]))

    def _result(self, files=None, progress=None):
        return dupes.find_duplicates(self.root, files=files, progress=progress)

    def _tier(self, result=None, tier=None):
        return [set(g["files"]) for g in (result or self._result())["groups"]
                if tier is None or g["tier"] == tier]

    def _match(self, groups, *paths):
        return [g for g in groups if all(p in g for p in paths)]

    def test_exact_copies_loose_and_inside_a_pack(self):
        exact = self._tier(tier="exact")
        self.assertEqual(self._match(exact, self.TRAY, self.COPY), self._match(exact, self.TRAY))
        self.assertEqual(self._match(exact, self.TRAY),
                         [{self.TRAY, self.COPY, self.IN_PACK}])
        group = next(g for g in self._result()["groups"] if g["tier"] == "exact" and self.TRAY in g["files"])
        self.assertEqual(group["bytes"], len(self.binary))

    def test_gcode_copies_match_on_bytes(self):
        exact = self._tier(tier="exact")
        self.assertEqual(self._match(exact, "Widgets/gcode/tray.gcode"),
                         [{"Widgets/gcode/tray.gcode", "Widgets/gcode/tray copy.gcode"}])

    def test_the_same_mesh_matches_whatever_the_file_is(self):
        mesh = self._tier(tier="mesh")
        self.assertEqual(len(mesh), 1)
        # the three byte-identical copies collapse to one representative beside the two re-exports
        self.assertEqual(len(mesh[0]), 3)
        self.assertTrue(self.OBJ in mesh[0] and self.TEXT in mesh[0])
        self.assertEqual(len([p for p in mesh[0] if p in (self.TRAY, self.COPY, self.IN_PACK)]), 1)
        group = next(g for g in self._result()["groups"] if g["tier"] == "mesh")
        self.assertGreater(group["bytes"], 0)

    def test_a_near_miss_is_never_a_group(self):
        self.assertEqual(self._match(self._tier(), self.MISS), [])
        self.assertNotIn(self.MISS, [s["file"] for s in self._result()["skipped"]])
        self.assertEqual(os.path.getsize(os.path.join(self.root, self.MISS)), len(self.binary))

    def test_unreadable_files_are_skipped_and_never_raise(self):
        skipped = {s["file"]: s["reason"] for s in self._result()["skipped"]}
        self.assertIn("Other/broken.stl", skipped)
        self.assertIn("Other/broken.zip", skipped)
        self.assertIn("Other/junk.zip/broken.stl", skipped)
        self.assertNotIn("Other/junk.zip", skipped)          # the pack itself opened; its member did not
        for path, reason in skipped.items():
            self.assertTrue(reason and path, path)

    def test_pictures_and_the_trash_are_not_compared(self):
        listed = {p for g in self._result()["groups"] for p in g["files"]}
        self.assertNotIn("Widgets/tray/source/photo.png", listed)
        self.assertNotIn("Other/photo copy.png", listed)
        self.assertNotIn(".trash/2026-12-01/tray.stl", listed)
        self.assertNotIn(".trash/2026-12-01/tray.stl", [s["file"] for s in self._result()["skipped"]])

    def test_the_size_cut_reads_nothing_when_no_size_is_shared(self):
        one = tempfile.mkdtemp(prefix="spooldog-dupes-one-")
        self.addCleanup(shutil.rmtree, one, ignore_errors=True)
        _put(one, "A/only.stl", self.binary)
        _put(one, "B/only.gcode", b"; nothing like the tray\nG1 X1\n")
        result = dupes.find_duplicates(one)
        self.assertEqual(result["groups"], [])
        self.assertEqual(result["skipped"], [])
        self.assertEqual(result["files"], 2)

    def test_progress_reports_every_file_once(self):
        seen = []
        result = self._result(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen[0], (0, result["files"]))
        self.assertEqual(seen[-1], (result["files"], result["files"]))
        self.assertTrue(all(b > a for (a, _t), (b, _t) in zip(seen, seen[1:])))
        self.assertEqual({total for _done, total in seen}, {result["files"]})

    def test_a_file_list_scans_only_part_of_the_library(self):
        result = self._result(files=[self.TRAY, self.COPY, self.IN_PACK, self.MISS])
        self.assertEqual(result["files"], 4)
        self.assertEqual(self._tier(result, "exact"), [{self.TRAY, self.COPY, self.IN_PACK}])
        self.assertEqual(self._tier(result, "mesh"), [])      # copies collapse, the near miss stands alone
        lost = dupes.find_duplicates(self.root, files=["Widgets/nothing_here.stl"])
        self.assertEqual(lost["groups"], [])
        self.assertEqual(lost["skipped"][0]["file"], "Widgets/nothing_here.stl")


if __name__ == "__main__":
    unittest.main(verbosity=2)
