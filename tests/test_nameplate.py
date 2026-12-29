import io
import json
import os
import shutil
import struct
import tempfile
import collections
import unittest
import zipfile
from unittest import mock

import numpy as np

os.environ.setdefault("PRINTS_CACHE", os.path.join(tempfile.gettempdir(), "spooldog-nameplate-cache"))

import nameplate  # noqa: E402  (needs the temp cache path above)
import platefonts  # noqa: E402


class NameplateIconTest(unittest.TestCase):
    def _assert_watertight(self, verts, tris, label=""):
        self.assertGreater(len(verts), 0, f"{label}: empty vertices")
        self.assertGreater(len(tris), 0, f"{label}: empty triangles")
        directed = {}
        undirected = {}
        for tri in tris:
            a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
            self.assertNotEqual(a, b, f"{label}: degenerate tri")
            self.assertNotEqual(b, c, f"{label}: degenerate tri")
            self.assertNotEqual(a, c, f"{label}: degenerate tri")
            for u, v in ((a, b), (b, c), (c, a)):
                directed[(u, v)] = directed.get((u, v), 0) + 1
                k = (u, v) if u < v else (v, u)
                undirected[k] = undirected.get(k, 0) + 1
        bad_u = [e for e, n in undirected.items() if n != 2]
        self.assertEqual(bad_u, [], f"{label}: edges not used twice: {bad_u[:5]}")
        bad_d = [e for e, n in directed.items() if n != 1 or directed.get((e[1], e[0]), 0) != 1]
        self.assertEqual(bad_d, [], f"{label}: mismatched directed half-edges: {bad_d[:5]}")
        v = verts.astype(np.float64)[tris]
        vol = float(np.sum(np.einsum("ij,ij->i", v[:, 0], np.cross(v[:, 1], v[:, 2]))) / 6.0)
        self.assertGreater(vol, 0.0, f"{label}: signed volume must be positive")

    def _base(self):
        return {
            "lines": [{"text": "TEST", "size_mm": 12}],
            "shape": "rounded",
            "plate_mm": 2.0,
            "text_mm": 1.0,
            "margin_mm": 4.0,
            "corner_mm": 3.0,
            "colours": {"plate": "#222222", "text": "#EEEEEE"},
        }

    def _bounds(self, res):
        verts = res["bodies"]["text"][0]
        return verts.min(axis=0), verts.max(axis=0)

    def _span(self, res):
        mn, mx = self._bounds(res)
        return mx - mn

    def test_builtin_icon_builds_beside_text(self):
        import nameplate

        base = self._base()
        plain = nameplate.build(base)
        self.assertTrue(plain["ok"], plain)
        self._assert_watertight(*plain["bodies"]["plate"], "plain plate")
        self._assert_watertight(*plain["bodies"]["text"], "plain text")
        self.assertIsNone(plain["icon"])

        plain_span = self._span(plain)
        for side in ("left", "right"):
            icon = {"kind": "builtin", "name": "star", "side": side, "scale": 1.0}
            res = nameplate.build(dict(base, icon=icon))
            self.assertTrue(res["ok"], res)
            self._assert_watertight(*res["bodies"]["plate"], f"{side} plate")
            self._assert_watertight(*res["bodies"]["text"], f"{side} text")
            self.assertEqual(res["icon"]["kind"], "builtin")
            self.assertEqual(res["icon"]["name"], "star")
            self.assertEqual(res["icon"]["side"], side)
            self.assertAlmostEqual(res["icon"]["size_mm"][1], float(plain_span[1]), delta=0.5)
            self.assertGreater(res["icon"]["size_mm"][0], 0.0)
            self.assertGreater(float(self._span(res)[0]), float(plain_span[0]) + 1.0)
            self.assertGreater(res["size_mm"][0], plain["size_mm"][0])

    def test_svg_logo_builds_and_keeps_even_odd_holes(self):
        import nameplate

        base = self._base()
        circle_svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="5"/></svg>'
        plain = nameplate.build(base)
        self.assertTrue(plain["ok"], plain)
        plain_span = self._span(plain)

        circle = {"kind": "svg", "side": "right", "scale": 0.5, "svg": circle_svg}
        res_circle = nameplate.build(dict(base, icon=circle))
        self.assertTrue(res_circle["ok"], res_circle)
        self._assert_watertight(*res_circle["bodies"]["plate"], "circle plate")
        self._assert_watertight(*res_circle["bodies"]["text"], "circle text")
        self.assertEqual(res_circle["icon"]["kind"], "svg")
        self.assertEqual(res_circle["icon"]["side"], "right")
        self.assertAlmostEqual(res_circle["icon"]["size_mm"][1], 0.5 * float(plain_span[1]), delta=0.5)
        self.assertGreater(float(self._span(res_circle)[0]), float(plain_span[0]) + 1.0)

        ring_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20">'
            '<path fill-rule="evenodd" d="M2 2 L18 2 L18 18 L2 18 Z '
            'M6 6 L14 6 L14 14 L6 14 Z"/></svg>'
        )
        ring = {"kind": "svg", "side": "left", "scale": 0.75, "svg": ring_svg}
        res_ring = nameplate.build(dict(base, icon=ring))
        self.assertTrue(res_ring["ok"], res_ring)
        self._assert_watertight(*res_ring["bodies"]["plate"], "ring plate")
        self._assert_watertight(*res_ring["bodies"]["text"], "ring text")
        self.assertEqual(res_ring["icon"]["kind"], "svg")
        self.assertEqual(res_ring["icon"]["side"], "left")
        self.assertAlmostEqual(res_ring["icon"]["size_mm"][1], 0.75 * float(plain_span[1]), delta=0.5)
        self.assertGreater(float(self._span(res_ring)[0]), float(plain_span[0]) + 1.0)

    def test_bad_svg_and_bad_icon_are_refused_plainly(self):
        import nameplate

        base = self._base()

        unclosed = nameplate.build(dict(base, icon={
            "kind": "svg",
            "side": "right",
            "svg": '<svg xmlns="http://www.w3.org/2000/svg"><path d="M 0 0 L 10 0"/></svg>',
        }))
        self.assertFalse(unclosed["ok"])
        self.assertIn("no closed shapes", unclosed["error"])

        unsupported = nameplate.build(dict(base, icon={
            "kind": "svg",
            "side": "right",
            "svg": '<svg xmlns="http://www.w3.org/2000/svg"><line x1="0" y1="0" x2="10" y2="10"/></svg>',
        }))
        self.assertFalse(unsupported["ok"])
        self.assertIn("cannot build", unsupported["error"])

        _, kind_err = nameplate._normalize_template(dict(base, icon={"kind": "sprite", "side": "right", "name": "star"}))
        self.assertIn("Unknown icon kind", kind_err)

        _, name_err = nameplate._normalize_template(dict(base, icon={"kind": "builtin", "side": "right", "name": "rocket"}))
        self.assertIn("built-in", name_err)

        _, side_err = nameplate._normalize_template(dict(base, icon={"kind": "builtin", "side": "middle", "name": "star"}))
        self.assertIn("Unknown icon side", side_err)

        none_norm, none_err = nameplate._normalize_template(dict(base, icon={"kind": "builtin", "side": "none", "name": "star"}))
        self.assertIsNone(none_err)
        self.assertIsNone(none_norm["icon"])

    def test_svg_transforms_compose_in_order(self):
        import nameplate

        # translate then scale: a 1x1 square at the origin lands at x 10..12.
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20">'
               '<g transform="translate(10 0)"><rect transform="scale(2)" width="1" height="1"/></g>'
               '<rect transform="translate(10 5) scale(2)" width="1" height="1"/></svg>')
        contours, _ = nameplate._svg_contours(svg)
        self.assertEqual(len(contours), 2)
        for c in contours:
            xs = [x for x, _y in c]
            self.assertAlmostEqual(min(xs), 10.0, places=6)
            self.assertAlmostEqual(max(xs), 12.0, places=6)

    def test_face_down_flush_icon_prints_level_with_the_plate(self):
        import nameplate

        base = self._base()
        plain = nameplate.build(dict(base, face_down=True))
        self.assertTrue(plain["ok"], plain)
        self._assert_watertight(*plain["bodies"]["plate"], "face down plain plate")
        self._assert_watertight(*plain["bodies"]["text"], "face down plain text")
        plain_span = self._span(plain)

        for side in ("left", "right"):
            icon = {"kind": "builtin", "name": "gear", "side": side, "scale": 0.8}
            res = nameplate.build(dict(base, face_down=True, icon=icon))
            self.assertTrue(res["ok"], res)
            self._assert_watertight(*res["bodies"]["plate"], f"face down {side} icon plate")
            self._assert_watertight(*res["bodies"]["text"], f"face down {side} icon text")
            self.assertEqual(res["icon"]["kind"], "builtin")
            self.assertEqual(res["icon"]["name"], "gear")
            self.assertEqual(res["icon"]["side"], side)
            mn, mx = self._bounds(res)
            self.assertAlmostEqual(float(mn[2]), 0.0, delta=0.01)
            self.assertAlmostEqual(float(mx[2]), 1.0, delta=0.01)
            self.assertGreater(float(self._span(res)[0]), float(plain_span[0]) + 1.0)
            self.assertGreater(res["size_mm"][0], plain["size_mm"][0])

    def test_icons_work_with_hanging_choices(self):
        import nameplate

        base = self._base()
        for side in ("left", "right"):
            icon = {"kind": "builtin", "name": "gear", "side": side, "scale": 0.7}
            for fixing in ("none", "keyring", "screws", "slot"):
                res = nameplate.build(dict(base, fixing=fixing, icon=icon))
                self.assertTrue(res["ok"], (fixing, side, res))
                self._assert_watertight(*res["bodies"]["plate"], f"{fixing} {side} plate")
                self._assert_watertight(*res["bodies"]["text"], f"{fixing} {side} text")
                self.assertEqual(res["icon"]["kind"], "builtin")
                self.assertEqual(res["icon"]["name"], "gear")
                self.assertEqual(res["icon"]["side"], side)
                self.assertGreater(res["icon"]["size_mm"][0], 0.0)

    def test_icon_keeps_the_content_centred_and_inside_the_plate(self):
        import nameplate

        base = self._base()
        margin = base["margin_mm"]
        logos = (
            {"kind": "builtin", "name": "star", "scale": 1.0},
            {"kind": "builtin", "name": "paw", "scale": 1.25},
            {"kind": "svg", "scale": 1.0, "svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                                                 '<circle cx="5" cy="5" r="5"/></svg>'},
        )

        for shape in ("rounded", "oval"):
            for fixing in ("none", "screws", "slot", "keyring"):
                for logo in logos:
                    for side in ("left", "right"):
                        icon = dict(logo, side=side)
                        res = nameplate.build(dict(base, shape=shape, fixing=fixing, icon=icon))
                        label = f"{shape} {fixing} {logo['kind']} {side}"
                        self.assertTrue(res["ok"], (label, res))
                        self._assert_watertight(*res["bodies"]["plate"], f"{label} plate")
                        self._assert_watertight(*res["bodies"]["text"], f"{label} content")
                        mn, mx = self._bounds(res)
                        pmn, pmx = res["bodies"]["plate"][0].min(axis=0), res["bodies"]["plate"][0].max(axis=0)
                        for axis in (0, 1):
                            self.assertGreater(float(mn[axis]) - float(pmn[axis]), margin - 0.05,
                                               f"{label}: content over the plate edge at {mn[axis]:.2f}")
                            self.assertGreater(float(pmx[axis]) - float(mx[axis]), margin - 0.05,
                                               f"{label}: content over the plate edge at {mx[axis]:.2f}")
                        if fixing != "keyring":
                            self.assertAlmostEqual(float(mn[0] + mx[0]), 0.0, delta=0.05,
                                                   msg=f"{label}: content off-centre by {0.5 * (mn[0] + mx[0]):.2f} mm")

    def test_batch_carries_the_icon_to_every_plate(self):
        import nameplate

        td = tempfile.mkdtemp(prefix="printdeck-nameplate-icon-batch-")
        self.addCleanup(shutil.rmtree, td, True)
        path = os.path.join(td, "icons.3mf")
        icon = {"kind": "builtin", "name": "home", "side": "right", "scale": 0.7}
        base_batch = {
            "batch": True,
            "names": [["ALPHA"], ["BRAVO"]],
            "line_sizes": [12.0, 7.0],
            "printer": "Test 220",
            "bed_origin": [0.0, 0.0],
            "bed_known": True,
            "bed_mm": [220.0, 220.0],
            "shape": "rounded",
            "plate_mm": 2.0,
            "text_mm": 1.0,
            "margin_mm": 4.0,
            "corner_mm": 3.0,
            "hole": None,
            "colour_change": True,
            "colours": {"plate": "#222222", "text": "#EEEEEE"},
            "nozzle_mm": 0.4,
            "icon": icon,
        }

        seen = []
        real_build = nameplate.build

        def spy(spec, font_path=nameplate.DEFAULT_FONT):
            seen.append(dict(spec))
            return real_build(spec, font_path=font_path)

        with mock.patch.object(nameplate, "build", spy):
            res = nameplate.write_batch_3mf(base_batch, path)

        self.assertTrue(res["ok"], res)
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(len(seen), 2)
        for single in seen:
            self.assertEqual(single.get("icon"), icon)

    def test_icon_api_lists_builtin_icons(self):
        import nameplate

        status, out = nameplate.api_nameplate_icons()
        self.assertEqual(status, 200)
        names = {item["name"] for item in out["icons"]}
        import plateicons

        self.assertEqual(names, set(nameplate.ICONS) | set(plateicons.SHAPES))
        for item in out["icons"]:
            self.assertTrue(item["label"])
            self.assertTrue(item["svg"].startswith("<svg"))
            self.assertIn("<path", item["svg"])


class NameplateQRTest(unittest.TestCase):
    """An optional text or link cut into the back of the plate as a shallow recessed QR code."""

    def _assert_watertight(self, verts, tris, label=""):
        self.assertGreater(len(verts), 0, f"{label}: empty vertices")
        self.assertGreater(len(tris), 0, f"{label}: empty triangles")
        directed = {}
        undirected = {}
        for tri in tris:
            a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
            self.assertNotEqual(a, b, f"{label}: degenerate tri")
            self.assertNotEqual(b, c, f"{label}: degenerate tri")
            self.assertNotEqual(a, c, f"{label}: degenerate tri")
            for u, v in ((a, b), (b, c), (c, a)):
                directed[(u, v)] = directed.get((u, v), 0) + 1
                k = (u, v) if u < v else (v, u)
                undirected[k] = undirected.get(k, 0) + 1
        bad_u = [e for e, n in undirected.items() if n != 2]
        self.assertEqual(bad_u, [], f"{label}: edges not used twice: {bad_u[:5]}")
        bad_d = [e for e, n in directed.items() if n != 1 or directed.get((e[1], e[0]), 0) != 1]
        self.assertEqual(bad_d, [], f"{label}: mismatched directed half-edges: {bad_d[:5]}")
        v = verts.astype(np.float64)[tris]
        vol = float(np.sum(np.einsum("ij,ij->i", v[:, 0], np.cross(v[:, 1], v[:, 2]))) / 6.0)
        self.assertGreater(vol, 0.0, f"{label}: signed volume must be positive")

    def _base(self):
        return {
            "lines": [{"text": "TEST", "size_mm": 26}],
            "shape": "rounded",
            "plate_mm": 2.0,
            "text_mm": 1.0,
            "margin_mm": 4.0,
            "corner_mm": 3.0,
            "colours": {"plate": "#222222", "text": "#EEEEEE"},
        }

    def _caps_at(self, verts, tris, z):
        """Triangles lying flat on the plane z, i.e. the faces a viewer sees looking at that face."""
        caps = []
        for tri in tris:
            a, b, c = verts[int(tri[0])], verts[int(tri[1])], verts[int(tri[2])]
            if max(abs(float(a[2]) - z), abs(float(b[2]) - z), abs(float(c[2]) - z)) < 1e-3:
                caps.append((float(a[0]), float(a[1]), float(b[0]), float(b[1]), float(c[0]), float(c[1])))
        return caps

    @staticmethod
    def _covered(px, py, caps):
        for ax, ay, bx, by, cx, cy in caps:
            c1 = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
            c2 = (cx - bx) * (py - by) - (cy - by) * (px - bx)
            c3 = (ax - cx) * (py - cy) - (ay - cy) * (px - cx)
            if (c1 >= -1e-6 and c2 >= -1e-6 and c3 >= -1e-6) or (c1 <= 1e-6 and c2 <= 1e-6 and c3 <= 1e-6):
                return True
        return False

    def _grid_from_caps(self, caps, q, face_down):
        """Sample the code square off faces lying on the back plane: 1 where material is missing."""
        cells = int(round(q["side_mm"] / q["module_mm"]))
        cx, cy = q["center_mm"]
        grid = []
        for r in range(cells):
            row = []
            for c in range(cells):
                ux = (c + 0.5 - cells * 0.5) * q["module_mm"]
                vy = (cells * 0.5 - r - 0.5) * q["module_mm"]
                px = cx + ux if face_down else cx - ux
                row.append(0 if self._covered(px, cy + vy, caps) else 1)
            grid.append(row)
        return grid

    def _back_matrix(self, res, face_down):
        """The code area as read off the built plate."""
        verts, tris = res["bodies"]["plate"]
        z_back = res["size_mm"][2] if face_down else 0.0
        caps = self._caps_at(verts, tris, z_back)
        self.assertTrue(caps, "no faces on the back of the plate")
        return self._grid_from_caps(caps, res["qr"], face_down)

    def _viewer_faces(self, path):
        """The faces of a draft 3mf as the preview viewer receives them (the draft_mesh pipeline)."""
        import config
        import meshio

        with open(path, "rb") as f:
            tris, slots, palette = meshio.read_mesh(f.read(), ".3mf")
        total = len(tris)
        tris, slots = meshio.simplify(tris, slots, config.MAX_FACES)
        raw = meshio.encode(tris, slots, palette, total)
        self.assertEqual(raw[:4], b"PMSH")
        head_len = int.from_bytes(raw[8:12], "little")
        head = json.loads(raw[12:12 + head_len].decode())
        flat = np.frombuffer(raw[12 + head_len:], dtype="<u2").reshape(-1, 3).astype(np.float64)
        faces = (flat * np.asarray(head["scale"]) + np.asarray(head["lo"])).reshape(-1, 3, 3)
        self.assertEqual(len(faces), head["n"])
        return faces

    def _assert_matrix_is_the_code(self, res, text, face_down, label):
        import nameplate

        grid = self._back_matrix(res, face_down)
        code, _version = nameplate._qr_encode(text)
        q = nameplate._QR_QUIET_MODULES
        cells = len(code) + 2 * q
        self.assertEqual(len(grid), cells, label)
        band = [v for r, row in enumerate(grid) for c, v in enumerate(row) if r < q or r >= cells - q or c < q or c >= cells - q]
        self.assertEqual(band, [0] * len(band), f"{label}: the quiet zone is not solid")
        inner = [row[q:-q] for row in grid[q:-q]]
        self.assertEqual(inner, code, f"{label}: the code read off the back does not match the text")

    def test_preview_paints_the_code_and_leaves_the_file_alone(self):
        for plate, paint in (("#FFFFFF", "#101010"), ("#000000", "#F4F4F4"), ("#C62828", "#F4F4F4")):
            spec = dict(self._base(), qr="https://example.org/a", colours={"plate": plate, "text": "#888888"})
            res = nameplate.build(spec)
            self.assertEqual(res["overlay"]["colour"], paint)
            self.assertTrue(res["overlay"]["rects"])
            self.assertEqual({r[4] for r in res["overlay"]["rects"]}, {-0.02})
        self.assertIsNone(nameplate.build(self._base())["overlay"])

    def test_no_qr_and_blank_qr_build_the_same_plate(self):
        import nameplate

        plain = nameplate.build(self._base())
        self.assertTrue(plain["ok"], plain)
        self.assertIsNone(plain["qr"])
        for blank in (None, "", "   "):
            res = nameplate.build(dict(self._base(), qr=blank))
            self.assertTrue(res["ok"], res)
            self.assertIsNone(res["qr"])
            for body in ("plate", "text"):
                self.assertTrue(np.array_equal(plain["bodies"][body][0], res["bodies"][body][0]), body)
                self.assertTrue(np.array_equal(plain["bodies"][body][1], res["bodies"][body][1]), body)

    def test_qr_is_cut_into_the_back_of_the_plate(self):
        import nameplate

        text = "hello"
        for face_down in (False, True):
            tag = "face down" if face_down else "face up"
            res = nameplate.build(dict(self._base(), qr=text, face_down=face_down))
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["warnings"], [], res)
            self._assert_watertight(*res["bodies"]["plate"], f"{tag} plate")
            self._assert_watertight(*res["bodies"]["text"], f"{tag} text")
            q = res["qr"]
            self.assertEqual(q["chars"], len(text))
            self.assertEqual(q["depth_mm"], nameplate._QR_DEPTH_MM)
            self.assertGreaterEqual(q["module_mm"], nameplate._QR_MIN_MODULE_MM)
            self.assertLessEqual(q["side_mm"], res["size_mm"][1] - 2.0 * nameplate._QR_EDGE_CLEAR_MM + 1e-6, tag)
            verts = res["bodies"]["plate"][0]
            back = res["size_mm"][2] if face_down else 0.0
            floor = back - nameplate._QR_DEPTH_MM if face_down else back + nameplate._QR_DEPTH_MM
            zs = sorted({round(float(z), 3) for z in verts[:, 2]})
            self.assertIn(round(back, 3), zs)
            self.assertIn(round(floor, 3), zs, f"{tag}: no recess floor")
            self._assert_matrix_is_the_code(res, text, face_down, tag)

    def test_the_code_survives_the_mesh_the_preview_viewer_draws(self):
        """What the viewer fetches is the draft 3mf pushed through meshio, so the code is checked there too."""
        import nameplate

        for text in ("hi", "https://example.com/p/42"):
            for face_down in (False, True):
                tag = f"{text[:18]!r} {'face down' if face_down else 'face up'}"
                td = tempfile.mkdtemp(prefix="spooldog-nameplate-qr-mesh-")
                self.addCleanup(shutil.rmtree, td, True)
                path = os.path.join(td, "qr.3mf")
                res = nameplate.write_3mf(dict(self._base(), qr=text, face_down=face_down), path)
                self.assertTrue(res.get("ok"), res)

                faces = self._viewer_faces(path)
                z_back = res["size_mm"][2] if face_down else 0.0
                caps = [(float(a[0]), float(a[1]), float(b[0]), float(b[1]), float(c[0]), float(c[1]))
                        for a, b, c in faces
                        if max(abs(float(a[2]) - z_back), abs(float(b[2]) - z_back),
                               abs(float(c[2]) - z_back)) < 1e-3]
                self.assertTrue(caps, f"{tag}: the viewer mesh has no faces on the back of the plate")

                code, _version = nameplate._qr_encode(text)
                quiet = nameplate._QR_QUIET_MODULES
                grid = self._grid_from_caps(caps, res["qr"], face_down)
                self.assertEqual(len(grid), len(code) + 2 * quiet, tag)
                band = [v for r, row in enumerate(grid) for c, v in enumerate(row)
                        if r < quiet or r >= len(grid) - quiet or c < quiet or c >= len(grid) - quiet]
                self.assertEqual(band, [0] * len(band), f"{tag}: the quiet zone is not solid in the viewer mesh")
                self.assertEqual([row[quiet:-quiet] for row in grid[quiet:-quiet]], code,
                                 f"{tag}: the viewer mesh lost the code")

    def test_qr_works_with_every_hanging_choice(self):
        import nameplate

        text = "https://example.com/p/42"
        for fixing in ("none", "keyring", "screws", "slot"):
            for face_down in (False, True):
                tag = f"{fixing} {'down' if face_down else 'up'}"
                spec = dict(self._base(), qr=text, fixing=fixing, face_down=face_down)
                if fixing == "keyring":
                    spec["hole"] = {"d_mm": 4.0, "wall_mm": 2.5}
                res = nameplate.build(spec)
                self.assertTrue(res["ok"], tag)
                self._assert_watertight(*res["bodies"]["plate"], f"{tag} plate")
                self._assert_watertight(*res["bodies"]["text"], f"{tag} text")
                self.assertIsNotNone(res["qr"], tag)
                self._assert_matrix_is_the_code(res, text, face_down, tag)

    def test_longer_text_grows_the_plate_and_says_so(self):
        import nameplate

        text = "https://example.com/" + "x" * 40
        plain = nameplate.build(self._base())
        res = nameplate.build(dict(self._base(), qr=text))
        self.assertTrue(res["ok"], res)
        self._assert_watertight(*res["bodies"]["plate"], "grown plate")
        self.assertGreater(res["qr"]["version"], 1)
        self.assertGreater(res["size_mm"][1], plain["size_mm"][1])
        self.assertGreaterEqual(res["qr"]["module_mm"], nameplate._QR_MIN_MODULE_MM)
        self.assertEqual(len(res["warnings"]), 1, res["warnings"])
        self.assertIn("QR code", res["warnings"][0])

    def test_growth_keeps_the_hanging_layout_where_it_belongs(self):
        import nameplate

        long_link = "https://example.com/" + "x" * 36
        for fixing in ("none", "keyring", "screws"):
            spec = self._base()
            spec["qr"] = long_link
            spec["fixing"] = fixing
            if fixing == "keyring":
                spec["hole"] = {"d_mm": 4.0, "wall_mm": 2.5}
            plain = nameplate.build({k: v for k, v in spec.items() if k != "qr"})
            self.assertTrue(plain["ok"], fixing)
            res = nameplate.build(spec)
            self.assertTrue(res["ok"], (fixing, res))
            self.assertTrue(res["warnings"], fixing)
            self._assert_watertight(*res["bodies"]["plate"], f"{fixing} grown plate")
            self._assert_matrix_is_the_code(res, long_link, False, fixing)
            self.assertGreater(res["size_mm"][1], plain["size_mm"][1], f"{fixing}: grew the wrong way")
            self.assertAlmostEqual(res["size_mm"][0], plain["size_mm"][0], places=3, msg=fixing)

        slot = dict(self._base(), lines=[{"text": "I", "size_mm": 26}], qr="https://example.com/a", fixing="slot")
        plain_slot = nameplate.build({k: v for k, v in slot.items() if k != "qr"})
        self.assertTrue(plain_slot["ok"], plain_slot)
        res_slot = nameplate.build(slot)
        self.assertTrue(res_slot["ok"], res_slot)
        self.assertTrue(res_slot["warnings"], res_slot)
        self._assert_watertight(*res_slot["bodies"]["plate"], "slot grown plate")
        self._assert_matrix_is_the_code(res_slot, "https://example.com/a", False, "slot")
        self.assertGreater(max(res_slot["size_mm"][:2]), max(plain_slot["size_mm"][:2]), "slot: did not grow")
        for axis in (0, 1):
            self.assertGreaterEqual(res_slot["size_mm"][axis], plain_slot["size_mm"][axis], "slot: plate shrank")

    def test_unusable_qr_text_is_refused_with_a_plain_message(self):
        import nameplate

        base = self._base()
        for bad in ("x" * 101, 12, True, ["a"], {"link": "x"}):
            res = nameplate.build(dict(base, qr=bad))
            self.assertFalse(res["ok"], bad)
            self.assertEqual(res["error"], nameplate._QR_TEXT_ERROR, bad)
        res = nameplate.build(dict(base, qr="x" * 101))
        self.assertEqual(res["error"], nameplate._QR_TEXT_ERROR)

    def test_plate_that_cannot_hold_a_readable_code_is_refused(self):
        import nameplate

        thin = nameplate.build(dict(self._base(), plate_mm=0.5, qr="hello"))
        self.assertFalse(thin["ok"], thin)
        self.assertEqual(thin["error"], nameplate._QR_THIN_ERROR)

    def test_a_short_name_still_gets_its_code_and_pockets(self):
        """The form promises a bigger plate, so a link beside a short name is never refused, however it hangs."""
        import nameplate

        for name in ("I", "Sam"):
            for shape in ("rounded", "oval"):
                for fixing in ("none", "keyring", "screws", "slot"):
                    for text, pockets in (("x" * 100, []), ("https://example.org/a", ["magnet_10x3", "nfc_25"])):
                        tag = (name, shape, fixing, len(text))
                        res = nameplate.build(dict(self._base(), lines=[{"text": name, "size_mm": 10}], shape=shape,
                                                   fixing=fixing, qr=text, pockets=pockets))
                        self.assertTrue(res["ok"], (tag, res.get("error")))
                        self._assert_watertight(*res["bodies"]["plate"], str(tag))
                        q = res["qr"]
                        self.assertGreaterEqual(q["module_mm"], nameplate._QR_MIN_MODULE_MM, tag)
                        for axis in (0, 1):
                            self.assertLessEqual(abs(q["center_mm"][axis]) + 0.5 * q["side_mm"],
                                                 0.5 * res["size_mm"][axis] - 1.0, tag)
                        self.assertEqual(sum("QR code" in w for w in res["warnings"]), 1, res["warnings"])
                        if not pockets:
                            self._assert_matrix_is_the_code(res, text, False, str(tag))

    def test_every_plate_of_a_batch_gets_the_filament_swap(self):
        import re

        import nameplate

        norm, err = nameplate._normalize_batch_spec(
            {"names": [["Name %d" % i] for i in range(60)], "lines": [{"size_mm": 14}], "colour_change": True})
        self.assertIsNone(err)
        td = tempfile.mkdtemp(prefix="spooldog-nameplate-swap-")
        try:
            path = os.path.join(td, "many.3mf")
            res = nameplate.write_batch_3mf(norm, path)
            self.assertTrue(res["ok"], res)
            self.assertGreater(res["plates"], 1)
            with zipfile.ZipFile(path) as z:
                xml = z.read("Metadata/custom_gcode_per_layer.xml").decode()
            self.assertEqual(re.findall(r'<plate_info id="(\d+)"/>', xml), [str(n + 1) for n in range(res["plates"])])
            self.assertEqual(xml.count('gcode="color_change"'), res["plates"])
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_the_code_keeps_clear_of_hanging_holes_and_edges(self):
        import nameplate

        plate_w, plate_h = 90.0, 50.0
        outer = nameplate._rounded_rect_contour(plate_w, plate_h, 3.0)
        hx, hy = -plate_w * 0.5 + 12.0, 0.0
        hole = [[hx + px, hy + py] for px, py in nameplate._oval_contour(8.0, 8.0)]
        hx0, hy0, hx1, hy1 = nameplate._qr_hole_bounds(hole)

        placed = nameplate._qr_fit(plate_w, plate_h, outer, [hole], 25)
        self.assertIsNotNone(placed)
        cx, cy, half, module = placed
        self.assertGreaterEqual(module, nameplate._QR_MIN_MODULE_MM)
        self.assertGreaterEqual(cx - half, -plate_w * 0.5 + nameplate._QR_EDGE_CLEAR_MM)
        self.assertLessEqual(cx + half, plate_w * 0.5 - nameplate._QR_EDGE_CLEAR_MM)
        self.assertGreaterEqual(cy - half, -plate_h * 0.5 + nameplate._QR_EDGE_CLEAR_MM)
        self.assertLessEqual(cy + half, plate_h * 0.5 - nameplate._QR_EDGE_CLEAR_MM)

        clear = nameplate._QR_HOLE_CLEAR_MM
        overlaps_hole = (
            cx + half > hx0 - clear
            and cx - half < hx1 + clear
            and cy + half > hy0 - clear
            and cy - half < hy1 + clear
        )
        self.assertFalse(overlaps_hole, "the code square was placed on top of the hanging hole")

        self.assertIsNone(nameplate._qr_fit(30.0, 22.0, nameplate._rounded_rect_contour(30.0, 22.0, 3.0), [], 41))

    def test_encoder_matches_reference_vectors_for_two_short_strings(self):
        """Whole matrices for two short strings, taken from python-qrcode 8.3.1 (byte mode, error M).

        The reference library lives outside the repo; the vectors below are its output for the same
        two strings, and the module's own encoder reproduces them exactly.
        """
        import nameplate

        vectors = {
            "hi": (1, 21, [
                "111111100111101111111",
                "100000100110101000001",
                "101110101101101011101",
                "101110101100101011101",
                "101110101001101011101",
                "100000101100101000001",
                "111111101010101111111",
                "000000001011100000000",
                "101111100000101111100",
                "011101010010100100001",
                "001100110101010011110",
                "111010000100000110100",
                "111010100001010010101",
                "000000001001111001001",
                "111111100010101100010",
                "100000101111111001001",
                "101110101000100100100",
                "101110101110100100100",
                "101110101001010011100",
                "100000100110000110100",
                "111111101011010011110",
            ]),
            "https://example.com/p/7": (2, 25, [
                "1111111000011100101111111",
                "1000001001100111101000001",
                "1011101011001010001011101",
                "1011101010011111001011101",
                "1011101010011100101011101",
                "1000001010101011001000001",
                "1111111010101010101111111",
                "0000000011100010100000000",
                "1011111000000100001111100",
                "0100000101001100010100010",
                "0010001100010111100101011",
                "0110110000000011101100001",
                "1011101100111111011010111",
                "1011010001000010100101010",
                "1000111001011001001111011",
                "1010100011110001111110001",
                "1001101001110100111110100",
                "0000000010001101100011000",
                "1111111001000110101010111",
                "1000001011001010100011010",
                "1011101010101101111110111",
                "1011101011000011011011111",
                "1011101010011111000001101",
                "1000001000110010110111001",
                "1111111010011000011111111",
            ]),
        }

        for text, (version, size, rows) in vectors.items():
            grid, got_version = nameplate._qr_encode(text)
            self.assertEqual(got_version, version, text)
            self.assertEqual(len(grid), size, text)
            self.assertEqual(["".join(str(v) for v in row) for row in grid], rows, text)

        codewords = nameplate._qr_codewords(b"hi", 1)
        self.assertEqual(codewords[:4], [64, 38, 134, 144], codewords)
        self.assertEqual(len(codewords), 26, codewords)

    def test_encoder_picks_the_lowest_penalty_mask_like_the_reference(self):
        import nameplate

        for text in ("hi", "https://example.com/p/7"):
            data = text.encode("utf-8")
            grid, version = nameplate._qr_encode(text)
            size = nameplate._qr_matrix_size(version)
            reserved = nameplate._qr_reserved_cells(version)
            fn = nameplate._qr_function_modules(version)

            def masked(mask):
                data_grid = [[0] * size for _ in range(size)]
                nameplate._qr_place_codewords(data_grid, reserved, version, data)
                out = [row[:] for row in data_grid]
                for r in range(size):
                    for c in range(size):
                        if reserved[r][c]:
                            out[r][c] = fn[r][c]
                        elif nameplate._QR_MASK_FN[mask](r, c):
                            out[r][c] ^= 1
                bits = nameplate._qr_format_bits(mask)
                for r, c, bit in nameplate._qr_format_positions(size):
                    out[r][c] = bits[bit]
                return out

            scores = [nameplate._qr_mask_penalty(masked(mask)) for mask in range(8)]
            chosen = next(mask for mask in range(8) if masked(mask) == grid)
            self.assertEqual(chosen, min(range(8), key=lambda mask: scores[mask]), (text, scores))

    def test_versions_and_matrix_sizes_follow_byte_mode_limits(self):
        import nameplate

        for byte_len, version in ((1, 1), (14, 1), (15, 2), (26, 2), (27, 3), (42, 3), (43, 4), (62, 4), (63, 5), (84, 5), (85, 6), (100, 6)):
            self.assertEqual(nameplate._qr_pick_version(byte_len), version, byte_len)
        self.assertEqual(len(nameplate._qr_encode("x" * 100)[0]), 41)
        with self.assertRaises(ValueError) as ctx:
            nameplate._qr_pick_version(107)
        self.assertEqual(str(ctx.exception), nameplate._QR_TOO_LONG_ERROR)

    def test_batch_carries_the_qr_to_every_plate(self):
        import nameplate

        td = tempfile.mkdtemp(prefix="spooldog-nameplate-qr-batch-")
        self.addCleanup(shutil.rmtree, td, True)
        path = os.path.join(td, "qr.3mf")
        text = "https://example.com/p/1234"
        base_batch = {
            "batch": True,
            "names": [["ALPHA"], ["BRAVO"]],
            "line_sizes": [26.0, 7.0],
            "printer": "Test 220",
            "bed_origin": [0.0, 0.0],
            "bed_known": True,
            "bed_mm": [220.0, 220.0],
            "shape": "rounded",
            "plate_mm": 2.0,
            "text_mm": 1.0,
            "margin_mm": 4.0,
            "corner_mm": 3.0,
            "hole": None,
            "colour_change": True,
            "colours": {"plate": "#222222", "text": "#EEEEEE"},
            "nozzle_mm": 0.4,
            "qr": text,
        }

        seen = []
        real_build = nameplate.build

        def spy(spec, font_path=nameplate.DEFAULT_FONT):
            seen.append(dict(spec))
            return real_build(spec, font_path=font_path)

        with mock.patch.object(nameplate, "build", spy):
            res = nameplate.write_batch_3mf(base_batch, path)

        self.assertTrue(res["ok"], res)
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(len(seen), 2)
        for single in seen:
            self.assertEqual(single.get("qr"), text)

    def test_normalize_specs_keep_trimmed_qr_text(self):
        import nameplate

        norm, err = nameplate._normalize_spec(dict(self._base(), lines=[{"text": "TEST", "size_mm": 26}], qr="  https://example.com/a  "))
        self.assertIsNone(err, err)
        self.assertEqual(norm["qr"], "https://example.com/a")

        norm, err = nameplate._normalize_spec(dict(self._base(), lines=[{"text": "TEST", "size_mm": 26}], qr="   "))
        self.assertIsNone(err, err)
        self.assertIsNone(norm["qr"])

        _norm, err = nameplate._normalize_spec(dict(self._base(), lines=[{"text": "TEST", "size_mm": 26}], qr="x" * 101))
        self.assertEqual(err, nameplate._QR_TEXT_ERROR)

        bed = {"printer": None, "bed_mm": [220.0, 220.0], "bed_origin": [0.0, 0.0], "bed_known": False, "nozzle_mm": 0.4}
        with mock.patch.object(nameplate, "_resolve_printer_bed", lambda _arg: (dict(bed), None)):
            norm, err = nameplate._normalize_batch_spec({
                "names": [["ALPHA"]],
                "shape": "rounded",
                "plate_mm": 2.0,
                "qr": "https://example.com/b",
            })
        self.assertIsNone(err, err)
        self.assertEqual(norm["qr"], "https://example.com/b")

        with mock.patch.object(nameplate, "_resolve_printer_bed", lambda _arg: (dict(bed), None)):
            _norm, err = nameplate._normalize_batch_spec({"names": [["ALPHA"]], "qr": 7})
        self.assertEqual(err, nameplate._QR_TEXT_ERROR)


