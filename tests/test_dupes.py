"""Checks for app/dupes.py: the size cut, byte-identical copies (loose and inside a zip pack),
identical meshes across STL (binary and text) and OBJ, a near miss that must not match, and files that
cannot be read landing in "skipped" - including a pack member locked with a password or holding damaged
packed data, which must not stop the scan - and the Likely tiers (moved, shape) of dupeshape.py. A throwaway
library under a temp folder; no server."""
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


def _zip(entries, stored=False):
    """A zip with fixed dates, so the same input gives the same bytes."""
    buf = io.BytesIO()
    method = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(buf, "w", method) as z:
        for name, data in entries:
            zi = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            zi.compress_type = method
            z.writestr(zi, data)
    return buf.getvalue()


def _zip_part(pack, name):
    """(local header offset, central directory entry offset) of one member."""
    with zipfile.ZipFile(io.BytesIO(pack)) as z:
        local = z.getinfo(name).header_offset
    cd = struct.unpack_from("<I", pack, len(pack) - 22 + 16)[0]      # EOCD, no comment
    assert pack[cd:cd + 4] == b"PK\x01\x02" and pack[cd + 46:cd + 46 + len(name)] == name.encode()
    return local, cd


def _mark_encrypted(pack, name):
    """Set bit 0 (password protected) on a member, in its local header and in its central entry."""
    out = bytearray(pack)
    local, cd = _zip_part(pack, name)
    for off in (local + 6, cd + 8):
        struct.pack_into("<H", out, off, struct.unpack_from("<H", out, off)[0] | 1)
    return bytes(out)


def _break_deflate(pack, name):
    """Replace a deflated member's packed bytes with something that is not packed data at all."""
    out = bytearray(pack)
    local, _cd = _zip_part(pack, name)
    size = struct.unpack_from("<I", out, local + 18)[0]               # compressed size
    out[local + 30 + len(name):local + 30 + len(name) + size] = b"\x00" * size
    return bytes(out)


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
    KEEP = "Widgets/keep.stl"
    KEEP_COPY = "Widgets/keep copy.stl"
    KEEP_PACK_FILE = "Packs/keep pack.zip"
    KEEP_PACK = "Packs/keep pack.zip/keep.stl"
    KEEP_OBJ = "Widgets/keep_reexport.obj"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="spooldog-dupes-")
        cls.root = os.path.join(cls.tmp, "root")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        v, t = _tray()
        moved = [list(p) for p in v]
        moved[1][0] += 0.5                     # one corner half a millimetre out: same size, wrong mesh
        aside = [list(p) for p in v]
        aside[5][1] += 7.0                     # another model, same size, nothing to do with the tray
        cls.binary = _stl_binary(v, t)
        cls.alt = _stl_binary(aside, t)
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

    def _scan(self, root):
        return dupes.find_duplicates(root)

    def _skipped(self, result):
        return {s["file"]: s["reason"] for s in result["skipped"]}

    def _scratch(self, pack_rel, pack_bytes, loose_rel, loose_bytes):
        """A small library: the pack under test beside a loose model of the same size (so the size cut
        keeps both and the scan really tries to read the member), plus planted copies whose groups
        must still come back."""
        root = tempfile.mkdtemp(prefix="spooldog-dupes-pack-")
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        _put(root, pack_rel, pack_bytes)
        _put(root, loose_rel, loose_bytes)
        _put(root, self.KEEP, self.binary)
        _put(root, self.KEEP_COPY, self.binary)
        _put(root, self.KEEP_PACK_FILE, _zip([("keep.stl", self.binary)]))
        _put(root, self.KEEP_OBJ, _obj(*_tray()))
        return root

    def _whole_scan_survives(self, result):
        """The rest of the library is still compared, groups and all."""
        self.assertEqual(self._tier(result, "exact"), [{self.KEEP, self.KEEP_COPY, self.KEEP_PACK}])
        mesh = self._tier(result, "mesh")
        self.assertEqual(len(mesh), 1)
        self.assertIn(self.KEEP_OBJ, mesh[0])                       # the re-export still matches
        self.assertEqual(len([p for p in mesh[0]
                              if p in (self.KEEP, self.KEEP_COPY, self.KEEP_PACK)]), 1)   # copies collapse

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

    def test_a_near_miss_is_never_a_certain_group(self):
        result = self._result()
        self.assertEqual(self._match(self._tier(result, "exact") + self._tier(result, "mesh"), self.MISS), [])
        # one corner half a millimetre out is the same shape at most: a likely group, never a sure one
        self.assertEqual({g["tier"] for g in result["groups"] if self.MISS in g["files"]} - {"shape"}, set())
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

    def test_a_locked_member_is_skipped_and_never_stops_the_scan(self):
        """A member a download half-wrote as a password-protected file must not raise."""
        loose = "Widgets/other.stl"
        root = self._scratch("Packs/locked.zip",
                             _mark_encrypted(_zip([("lock.stl", self.binary)], stored=True), "lock.stl"),
                             loose, self.alt)
        result = self._scan(root)
        skipped = self._skipped(result)
        self.assertIn("Packs/locked.zip/lock.stl", skipped)
        self.assertIn("password", skipped["Packs/locked.zip/lock.stl"])
        self.assertNotIn(loose, skipped)                     # the same-size neighbour is fine
        self._whole_scan_survives(result)

    def test_a_damaged_member_is_skipped_and_never_stops_the_scan(self):
        """Damaged packed data in one member must not hide the duplicates in the rest of the library."""
        loose = "Widgets/other.stl"
        root = self._scratch("Packs/damaged.zip",
                             _break_deflate(_zip([("cut.stl", self.binary)]), "cut.stl"),
                             loose, self.alt)
        result = self._scan(root)
        skipped = self._skipped(result)
        self.assertIn("Packs/damaged.zip/cut.stl", skipped)
        self.assertIn("damaged", skipped["Packs/damaged.zip/cut.stl"])
        self.assertNotIn(loose, skipped)
        self._whole_scan_survives(result)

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


