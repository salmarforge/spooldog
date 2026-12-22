"""Can I print this now?: grams of a model and the match against spools and heads. No library, no printer."""
import io
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
_tmp = tempfile.mkdtemp()
for k in ("ROOT", "DATA", "CACHE"):
    os.environ.setdefault("PRINTS_" + k, os.path.join(_tmp, k.lower()))
os.environ.setdefault("PRINTS_PRINTER_URL", "")

import numpy as np  # noqa: E402

import canprint  # noqa: E402


def row(colour, hx, left, material="PLA", status="have", line=1):
    return {"colour": colour, "hex": hx, "material": material, "left_g": left, "status": status, "out": status == "out",
            "brand": "", "finish": "", "line": line}


ROWS = [row("Black", "#1F2124", 640), row("Sunny", "#E8A33D", 20, line=2), row("Signal red", "#C0392B", 0, status="out", line=3),
        row("Forest", "#2F6B3A", None, "PETG", line=4), row("Copper", "#B36B3C", 500, status="want", line=5)]
SPOOLS = canprint.spool_places(ROWS)
HEADS = canprint.head_places([{"head": 1, "present": True, "type": "PLA", "hex": "#202020",
                               "match": {"spool": {"colour": "Black", "brand": "", "material": "PLA", "line": 1}}}], ROWS)


def needs(*parts, sliced=True):
    return {"parts": [canprint._part(i + 1, g, hx, m) for i, (g, hx, m) in enumerate(parts)], "sliced": sliced}


def state(n, spools=SPOOLS, heads=HEADS):
    return canprint.verdict(n, spools, heads)


class CanPrintTest(unittest.TestCase):
    def test_loaded_shelf_and_missing(self):
        self.assertEqual(state(needs((30, "#000000", None)))["state"], "loaded")
        self.assertEqual(state(needs((10, "#E8A33D", "PLA")))["state"], "shelf")
        v = state(needs((35, "#E8A33D", "PLA")))
        self.assertEqual(v["state"], "missing")
        self.assertIn("15 g more Sunny PLA", v["text"])
        v = state(needs((5, "#C0392B", None)))          # used up, and the wanted spool is not one you have
        self.assertEqual(v["state"], "missing")
        self.assertIn("red, 5.0 g", v["text"])
        self.assertEqual(state(needs((5, "#2F6B3A", "PLA")))["state"], "missing")     # the material counts
        self.assertIn("not noted", state(needs((5, "#2F6B3A", "PETG")))["text"])

    def test_multicolour(self):
        both = needs((100, "#1F2124", None), (15, "#E8A33D", None))
        self.assertEqual(state(both)["state"], "shelf")             # black is loaded, yellow is not
        v = state(needs((100, "#1F2124", None), (25, "#E8A33D", None)))
        self.assertEqual(v["state"], "missing")
        self.assertIn("5.0 g more Sunny PLA", v["text"])
        self.assertNotIn("Black", v["text"])
        # two colours the file doesn't name need two spools, not one head twice
        self.assertEqual(state(needs((5, None, None), (5, None, None)))["state"], "shelf")
        self.assertEqual(state(needs(*[(5, None, None)] * 4))["state"], "missing")
        # parts of one colour add up
        self.assertEqual(state(needs((15, "#E8A33D", None), (15, "#E8A33D", None)))["state"], "missing")

    def test_estimate_is_marked_and_queue_overrides(self):
        self.assertIn("(estimate)", state(needs((10, None, None), sliced=False))["text"])
        job = {"colours": [{"slot": 1, "hex": "#e8a33d", "material": "PLA"}], "estimate": {"grams": 12}, "scale": 100}
        got = canprint._with_job(needs((99, None, None), sliced=False), job)
        self.assertEqual((got["sliced"], got["parts"][0]["g"], got["parts"][0]["hex"]), (True, 12, "#E8A33D"))
        self.assertIsNone(canprint.verdict(needs((1, None, None)), [], []))

    def test_grams_of_a_cube_and_a_sliced_3mf(self):
        q = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]]) * 20.0
        faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6),
                 (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5)]
        grams, areas = canprint.estimate_grams(q[np.array(faces)].astype(np.float32))
        self.assertAlmostEqual(float(areas.sum()), 2400, places=1)
        # 8 cm3: a 2.016 cm3 shell and 15 % of the rest, in PLA
        self.assertAlmostEqual(grams, 1.24 * (2.016 + 0.15 * 5.984), places=2)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Metadata/slice_info.config", '<config><plate><filament id="1" type="PLA" color="#000000" used_g="3.5"/>'
                       '<filament id="2" type="PLA" color="#FFFFFF" used_g="1"/></plate><plate>'
                       '<filament id="1" type="PLA" color="#000000" used_g="2"/></plate></config>')
        self.assertEqual([(p["g"], p["hex"]) for p in canprint._sliced_3mf(buf.getvalue())], [(5.5, "#000000"), (1.0, "#FFFFFF")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