class NameplateOvalSlotTest(unittest.TestCase):
    def test_the_letters_stay_on_an_oval_plate_with_a_lanyard_slot(self):
        for text in ("Al", "Maximiliane Featherstonehaugh"):
            res = nameplate.build({"lines": [{"text": text, "size_mm": 14}, {"text": "Team Blue", "size_mm": 9}],
                                   "shape": "oval", "fixing": "slot"})
            self.assertTrue(res["ok"], res)
            plate, letters = res["bodies"]["plate"][0], res["bodies"]["text"][0]
            half = (plate[:, :2].max(axis=0) - plate[:, :2].min(axis=0)) / 2
            centre = plate[:, :2].min(axis=0) + half
            self.assertLessEqual(float(np.linalg.norm((letters[:, :2] - centre) / half, axis=1).max()), 1.0, text)


class NameplateShapeTest(unittest.TestCase):
    _assert_watertight = NameplateIconTest._assert_watertight

    def _build(self, name="Biscuit", **kw):
        spec = {"lines": [{"text": name, "size_mm": 10}], "fixing": "keyring", "edge": "round",
                "ring": {"pos": "left"}}
        spec.update(kw)
        return nameplate.build(spec)

    def _check(self, res, label):
        self.assertTrue(res["ok"], f"{label}: {res.get('error')}")
        for body in ("plate", "text"):
            self._assert_watertight(*res["bodies"][body], f"{label} {body}")

    def test_every_shape_is_closed_with_a_short_and_a_long_name(self):
        for shape in ("pill", "circle", "rect", "bone", "paw", "heart", "fish", "cat", "letters"):
            for name in ("Bo", "Biscuit 555-0142"):
                self._check(self._build(name, shape=shape), f"{shape} {name}")

    def test_ring_positions_and_border_on_a_fixed_height(self):
        for pos, holes in (("left", 1), ("top", 1), ("corners", 2), ("sides", 2), ("none", 0)):
            for shape in ("rounded", "bone", "letters"):
                res = self._build(shape=shape, ring={"pos": pos}, size={"h_mm": 30}, border={"w_mm": 1.2})
                self._check(res, f"{shape} {pos}")
                self.assertEqual(len(res["holes_mm"]), holes)
                self.assertLessEqual(res["size_mm"][1], 30.01)

    def _assert_on_plate(self, res, ring_reach, label):
        """Every letter point, and a circle round every hole, lies within the plate seen from above."""
        verts, faces = res["bodies"]["plate"]
        tri = np.asarray(verts)[np.asarray(faces)][:, :, :2]
        a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]

        def cross(p, q, x):
            return (q[..., 0] - p[..., 0]) * (x[..., 1] - p[..., 1]) - (q[..., 1] - p[..., 1]) * (x[..., 0] - p[..., 0])

        area = cross(a, b, c)
        flat = np.abs(area) > 1e-6    # walls have no area from above
        a, b, c, sign = a[flat], b[flat], c[flat], np.sign(area[flat])
        turn = np.linspace(0.0, 2.0 * np.pi, 24, endpoint=False)
        ring = ring_reach * np.stack([np.cos(turn), np.sin(turn)], axis=1)
        points = [np.asarray(res["bodies"]["text"][0])[:, :2]]
        points += [ring + hole[:2] for hole in res["holes_mm"]]
        for x in np.concatenate(points):
            hit = (cross(a, b, x) * sign >= -1e-6) & (cross(b, c, x) * sign >= -1e-6) & (cross(c, a, x) * sign >= -1e-6)
            self.assertTrue(hit.any(), f"{label}: nothing under {x}")

    def test_a_ring_tab_stays_on_the_letters_outline(self):
        for size in (14, 16):
            for name in ("Biscuit", "Biscuit 555-0142"):
                res = nameplate.build({"lines": [{"text": name, "size_mm": size}], "shape": "letters",
                                       "fixing": "keyring", "ring": {"pos": "top"}})
                self._check(res, f"{name} {size}")
                self._assert_on_plate(res, 2.5 + 2.8, f"{name} {size}")
                self.assertFalse(any("ring hole" in w for w in res["warnings"]), res["warnings"])

    def test_a_short_second_line_stays_on_the_letters_outline(self):
        for size, margin in ((12, 1), (18, 2)):
            res = nameplate.build({"lines": [{"text": "Bo", "size_mm": size}, {"text": "555-0142", "size_mm": size}],
                                   "shape": "letters", "fixing": "none", "margin_mm": margin})
            self._check(res, f"two lines {size}")
            self._assert_on_plate(res, 0.0, f"two lines {size}")

    def test_small_letters_and_a_thin_wall_are_said(self):
        res = self._build("Biscuit of the long garden", size={"w_mm": 30, "h_mm": 12}, ring={"pos": "none"})
        self._check(res, "tiny")
        self.assertTrue(any("too small to print" in w for w in res["warnings"]), res["warnings"])
        res = self._build(shape="heart", ring={"pos": "left", "edge_mm": 1.5})
        self.assertTrue(any("round the ring hole" in w for w in res["warnings"]), res["warnings"])

    def test_back_features_on_a_drawn_shape(self):
        for face_down in (False, True):
            res = self._build(shape="fish", qr="555-0142", pockets=["magnet_6x2"], face_down=face_down)
            self._check(res, f"fish back {face_down}")
            self.assertTrue(res["qr"] and res["pockets"])

    def test_a_plain_ring_hole_builds_as_before(self):
        old = {"lines": [{"text": "Biscuit", "size_mm": 10}], "hole": {"d_mm": 5, "wall_mm": 3}}
        new = dict(old, ring={"pos": "left", "d_mm": 5, "edge_mm": 3})
        self.assertEqual(nameplate.build(old)["size_mm"], nameplate.build(new)["size_mm"])

    def test_batch_and_preview_carry_the_shape(self):
        status, out = nameplate.api_preview({"names": [["Biscuit"], ["Bo"]], "shape": "bone", "edge": "bevel"})
        self.assertEqual(status, 200, out)
        status, out = nameplate.api_preview({"lines": [{"text": "Bo"}], "shape": "cat", "size": {"h_mm": 22}})
        self.assertEqual(status, 200, out)
        self.assertLessEqual(out["size_mm"][1], 22.01)


    def test_each_name_can_have_its_own_back_on_any_shape_and_font(self):
        base = {"names": [["Biscuit"], ["Bo"]], "shape": "bone", "font": "lobster"}
        own = [{"lines": ["555-0142"]}, None]
        norm, err = nameplate._normalize_batch_spec(dict(base, backs=own))
        self.assertIsNone(err)
        self.assertEqual([b and b["lines"] for b in norm["backs"]], [["555-0142"], None])
        status, out = nameplate.api_preview(dict(base, backs=own))
        self.assertEqual(status, 200, out)
        status, plain = nameplate.api_preview(base)
        self.assertNotEqual(out["key"], plain["key"])
        status, out = nameplate.api_preview(dict(base, backs=[None]))
        self.assertEqual(status, 400, out)

    def test_the_form_gets_the_font_files(self):
        for font_id in platefonts.FONTS:
            self.assertGreater(len(platefonts.font_bytes(font_id, nameplate.DEFAULT_FONT)), 1000)
        with self.assertRaises(platefonts.LetterError):
            platefonts.font_bytes("../server", nameplate.DEFAULT_FONT)