class LikelyTest(unittest.TestCase):
    """The Likely tiers: the same triangles moved (a slicer project re-centres its model), and the same shape
    turned, rescaled or re-meshed; a model that only looks alike is never matched."""
    HOOK, HOOK_TURNED = "Hooks/hook.stl", "Hooks/hook turned.stl"
    STAND, STAND_BIG = "Stands/stand.stl", "Stands/stand big.stl"
    HOLDER, HOLDER_PLATE = "Holders/holder.stl", "Holders/holder plate.3mf"
    CYL, CYL_FINE = "Rods/rod.stl", "Rods/rod fine.stl"
    ROUND, HEX = "Coasters/round.stl", "Coasters/hex.stl"
    COMB, COMB_WIDE = "Combs/comb.stl", "Combs/comb wide.stl"
    TRAY, TRAY_OBJ, TRAY_TURNED = "Trays/tray.stl", "Trays/tray.obj", "Trays/tray turned.stl"

    @classmethod
    def setUpClass(cls):
        import demo_library as d
        cls.tmp = tempfile.mkdtemp(prefix="spooldog-dupes-likely-")
        cls.root = os.path.join(cls.tmp, "root")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        old = 1765000000.0
        tray = d.merge([d.box(40, 30, 3), d.box(40, 3, 12, y=13.5), d.box(3, 30, 20, x=18.5)])
        holder = d.merge([d.box(80, 30, 8), *[d.move(d.cylinder(5.5, 24), dx=-30 + i * 10, dz=8) for i in range(7)]])
        for rel, data, first in [
            (cls.HOOK, d.stl_bytes(d.hook()), True), (cls.HOOK_TURNED, d.stl_bytes(d.turn(d.hook(), 90)), False),
            (cls.STAND, d.stl_bytes(d.stand()), True), (cls.STAND_BIG, d.stl_bytes(d.scale(d.stand(), 2)), False),
            (cls.HOLDER, d.stl_bytes(holder), True),
            (cls.HOLDER_PLATE, d.threemf_bytes([(d.move(holder, 128, 128), 1)], ["#E8A33D"]), False),
            (cls.CYL, d.stl_bytes(d.cylinder(20, 40, 128)), True), (cls.CYL_FINE, d.stl_bytes(d.cylinder(20, 40, 64)), False),
            # alike at a glance, the same size, but another shape: a round and a hexagonal coaster
            (cls.ROUND, d.stl_bytes(d.cylinder(45, 4)), True), (cls.HEX, d.stl_bytes(d.star_prism([45], 4, 6)), False),
            # and a comb made a little wider in one direction only
            (cls.COMB, d.stl_bytes(d.comb()), True), (cls.COMB_WIDE, d.stl_bytes(d.comb(6, 62)), False),
            (cls.TRAY, d.stl_bytes(tray), True), (cls.TRAY_OBJ, d.obj_bytes(tray), False),
            (cls.TRAY_TURNED, d.stl_bytes(d.turn(tray, 90)), False),
        ]:
            _put(cls.root, rel, data)
            when = old if first else old + 3600
            os.utime(os.path.join(cls.root, rel), (when, when))
        cls.result = dupes.find_duplicates(cls.root)

    def _with(self, *paths):
        found = [g for g in self.result["groups"] if set(paths) <= set(g["files"])]
        self.assertEqual(len(found), 1, f"want one group with {paths}, got {found}")
        return found[0]

    def test_a_turned_copy_is_the_same_shape(self):
        g = self._with(self.HOOK, self.HOOK_TURNED)
        self.assertEqual((g["tier"], g["how"]), ("shape", "Turned 90°"))
        self.assertGreaterEqual(g["score"], 0.99)
        self.assertLessEqual(g["score"], 1.0)

    def test_a_copy_at_twice_the_size_is_the_same_shape(self):
        g = self._with(self.STAND, self.STAND_BIG)
        self.assertEqual((g["tier"], g["how"]), ("shape", "Scaled to 200%"))

    def test_a_remeshed_copy_is_the_same_shape(self):
        g = self._with(self.CYL, self.CYL_FINE)
        self.assertEqual((g["tier"], g["how"]), ("shape", "Fewer triangles"))
        self.assertLess(g["score"], 1.0)

    def test_a_recentred_slicer_project_is_the_same_triangles_moved(self):
        g = self._with(self.HOLDER, self.HOLDER_PLATE)
        self.assertEqual(g["tier"], "moved")
        self.assertEqual(g["files"], [self.HOLDER_PLATE, self.HOLDER])
        self.assertEqual(g["how"], "Moved 181 mm")      # 128 mm across and 128 mm back on the bed

    def test_a_model_that_only_looks_alike_is_not_matched(self):
        for a, b in ((self.ROUND, self.HEX), (self.COMB, self.COMB_WIDE)):
            self.assertEqual([g for g in self.result["groups"] if a in g["files"] and b in g["files"]], [], (a, b))

    def test_a_pair_already_grouped_is_not_reported_again(self):
        mesh = self._with(self.TRAY, self.TRAY_OBJ)
        self.assertEqual(mesh["tier"], "mesh")
        g = self._with(self.TRAY_TURNED)
        self.assertEqual((g["tier"], g["files"]), ("shape", [self.TRAY_TURNED, self.TRAY]))
        self.assertEqual(g["how"], "Turned 90°")

    def test_a_rescan_reads_only_what_changed(self):
        import json
        memo = {}
        first = dupes.find_duplicates(self.root, memo=memo)
        self.assertIn(self.HOOK_TURNED, memo)
        memo = json.loads(json.dumps(memo))            # as dupesjob keeps it on disk
        read = []
        real = dupes._bytes_of
        dupes._bytes_of = lambda f: read.append(f.rel) or real(f)
        try:
            again = dupes.find_duplicates(self.root, memo=memo)
            self.assertEqual(read, [])
            self.assertEqual(again["groups"], first["groups"])
            path = os.path.join(self.root, self.HOOK_TURNED)
            os.utime(path, (1765000000.0 + 7200, 1765000000.0 + 7200))
            third = dupes.find_duplicates(self.root, memo=memo)
            self.assertEqual(read, [self.HOOK_TURNED])
            self.assertEqual(third["groups"], first["groups"])
        finally:
            dupes._bytes_of = real
            os.utime(path, (1765000000.0 + 3600, 1765000000.0 + 3600))

    def test_the_fast_comparison_of_a_large_project_still_matches(self):
        import demo_library as d
        import dupeshape
        v, t = d.hook()
        tris = np.array([[v[i] for i in f] for f in t], dtype=np.float64)
        fine = tris
        for _ in range(6):              # each triangle in four, six times: 4096 times the triangles
            a, b, c = fine[:, 0], fine[:, 1], fine[:, 2]
            ab, bc, ca = (a + b) / 2, (b + c) / 2, (c + a) / 2
            fine = np.concatenate([np.stack(x, 1) for x in ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))])
        old = dupeshape.FAST_FACES
        dupeshape.FAST_FACES = 100_000
        try:
            fast = dupeshape.signature(fine, fast=True)
            self.assertEqual(dupeshape.signature(tris, fast=True), dupeshape.signature(tris))   # small: all of it
        finally:
            dupeshape.FAST_FACES = old
        self.assertEqual(fast["faces"], len(fine))
        self.assertGreaterEqual(dupeshape.compare(dupeshape.signature(tris), fast), dupeshape.SHAPE_MIN)

