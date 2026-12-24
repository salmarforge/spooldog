"""Can I print this now?: grams of a model and the match against spools and heads. No library, no printer."""
import io
import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
_tmp = tempfile.mkdtemp()
for k in ("ROOT", "DATA", "CACHE"):
    os.environ.setdefault("PRINTS_" + k, os.path.join(_tmp, k.lower()))
os.environ.setdefault("PRINTS_PRINTER_URL", "")

import numpy as np  # noqa: E402

import canprint  # noqa: E402
import spoolmatch  # noqa: E402
from config import ROOT, Busy  # noqa: E402
from library import version_of  # noqa: E402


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

    def test_a_pure_colour_finds_the_spool_of_the_same_name(self):
        red = canprint.spool_places([row("Red", "#E72F1D", 500)])
        self.assertEqual(state(needs((10, "#FF0000", None)), red, [])["state"], "shelf")
        orange = canprint.spool_places([row("Orange", "#FF4800", 500)])     # as far off, but not red
        self.assertEqual(state(needs((10, "#FF0000", None)), orange, [])["state"], "missing")

    def test_the_queue_names_a_file_colour_by_the_same_rule(self):
        rows = [row("Red", "#E72F1D", 500), row("Orange", "#FF4800", 500, line=2)]
        self.assertEqual(spoolmatch.spool_for_colour("#FF0000", rows)["colour"], "Red")
        self.assertIsNone(spoolmatch.spool_for_colour("#FF0000", rows[1:]))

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
        # a loaded spool that is not in the list counts with what is on the shelf
        unlisted = canprint.head_places([{"head": 1, "present": True, "type": "PLA", "hex": "#202020", "match": None}], ROWS)
        v = state(needs((30, "#202020", None), (10, "#E8A33D", None)), canprint.spool_places(ROWS[1:]), unlisted)
        self.assertEqual(v["state"], "shelf")
        self.assertIn("black PLA (head 1), Sunny PLA", v["text"])
        # parts of one colour add up
        self.assertEqual(state(needs((15, "#E8A33D", None), (15, "#E8A33D", None)))["state"], "missing")

    def test_a_model_too_big_for_the_bed_is_said_to_be(self):
        n = {**needs((10, None, None), sliced=False), "size": [420, 300, 40]}
        self.assertTrue(state(n)["big"])
        self.assertTrue(state(n)["text"].startswith("Too big for the printer at this size. "))
        half = canprint._with_job(n, {"scale": 50, "estimate": {"grams": 4}})
        self.assertNotIn("Too big", state(half)["text"])
        self.assertNotIn("Too big", state({**n, "size": [10, 260, 260]})["text"])     # fits turned

    def test_estimate_is_marked_and_queue_overrides(self):
        self.assertIn("(estimate)", state(needs((10, None, None), sliced=False))["text"])
        job = {"colours": [{"slot": 1, "hex": "#e8a33d", "material": "PLA"}], "estimate": {"grams": 12}, "scale": 100}
        got = canprint._with_job(needs((99, None, None), sliced=False), job)
        self.assertEqual((got["sliced"], got["parts"][0]["g"], got["parts"][0]["hex"]), (True, 12, "#E8A33D"))
        self.assertIsNone(canprint.verdict(needs((1, None, None)), [], []))

    def test_colour_change_waste_is_said_or_counted(self):
        two = needs((10, "#1F2124", None), (5, "#E8A33D", None), sliced=False)
        self.assertIn("(estimate, not counting colour-change waste)", state(two)["text"])
        job = {"estimate": {"grams": 55, "profile": "standard"}, "scale": 75}
        text = state(canprint._with_job(two, job))["text"]
        self.assertIn("55 g in the queue at 75 %, not counting colour-change waste", text)
        job["estimate"]["profile"] = "project"
        self.assertNotIn("waste", state(canprint._with_job(two, job))["text"])

    def reads(self, fake):
        real, pause = canprint.needs_of, canprint.RETRY_S
        canprint.needs_of, canprint.RETRY_S = fake, 0.05
        self.addCleanup(setattr, canprint, "needs_of", real)
        self.addCleanup(setattr, canprint, "RETRY_S", pause)

    def test_a_busy_moment_is_not_remembered(self):
        calls = []

        def fake(path, version=None):
            calls.append(path)
            if path == "locked.stl" or len(calls) == 1:
                raise Busy("busy")
            return needs((1, None, None))

        self.reads(fake)
        got, pending = canprint.needs_for([("busy.stl", "1")], wait=5)
        self.assertEqual((pending, got["busy.stl"]["parts"][0]["g"], len(calls)), (0, 1, 2))
        self.assertEqual(canprint.needs_for([("locked.stl", "1")], wait=5), ({}, 0))     # gives up, stores nothing
        self.assertEqual(canprint.needs_for([("locked.stl", "1")], wait=5), ({}, 0))     # and leaves it alone
        self.assertEqual(calls.count("locked.stl"), canprint.TRIES)
        self.assertNotIn("locked.stl", canprint._load())

    def test_the_model_asked_for_is_read_first(self):
        order, go = [], threading.Event()

        def fake(path, version=None):
            go.wait(5)
            order.append(path)

        self.reads(fake)
        canprint.needs_for([("a.stl", "1")], wait=0)
        time.sleep(0.1)                                             # a is being read
        canprint.needs_for([("b.stl", "1"), ("c.stl", "1"), ("d.stl", "1")], wait=0)
        canprint.needs_for([("d.stl", "1")], wait=0, first=True)    # already waiting
        canprint.needs_for([("e.stl", "1")], wait=0, first=True)    # new
        go.set()
        canprint.needs_for([("c.stl", "1")], wait=5)
        self.assertEqual(order, ["a.stl", "e.stl", "d.stl", "b.stl", "c.stl"])

    def test_a_model_in_a_zip_with_no_gcode_beside_it(self):
        os.makedirs(ROOT, exist_ok=True)
        tri = "facet normal 0 0 0\nouter loop\nvertex 0 0 0\nvertex 20 0 0\nvertex 0 20 0\nendloop\nendfacet\n"
        with zipfile.ZipFile(os.path.join(ROOT, "set.zip"), "w") as z:
            z.writestr("coaster.stl", "solid c\n" + tri + "endsolid c\n")
        path = "set.zip/coaster.stl"
        got, pending = canprint.verdicts([(path, version_of(path))], [], ROWS, [], wait=5)
        self.assertEqual(pending, 0)
        self.assertIn("(estimate)", got[path]["text"])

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