class NameplateLettersTest(unittest.TestCase):
    def _build(self, **extra):
        spec = dict({"lines": [{"text": "Biscuit", "size_mm": 12}]}, **extra)
        norm, err = nameplate._normalize_spec(spec)
        self.assertIsNone(err)
        res = nameplate.build(norm)
        return res

    def _closed(self, res, what):
        self.assertTrue(res["ok"], f"{what}: {res.get('error')}")
        for name, (verts, tris) in res["bodies"].items():
            _, at = np.unique(np.round(verts, 3), axis=0, return_inverse=True)
            edges = collections.Counter((a, b) for t in at.reshape(-1)[tris].tolist()
                                        for a, b in zip(t, t[1:] + t[:1]))
            self.assertTrue(all(edges[(b, a)] == n for (a, b), n in edges.items()), f"{what}: {name} is open")

    def test_every_font_comes_with_a_licence_and_draws_a_name(self):
        for font, (_name, _kind, file) in platefonts.FONTS.items():
            self._closed(self._build(font=font), font)
            if file:
                folder = os.path.join(os.path.dirname(nameplate.DEFAULT_FONT), "plate")
                family = file.split("-")[0].lower()
                self.assertTrue(any(n.startswith(family + "-") and n.endswith(".txt") for n in os.listdir(folder)), font)

    def test_a_letter_the_font_lacks_is_said(self):
        res = self._build(font="marker", lines=[{"text": "Bis\u4e00", "size_mm": 12}])
        self.assertFalse(res["ok"])
        self.assertIn("has no letter \u4e00", res["error"])

    def test_script_letters_join(self):
        import plateletters

        font = platefonts.load(platefonts.path_of("lobster", nameplate.DEFAULT_FONT))
        spec = {"lines": [{"text": "mum", "size_mm": 12}], "font": "lobster"}
        groups, _bbox, _warnings, error = plateletters.layout(spec, nameplate.DEFAULT_FONT)
        self.assertIsNone(error)
        self.assertEqual(len(groups), 1)

    def test_letter_choices_build_closed(self):
        for what, extra in (("spacing", {"spacing_mm": 2, "first_scale": 1.5}),
                            ("outline", {"outline": {"w_mm": 1.2, "colour": "#E0A030"}}),
                            ("cut", {"cut_in": True}),
                            ("curve", {"shape": "circle", "curve": True}),
                            ("icon above", {"icon": {"kind": "builtin", "name": "bone", "side": "above"}})):
            self._closed(self._build(**extra), what)

    def test_text_on_the_back(self):
        back = {"lines": ["555-0142", "I'm chipped"]}
        for what, extra in (("cut", {"back": back}), ("flush", {"back": dict(back, style="flush")}),
                            ("face down", {"back": back, "face_down": True}), ("bone", {"back": back, "shape": "bone"}),
                            ("cut-in front", {"back": back, "cut_in": True})):
            self._closed(self._build(**extra), what)
        res = self._build(back={"lines": ["555-0142"]}, qr="555-0142")
        self.assertFalse(res["ok"])
        self.assertIn("does not fit", res["error"])

    def test_outline_is_a_third_colour_with_its_own_swap(self):
        spec = {"lines": [{"text": "Biscuit"}], "outline": {"w_mm": 1.2, "colour": "#E0A030"}}
        norm, _ = nameplate._normalize_spec(spec)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.3mf")
            self.assertTrue(nameplate.write_3mf(norm, path)["ok"])
            with zipfile.ZipFile(path) as zf:
                self.assertIn('name="Outline"', zf.read("3D/3dmodel.model").decode())
                self.assertEqual(zf.read("Metadata/custom_gcode_per_layer.xml").decode().count("<layer "), 2)

    def test_batch_carries_the_letter_choices(self):
        status, out = nameplate.api_preview({"names": [["Biscuit"], ["Bo"]], "font": "luckiest",
                                             "outline": {"w_mm": 1}, "back": {"lines": ["555-0142"]}})
        self.assertEqual(status, 200, out)

    def test_an_uploaded_font_is_checked(self):
        status, out = platefonts.api_upload(b"not a font")
        self.assertEqual(status, 400)
        status, out = platefonts.api_upload(b"OTTO" + bytes(200))
        self.assertEqual(status, 400)
        with open(nameplate.DEFAULT_FONT, "rb") as f:
            status, out = platefonts.api_upload(f.read())
        self.assertEqual(status, 200, out)
        self._closed(self._build(font=out["id"]), "own font")

    def test_the_default_font_names_a_missing_letter(self):
        lines = [{"text": "Bis\u4e00", "size_mm": 12}]
        res = self._build(lines=lines)
        self.assertFalse(res["ok"])
        self.assertIn("has no letter \u4e00", res["error"])
        status, out = nameplate.api_preview({"names": [["Biscuit"], ["Bis\u4e00"]]})
        self.assertIn("has no letter \u4e00", json.dumps(out, ensure_ascii=False))

    def _crafted(self, change):
        """The default font with some tables replaced."""
        with open(nameplate.DEFAULT_FONT, "rb") as f:
            data = bytearray(f.read())
        for i in range(struct.unpack(">H", data[4:6])[0]):
            at = 12 + 16 * i
            tag, _sum, off, size = struct.unpack(">4sIII", data[at:at + 16])
            new = change(tag.decode("latin1"), bytes(data[off:off + size]))
            if new is not None:
                data[at + 8:at + 16] = struct.pack(">II", len(data), len(new))
                data += new
        return bytes(data)

    def test_an_overlapping_letter_map_is_refused(self):
        n = 3
        sub = struct.pack(">7H", 4, 16 + 8 * n, 0, 2 * n, 0, 0, 0)
        sub += struct.pack(f">{n}H", *[0xFFFE] * n) + bytes(2) + bytes(6 * n)
        cmap = struct.pack(">4HI", 0, 1, 3, 1, 12) + sub
        data = self._crafted(lambda tag, _old: cmap if tag == "cmap" else None)
        self.assertEqual(platefonts.api_upload(data)[0], 400)

    def test_a_letter_of_nested_parts_is_refused(self):
        font = nameplate._TTFont(nameplate.DEFAULT_FONT)
        a = font.glyph_id("A")
        parts = 2000       # "A" this many times over
        glyph = struct.pack(">5h", -1, 0, 0, 0, 0) + b"".join(
            struct.pack(">HHbb", 0x0022 if i < parts - 1 else 0x0002, font.glyph_id("l"), 0, 0) for i in range(parts))
        real = font._data[font._glyf_off:]
        loca = [x + len(glyph) for x in font._loca]
        loca[a], loca[a + 1] = 0, len(glyph)
        # the glyph after "A" moves with the rest and is not read here
        font._data, font._glyf_off, font._loca = glyph + real, 0, loca
        with self.assertRaisesRegex(ValueError, "too many points"):
            font._read_glyph_raw(a)

    def test_a_damaged_letter_is_said(self):
        font = nameplate._TTFont(nameplate.DEFAULT_FONT)
        z = font.glyph_id("Z")

        def damage(tag, old):
            if tag != "glyf":
                return None
            at = font._loca[z]
            return old[:at] + struct.pack(">h", 0x7FFF) + bytes(8) + b"\xff" * (font._loca[z + 1] - at - 10) \
                + old[font._loca[z + 1]:]

        status, out = platefonts.api_upload(self._crafted(damage))
        self.assertEqual(status, 200, out)
        res = self._build(font=out["id"], lines=[{"text": "Zed", "size_mm": 12}])
        self.assertFalse(res["ok"])
        self.assertIn("cannot be read", res["error"])


