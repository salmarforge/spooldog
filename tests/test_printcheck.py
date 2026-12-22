"""The check before printing: made-up shapes for each note, good models that get none, and /api/check itself."""
import os
import shutil
import tempfile
import time
import unittest

import numpy as np

_TMP = tempfile.mkdtemp(prefix="spooldog-check-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent")
os.makedirs(os.environ["PRINTS_ROOT"])
os.makedirs(os.environ["PRINTS_DATA"])

import demo_library  # noqa: E402
import printcheck  # noqa: E402

BED = [270.0, 270.0, 270.0]


def tris(*parts):
    out = []
    for v, t in parts:
        v = np.array(v, dtype=np.float32)
        out.append(v[np.array(t)])
    return np.concatenate(out)


def box(*a, **k):
    return demo_library.box(*a, **k)


def inward(part):
    v, t = part
    return v, [f[::-1] for f in t]


def notes(mesh, **k):
    return {n["kind"]: n for n in printcheck.check_mesh(mesh, mesh, bed=BED, **k)}


class Shapes(unittest.TestCase):
    def test_a_good_model_gets_no_note(self):
        self.assertEqual(notes(tris(box(20, 20, 20))), {})

    def test_a_hollow_box_and_overlapping_parts_get_no_note(self):
        self.assertEqual(notes(tris(box(30, 30, 30), inward(box(26, 26, 26, z=2)))), {})
        self.assertEqual(notes(tris(box(30, 30, 30), box(6, 6, 6, z=10))), {})
        self.assertEqual(notes(tris(box(20, 20, 10), box(10, 10, 10, z=10))), {})

    def test_parts_side_by_side_on_the_bed_get_no_note(self):
        self.assertEqual(notes(tris(box(20, 20, 10), box(20, 20, 10, x=50))), {})

    def test_size(self):
        n = notes(tris(box(100, 100, 300)))["size"]
        self.assertIn("It fits at 90 % or smaller", n["text"])
        self.assertNotIn("size", notes(tris(box(100, 265, 20))))
        big = tris(box(300, 100, 20))
        self.assertIn("size", notes(big))

    def test_plates_of_a_saved_project_are_not_too_big(self):
        plates = tris(box(200, 200, 10), box(200, 200, 10, x=320))
        self.assertIn("size", notes(plates))
        self.assertNotIn("size", notes(plates, arranged=True))

    def test_floating(self):
        n = notes(tris(box(20, 20, 10), box(8, 8, 8, z=30)))["floating"]
        self.assertTrue(n["text"].startswith("A piece is floating"))
        self.assertAlmostEqual(n["at"][0][2], 30, places=2)
        n = notes(tris(box(20, 20, 10), box(8, 8, 8, z=30), box(8, 8, 8, x=40, z=30)))["floating"]
        self.assertTrue(n["text"].startswith("2 pieces are floating"))

    def test_thin(self):
        mesh = tris(box(20, 20, 5), box(0.2, 20, 20, z=5))
        n = notes(mesh)["thin"]
        self.assertIn("thinner than the 0.4 mm nozzle", n["text"])
        self.assertTrue(1 <= len(n["at"]) <= 5)
        self.assertTrue(all(abs(p[0]) <= 0.11 for p in n["at"]))
        self.assertNotIn("thin", notes(tris(box(20, 20, 5), box(0.6, 20, 20, z=5))))
        self.assertNotIn("thin", notes(mesh, nozzle=0.2))       # 0.2 mm wall, 0.2 mm nozzle
        sword = tris(box(20, 20, 5), box(0.2, 4, 10, z=5))
        self.assertTrue(notes(sword, figure=True)["thin"]["text"].startswith("Some fine parts"))

    def test_sharp_edges_are_not_walls(self):
        self.assertEqual(notes(tris(demo_library.pyramid(20, 15))), {})
        self.assertEqual(notes(tris(demo_library.cylinder(10, 30))), {})
        self.assertEqual(notes(tris(demo_library.pyramid(11, 4, 3))), {})     # a 36 degree rim

    def test_tiny(self):
        got = notes(tris(box(2, 1.5, 1)))
        self.assertEqual(list(got), ["tiny"])
        self.assertIn("2 × 1.5 × 1 mm", got["tiny"]["text"])

    def test_base(self):
        self.assertIn("base", notes(tris(demo_library.sphere(15, n=24, z=15))))
        self.assertNotIn("base", notes(tris(box(5, 5, 30))))

    def test_no_bottom_face_is_not_a_small_base(self):
        v, t = box(20, 20, 20)
        self.assertNotIn("base", notes(tris((v, t[2:]))))

    def test_marks_stay_in_the_file_when_the_part_is_turned(self):
        orig = tris(box(20, 20, 5), box(8, 8, 8, z=30))
        got = printcheck.check_mesh(orig, orig * 2.0, scale=200, bed=BED)
        self.assertAlmostEqual(got[0]["at"][0][2], 30, places=2)
        upside_down = orig * np.array([1, -1, -1], dtype=np.float32)      # now the plate hangs over the small box
        got = printcheck.check_mesh(orig, upside_down, bed=BED)
        self.assertEqual(got[0]["kind"], "floating")
        self.assertAlmostEqual(got[0]["at"][0][2], 5, places=2)


class Api(unittest.TestCase):
    def test_working_then_ready_then_cached(self):
        import library
        os.makedirs(os.path.join(library.ROOT, "Shop/Thing/source"))
        with open(os.path.join(library.ROOT, "Shop/Thing/source/big.stl"), "wb") as f:
            f.write(demo_library.stl_bytes(box(300, 300, 10)))
        path = "Shop/Thing/source/big.stl"
        self.assertEqual(printcheck.check(path, 100)["state"], "working")
        for _ in range(200):
            got = printcheck.check(path, 100)
            if got["state"] != "working":
                break
            time.sleep(0.1)
        self.assertEqual(got["state"], "ready")
        self.assertEqual([n["kind"] for n in got["notes"]], ["size"])
        self.assertEqual(printcheck.check(path, 100), got)
        self.assertEqual(printcheck.check("Shop/Thing/source/x.step", 100)["state"], "skipped")


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