class ModelFiles(unittest.TestCase):
    """Units, loose OBJ spacing, empty files and mirror images."""

    # an L with a post: no plane or axis of symmetry
    BOXES = [((-20, -5, 0), (20, 5, 8)), ((-20, 5, 0), (-10, 31, 14)), ((11, -3, 0), (17, 3, 30))]

    def shape(self):
        faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6),
                 (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5)]
        out = []
        for (x0, y0, z0), (x1, y1, z1) in self.BOXES:
            v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                 (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
            out += [[v[i] for i in f] for f in faces]
        return np.array(out, dtype=np.float32)

    def test_3mf_in_inches_reads_in_millimetres(self):
        model = ('<model unit="inch"><resources><object id="1"><mesh><vertices>'
                 '<vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="2" z="1"/></vertices>'
                 '<triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object></resources>'
                 '<build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 1 0 0"/></build></model>')
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("3D/3dmodel.model", model)
        tris = dupes.meshio.read_mesh(b.getvalue(), ".3mf")[0].reshape(-1, 3)
        np.testing.assert_allclose(tris.max(axis=0), [50.8, 50.8, 25.4], rtol=1e-6)

    def test_obj_with_tabs_and_indents(self):
        obj = b"v\t0 0 0\n  v 10 0 0\nv\t0 10 0\n  f\t1 2 3\n"
        self.assertEqual(len(dupes.meshio.read_mesh(obj, ".obj")[0]), 1)

    def test_empty_files_are_not_copies(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        for name in ("one.stl", "two.obj"):
            open(os.path.join(root, name), "wb").close()
        out = dupes.find_duplicates(root)
        self.assertEqual(out["groups"], [])
        self.assertEqual([s["reason"] for s in out["skipped"]], [dupes.EMPTY] * 2)

    def test_a_mirror_image_is_called_mirrored(self):
        ds = dupes.dupeshape
        tris = self.shape()
        mirror = tris[:, [0, 2, 1]] * np.array([-1, 1, 1], dtype=np.float32)
        turned = tris[:, :, [1, 0, 2]] * np.array([-1, 1, 1], dtype=np.float32)
        a = ds.signature(tris)
        self.assertIn("irrored", ds.how(a, ds.signature(mirror)))
        self.assertFalse(ds.only_moved(a, ds.signature(mirror)))
        self.assertNotIn("irrored", ds.how(a, ds.signature(turned)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