class NameplateFilesTest(unittest.TestCase):
    def _spec(self, **extra):
        spec, err = nameplate._normalize_spec(dict({"lines": [{"text": "Bo", "size_mm": 10}], "shape": "pill",
                                                    "back": {"lines": ["555-0142"], "size_mm": 4}}, **extra))
        self.assertIsNone(err)
        return spec

    def test_press_in_parts_and_openscad_keep_the_letters(self):
        import platefiles
        for shape in ("pill", "bone", "rounded"):
            with zipfile.ZipFile(io.BytesIO(platefiles.parts(self._spec(shape=shape), 0.15))) as zf:
                sizes = [struct.unpack("<I", zf.read(n)[80:84])[0] for n in ("plate.stl", "letters.stl")]
            self.assertTrue(all(sizes), shape)
            text = platefiles.scad(self._spec(shape=shape)).decode()
            self.assertIn("linear_extrude(text_mm) letters();", text)
            self.assertIn("difference()", text)
        with self.assertRaises(ValueError):
            platefiles.parts(self._spec(plate_mm=1.2), 0.15)

    def test_stl_and_swap_height_come_from_the_draft(self):
        import platefiles
        status, out = nameplate.api_preview(self._spec())
        self.assertEqual(status, 200, out)
        status, (body, name, _) = platefiles.api_file(out["key"], "stl")
        self.assertEqual((status, name), (200, "Bo.stl"))
        self.assertEqual(len(body), 84 + 50 * struct.unpack("<I", body[80:84])[0])
        self.assertEqual(platefiles.swaps_in(nameplate.draft_path(out["key"])), [2.0])
        self.assertEqual(platefiles.api_file(out["key"], "parts", "2")[0], 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
