"""Links between an original and the versions made from it."""
import os
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp()
os.environ.update(PRINTS_ROOT=os.path.join(TMP, "root"), PRINTS_DATA=os.path.join(TMP, "data"),
                  PRINTS_CACHE=os.path.join(TMP, "cache"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

import versions  # noqa: E402
from config import ValidationError  # noqa: E402

HERE = {"A/one/a.stl", "B/two/b.stl", "B/two/c.3mf", "New/two/b.stl"}


def exists(p):
    return p in HERE


class Versions(unittest.TestCase):
    def setUp(self):
        versions.STORE.save({"version": 1, "links": {}, "orphaned": [], "undo": []})

    def links(self):
        return {p: e["of"] for p, e in versions.STORE.load()["links"].items()}

    def test_link_change_and_undo(self):
        first = versions.change({"path": "B/two/b.stl", "of": "A/one/a.stl"}, exists)
        unlinked = versions.change({"path": "B/two/b.stl", "of": ""}, exists)
        self.assertEqual(self.links(), {})
        versions.change({"undo": unlinked["undo"]}, exists)
        self.assertEqual(self.links(), {"B/two/b.stl": "A/one/a.stl"})
        versions.change({"undo": first["undo"]}, exists)
        self.assertEqual(self.links(), {})

    def test_no_circles_and_only_models_that_are_there(self):
        versions.link("B/two/b.stl", "A/one/a.stl", "version")
        versions.link("B/two/c.3mf", "B/two/b.stl", "converted")
        for bad in ({"path": "A/one/a.stl", "of": "B/two/c.3mf"}, {"path": "A/one/a.stl", "of": "A/one/a.stl"},
                    {"path": "B/two/b.stl", "of": "gone.stl"}):
            with self.assertRaises(ValidationError):
                versions.change(bad, exists)
        versions.link("A/one/a.stl", "B/two/c.3mf", "version")
        self.assertNotIn("A/one/a.stl", self.links())

    def test_family_moves_and_missing_files(self):
        versions.link("B/two/b.stl", "A/one/a.stl", "version")
        fam = versions.family("A/one/a.stl", exists, {"B/two/b.stl": "printed"})
        self.assertEqual([(r["path"], r["printed"]) for r in fam["versions"]], [("B/two/b.stl", True)])
        self.assertEqual(versions.family("B/two/b.stl", exists, {})["of"]["path"], "A/one/a.stl")
        versions.repath("B", "New")
        self.assertEqual(self.links(), {"New/two/b.stl": "A/one/a.stl"})
        versions.sweep(lambda p: p != "A/one/a.stl")
        self.assertEqual(self.links(), {})
        versions.sweep(exists)
        self.assertEqual(self.links(), {"New/two/b.stl": "A/one/a.stl"})


if __name__ == "__main__":
    unittest.main()
