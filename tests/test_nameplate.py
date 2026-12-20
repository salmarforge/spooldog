import os
import shutil
import tempfile
import unittest
from unittest import mock

import numpy as np

import nameplate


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

        _, name_err = nameplate._normalize_template(dict(base, icon={"kind": "builtin", "side": "right", "name": "moon"}))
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
        self.assertEqual(names, set(nameplate.ICONS))
        for item in out["icons"]:
            self.assertTrue(item["label"])
            self.assertTrue(item["svg"].startswith("<svg"))
            self.assertIn("<path", item["svg"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
