"""Checks for app/dupefolders.py and the side cards app/dupesjob.py makes out of them: two projects holding
the same two models, a pack beside its own unpacked folder, two packs holding the same models, a pack holding
only part of the folder next to it, one small model kept in five projects, a copy lurking outside a pair (which
must leave the ordinary group of copies alone), two folders that share only one model, and a pack left inside
another pack. Then the same cases as they are planted in the demo library, which the site shows when a library
has nothing of its own. Then what the site answers for such a card: which side it recommends keeping, a whole
pack thrown away as one file, and a card where nothing can be thrown away. A throwaway library under a temp
folder; no server."""
import io
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import time
import unittest
import zipfile

import atexit

_TMP = tempfile.mkdtemp(prefix="spooldog-dupefolders-env-")
_ROOT, _DATA, _CACHE = (os.path.join(_TMP, n) for n in ("root", "data", "cache"))
for _d in (_ROOT, _DATA, _CACHE, os.path.join(_CACHE, "thumbs"), os.path.join(_CACHE, "mesh")):
    os.makedirs(_d, exist_ok=True)
os.environ.update(PRINTS_ROOT=_ROOT, PRINTS_DATA=_DATA, PRINTS_CACHE=_CACHE, PRINTS_PRINTER_URL="",
                  PRINTS_ESTIMATE="/nonexistent", PRINTS_FILER="0", PRINTS_WARM="0")
os.environ.pop("SPOOLDOG_DEMO", None)

_APP = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app"))
if _APP not in sys.path:
    sys.path.insert(0, _APP)

import dupefolders  # noqa: E402
import dupes  # noqa: E402
import dupesjob  # noqa: E402
import library  # noqa: E402

atexit.register(shutil.rmtree, _TMP, ignore_errors=True)

OLD_T = 1765000000.0        # fixed times: which side is the older never depends on when the test ran
NEW_T = OLD_T + 3600.0
NESTED = "This pack is inside another pack, which is not looked into."
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
SIDE_KEYS = {"path", "kind", "models", "only_here", "bytes", "deletable", "mtime"}
CARD_KEYS = {"id", "tier", "label", "certain", "bytes", "files", "keep", "why", "sides"}


def _box(w, d, h):
    """A made-up closed box of these sizes. Every size used below is its own model, in bytes and as a mesh."""
    v = [(0, 0, 0), (w, 0, 0), (w, d, 0), (0, d, 0), (0, 0, h), (w, 0, h), (w, d, h), (0, d, h)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (2, 3, 7), (2, 7, 6), (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5)]
    out = [b"made-up test model".ljust(80, b"\x00"), struct.pack("<I", len(t))]
    for a, b, c in t:
        p, q, r = v[a], v[b], v[c]
        u = (q[0] - p[0], q[1] - p[1], q[2] - p[2])
        w = (r[0] - p[0], r[1] - p[1], r[2] - p[2])
        n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
        ln = (sum(x * x for x in n) ** 0.5) or 1.0
        out.append(struct.pack("<3f", *(x / ln for x in n)))
        for i in (a, b, c):
            out.append(struct.pack("<3f", *v[i]))
        out.append(struct.pack("<H", 0))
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


def _plant(root, files):
    """(path, bytes, date) triples written under a throwaway library."""
    for rel, blob, when in files:
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(blob)
        if when is not None:
            os.utime(p, (when, when))


class FoldTest(unittest.TestCase):
    """What app/dupefolders.py makes of a scan: cards with sides, and the groups it leaves as they were."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="spooldog-dupefolders-")
        cls.root = os.path.join(cls.tmp, "root")
        a, b = _box(11, 12, 13), _box(21, 22, 23)
        c, d = _box(31, 32, 33), _box(41, 42, 43)
        e, f = _box(51, 52, 53), _box(61, 62, 63)
        g, h = _box(71, 72, 73), _box(81, 82, 83)
        i, j = _box(91, 92, 93), _box(101, 102, 103)
        k, l = _box(111, 112, 113), _box(121, 122, 123)
        m, n = _box(1201, 1202, 1203), _box(1211, 1212, 1213)
        _plant(cls.root, [
            # two projects holding the same two models, one of them holding a note of its own
            ("Bins/Gamma/source/one.stl", a, OLD_T), ("Bins/Gamma/source/two.stl", b, OLD_T),
            ("Bins/Gamma/source/own_note.txt", b"gamma only\n", OLD_T),
            ("Bins/Delta/source/one copy.stl", a, NEW_T), ("Bins/Delta/source/two copy.stl", b, NEW_T),
            # the same again, but with a third copy loose at the top of the library
            ("Bins/Alpha/source/one.stl", c, OLD_T), ("Bins/Alpha/source/two.stl", d, OLD_T),
            ("Bins/Beta/source/one copy.stl", c, NEW_T), ("Bins/Beta/source/two copy.stl", d, NEW_T),
            ("loose copy.stl", c, NEW_T),
            # a pack beside its own unpacked folder, each side holding a file the other does not
            ("Holder/Holder.zip", _zip([("one.stl", e), ("two.stl", f), ("readme.txt", b"in the pack\n")]), OLD_T),
            ("Holder/source/one.stl", e, NEW_T), ("Holder/source/two.stl", f, NEW_T),
            ("Holder/source/photo.png", b"not a model\n", NEW_T),
            # two packs holding the same two models
            ("Packs/First.zip", _zip([("one.stl", g), ("two.stl", h)]), OLD_T),
            ("Packs/Second.zip", _zip([("one.stl", g), ("two.stl", h)]), NEW_T),
            # a pack holding only part of the models in the folder beside it
            ("Kit/kit pack.zip", _zip([("one.stl", i), ("two.stl", j)]), OLD_T),
            ("Kit/source/one.stl", i, NEW_T), ("Kit/source/two.stl", j, NEW_T),
            ("Kit/source/three.stl", m, NEW_T),
            # one small model kept in five projects that otherwise hold different things
            ("Filing/One/source/small.stl", k, OLD_T), ("Filing/One/source/own1.stl", _box(131, 132, 133), OLD_T),
            ("Filing/Two/source/small.stl", k, OLD_T), ("Filing/Two/source/own2.stl", _box(141, 142, 143), OLD_T),
            ("Filing/Three/source/small.stl", k, OLD_T), ("Filing/Three/source/own3.stl", _box(151, 152, 153), OLD_T),
            ("Filing/Four/source/small.stl", k, OLD_T), ("Filing/Four/source/own4.stl", _box(161, 162, 163), OLD_T),
            ("Filing/Five/source/small.stl", k, OLD_T), ("Filing/Five/source/own5.stl", _box(171, 172, 173), OLD_T),
            # two projects that share only one model between them
            ("Solo/Left/source/share.stl", n, OLD_T), ("Solo/Left/source/own6.stl", _box(181, 182, 183), OLD_T),
            ("Solo/Right/source/share copy.stl", n, NEW_T), ("Solo/Right/source/own7.stl", _box(191, 192, 193), NEW_T),
            # a pack left inside another pack
            ("Archive/Outer.zip", _zip([("inner.zip", _zip([("inside.stl", b)]))]), OLD_T),
        ])
        out = dupes.find_duplicates(cls.root)
        cls.folded, cls.skipped = dupefolders.fold(cls.root, out["groups"], out["skipped"])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def card(self, tier, *paths):
        found = [g for g in self.folded if g["tier"] == tier and {s["path"] for s in g.get("sides", [])} == set(paths)]
        self.assertEqual(len(found), 1, "want one " + tier + " card for " + ", ".join(paths))
        return found[0]

    def side(self, g, path):
        return next(s for s in g["sides"] if s["path"] == path)

    def test_two_projects_holding_the_same_models_are_reported_as_one_card(self):
        g = self.card("folder", "Bins/Gamma/source", "Bins/Delta/source")
        self.assertNotIn("label", g)
        self.assertEqual({s["kind"] for s in g["sides"]}, {"folder"})
        self.assertEqual({len(self.side(g, p)["models"]) for p in ("Bins/Gamma/source", "Bins/Delta/source")}, {2})
        self.assertEqual(self.side(g, "Bins/Gamma/source")["only_here"], ["Bins/Gamma/source/own_note.txt"])
        self.assertEqual(set(g["files"]),
                         {"Bins/Gamma/source/one.stl", "Bins/Gamma/source/two.stl",
                          "Bins/Delta/source/one copy.stl", "Bins/Delta/source/two copy.stl"})
        self.assertEqual(g["bytes"], sum(os.path.getsize(os.path.join(self.root, p)) for p in g["files"]))
        self.assertFalse([x for x in self.folded if x["tier"] == "exact" and "Bins/Gamma/source/one.stl"
                          in x["files"]])            # its copies became the card

    def test_a_copy_outside_a_pair_leaves_the_usual_group_of_copies_alone(self):
        self.assertEqual(len([g for g in self.folded if g["tier"] == "folder" and
                              "Bins/Alpha/source" in {s["path"] for s in g.get("sides", [])}]), 0)
        left = [g for g in self.folded if g["tier"] == "exact" and "Bins/Alpha/source/one.stl" in g["files"]]
        self.assertEqual(len(left), 1)
        self.assertEqual(set(left[0]["files"]),
                         {"Bins/Alpha/source/one.stl", "Bins/Beta/source/one copy.stl", "loose copy.stl"})

    def test_a_pack_beside_its_own_unpacked_folder_is_said_so(self):
        g = self.card("pack-folder", "Holder/Holder.zip", "Holder/source")
        self.assertNotIn("label", g)
        self.assertIs(g["beside"], True)
        pack = self.side(g, "Holder/Holder.zip")
        self.assertEqual(pack["units"], ["Holder/Holder.zip"])            # the pack as one whole file
        self.assertEqual(pack["only_here"], ["Holder/Holder.zip/readme.txt"])
        self.assertEqual(self.side(g, "Holder/source")["only_here"], ["Holder/source/photo.png"])
        self.assertEqual(set(g["files"]), {"Holder/Holder.zip", "Holder/source/one.stl", "Holder/source/two.stl"})

    def test_two_packs_holding_the_same_models_are_reported_with_their_own_words(self):
        g = self.card("folder", "Packs/First.zip", "Packs/Second.zip")
        self.assertEqual(g["label"], "Same models in two packs")
        self.assertEqual({s["kind"] for s in g["sides"]}, {"pack"})
        self.assertIsNone(g.get("beside"))

    def test_a_pack_holding_part_of_a_folder_says_what_each_side_would_lose(self):
        g = self.card("overlap", "Kit/kit pack.zip", "Kit/source")
        self.assertNotIn("label", g)
        self.assertEqual(self.side(g, "Kit/kit pack.zip")["loses"],
                         "nothing: every model in it is also in the other copy")
        self.assertEqual(self.side(g, "Kit/source")["loses"], "1 model the other copy does not have")
        self.assertEqual(len(self.side(g, "Kit/source")["models"]), 3)

    def test_one_model_kept_in_five_projects_is_reported_as_a_habit(self):
        g = [x for x in self.folded if x["tier"] == "filler"]
        self.assertEqual(len(g), 1)
        g = g[0]
        self.assertNotIn("label", g)
        self.assertEqual(g["count"], 5)
        self.assertEqual(g["why"], "Also in 4 other folders")
        self.assertNotIn("sides", g)
        self.assertEqual(set(g["files"]),
                         {f"Filing/{n}/source/small.stl" for n in ("One", "Two", "Three", "Four", "Five")})

    def test_two_projects_sharing_only_one_model_are_left_as_copies(self):
        self.assertEqual(len([g for g in self.folded if g.get("sides") and
                              {"Solo/Left/source", "Solo/Right/source"} <= {s["path"] for s in g["sides"]}]), 0)
        left = [g for g in self.folded if g["tier"] == "exact" and "Solo/Left/source/share.stl" in g["files"]]
        self.assertEqual(len(left), 1)

    def test_a_pack_inside_a_pack_is_listed_once_as_a_scan_issue(self):
        inner = "Archive/Outer.zip/inner.zip"
        self.assertEqual([s for s in self.skipped if s["file"] == inner], [{"file": inner, "reason": NESTED}])

    def test_the_cards_come_first_and_the_likely_tiers_are_left_as_they_were(self):
        tiers = [g["tier"] for g in self.folded]
        self.assertEqual(tiers, sorted(tiers, key=dupefolders.TIER_ORDER.get))
        self.assertTrue(set(tiers) <= set(dupefolders.TIER_ORDER))
        self.assertTrue({"folder", "pack-folder", "overlap", "filler"} <= set(tiers))


class DemoTest(unittest.TestCase):
    """The same cases as they are planted in the demo library (app/demo_library.py): the library the site
    shows when it has nothing of its own must land each one in its own tier."""
    JIG_A = "Workshop/Door Jig/source"
    JIG_B = "Workshop/Door Jig Spare/source"
    BRACKETS = "Workshop/Shelf Bracket Spares/spare brackets.zip"
    BRACKET_HOME = "Workshop/Shelf Bracket Spares/source"
    TINS = "Kitchen/Tin Sizes/tin sizes.zip"
    TIN_HOME = "Kitchen/Tin Sizes/source"
    SHIMS = ("Garden/Herb Planter/source/shim.stl", "Home & Office/Cable Comb/source/shim.stl",
             "Kitchen/Mug Tree/source/shim.stl", "Toys & Games/Spinning Top/source/shim.stl",
             "Workshop/Screw Sorter/source/shim.stl")
    INNER_PACK = "Workshop/Old Jigs/old jigs.zip/jigs 2024.zip"

    @classmethod
    def setUpClass(cls):
        import demo_library
        cls.tmp = tempfile.mkdtemp(prefix="spooldog-dupefolders-demo-")
        cls.root, _ = demo_library.build(cls.tmp)
        out = dupes.find_duplicates(cls.root)
        cls.folded, cls.skipped = dupefolders.fold(cls.root, out["groups"], out["skipped"])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def card(self, tier, *paths):
        found = [g for g in self.folded if g["tier"] == tier and {s["path"] for s in g.get("sides", [])} == set(paths)]
        self.assertEqual(len(found), 1, "want one " + tier + " card in the demo library for " + ", ".join(paths))
        return found[0]

    def side(self, g, path):
        return next(s for s in g["sides"] if s["path"] == path)

    def test_the_demo_pairs_two_projects_holding_the_same_models(self):
        g = self.card("folder", self.JIG_A, self.JIG_B)
        self.assertEqual({s["kind"] for s in g["sides"]}, {"folder"})
        self.assertEqual({len(self.side(g, p)["models"]) for p in (self.JIG_A, self.JIG_B)}, {2})
        self.assertEqual(set(g["files"]),
                         {self.JIG_A + "/jig_plate.stl", self.JIG_A + "/jig_arm.stl",
                          self.JIG_B + "/jig_plate.stl", self.JIG_B + "/jig_arm.stl"})
        self.assertEqual([x for x in self.folded if x["tier"] in dupefolders.CERTAIN and not x.get("sides")
                          and set(x["files"]) & set(g["files"])], [])   # the card replaced those copies

    def test_the_demo_pairs_a_pack_with_the_folder_beside_it(self):
        g = self.card("pack-folder", self.BRACKETS, self.BRACKET_HOME)
        self.assertIs(g["beside"], True)
        self.assertEqual(self.side(g, self.BRACKETS)["units"], [self.BRACKETS])
        self.assertEqual(self.side(g, self.BRACKETS)["only_here"], [self.BRACKETS + "/notes.txt"])
        self.assertEqual(self.side(g, self.BRACKET_HOME)["only_here"], [])
        self.assertEqual(set(g["files"]), {self.BRACKETS, self.BRACKET_HOME + "/bracket_low.stl",
                                           self.BRACKET_HOME + "/bracket_high.stl"})

    def test_the_demo_shows_a_pack_holding_only_part_of_the_folder_beside_it(self):
        g = self.card("overlap", self.TINS, self.TIN_HOME)
        self.assertEqual(len(self.side(g, self.TINS)["models"]), 2)
        self.assertEqual(len(self.side(g, self.TIN_HOME)["models"]), 3)
        self.assertEqual(self.side(g, self.TINS)["loses"],
                         "nothing: every model in it is also in the other copy")
        self.assertEqual(self.side(g, self.TIN_HOME)["loses"], "1 model the other copy does not have")

    def test_the_demo_reports_one_model_kept_in_five_projects(self):
        g = [x for x in self.folded if x["tier"] == "filler"]
        self.assertEqual(len(g), 1)
        self.assertEqual(g[0]["count"], 5)
        self.assertEqual(g[0]["why"], "Also in 4 other folders")
        self.assertEqual(set(g[0]["files"]), set(self.SHIMS))

    def test_the_demo_lists_a_pack_left_inside_a_pack_once(self):
        self.assertEqual([s for s in self.skipped if s["file"] == self.INNER_PACK],
                         [{"file": self.INNER_PACK, "reason": NESTED}])



class CardTest(unittest.TestCase):
    PACK = "Holder/Holder/Holder.zip"
    PACK_SIDE = "Holder/Holder/source"
    FILED = "Bins/Filed/source"
    UNFILED = "Unfiled"
    OLD_A = "Bins/Oldest/Alpha/source"
    OLD_B = "Bins/Oldest/Beta/source"
    OVER_PACK = "Overlap/Kit/kit.zip"
    OVER_SIDE = "Overlap/Kit/source"
    QUE_A = "Queue/Left/source"
    QUE_B = "Queue/Right/source"
    TAKE_A = "Take/Side/source"
    TAKE_B = "Take/Other/source"
    STAB_A = "Stable/Left/source"
    STAB_B = "Stable/Right/source"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="spooldog-dupefolders-cards-")
        cls.root = os.path.join(cls.tmp, "root")
        cls.data = os.path.join(cls.tmp, "data")
        cls.cache = os.path.join(cls.tmp, "cache")
        for d in (cls.root, cls.data, cls.cache, os.path.join(cls.cache, "thumbs"), os.path.join(cls.cache, "mesh")):
            os.makedirs(d, exist_ok=True)
        cls.orig = (dupesjob.ROOT, library.ROOT, dupesjob.MEMO, library.QUEUE_STORE, dupesjob._STATE)
        dupesjob.ROOT = library.ROOT = cls.root
        dupesjob.MEMO = os.path.join(cls.cache, "dupes-memo.json")
        queued = []
        for p in (cls.QUE_A, cls.QUE_B):
            queued += [p + "/one.stl", p + "/two.stl"]
        with open(os.path.join(cls.data, "queue.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 2, "items": [{"id": "q" + str(i), "path": p, "status": "queued"}
                                               for i, p in enumerate(queued)]}, f)
        library.QUEUE_STORE = dupesjob.JsonStore(os.path.join(cls.data, "queue.json"), lambda: {"version": 2, "items": []})
        pa, pb = _box(201, 202, 203), _box(204, 205, 206)
        fa, fb = _box(211, 212, 213), _box(214, 215, 216)
        oa, ob = _box(221, 222, 223), _box(224, 225, 226)
        za, zb, zc = _box(231, 232, 233), _box(234, 235, 236), _box(237, 238, 239)
        qa, qb = _box(241, 242, 243), _box(244, 245, 246)
        ta, tb, tc = _box(251, 252, 253), _box(254, 255, 256), _box(257, 258, 259)
        sa, sb = _box(261, 262, 263), _box(264, 265, 266)
        _plant(cls.root, [
            (cls.PACK, _zip([("one.stl", pa), ("two.stl", pb), ("readme.txt", b"pack only\n")]), None),
            (cls.PACK_SIDE + "/one.stl", pa, NEW_T), (cls.PACK_SIDE + "/two.stl", pb, NEW_T),
            (cls.PACK_SIDE + "/photo.png", b"not a model\n", NEW_T),
            (cls.UNFILED + "/one.stl", fa, OLD_T), (cls.UNFILED + "/two.stl", fb, OLD_T),
            (cls.FILED + "/one.stl", fa, OLD_T), (cls.FILED + "/two.stl", fb, OLD_T),
            (cls.OLD_A + "/one.stl", oa, OLD_T), (cls.OLD_A + "/two.stl", ob, OLD_T),
            (cls.OLD_B + "/one copy.stl", oa, NEW_T), (cls.OLD_B + "/two copy.stl", ob, NEW_T),
            (cls.OVER_PACK, _zip([("one.stl", za), ("two.stl", zb)]), None),
            (cls.OVER_SIDE + "/one.stl", za, NEW_T), (cls.OVER_SIDE + "/two.stl", zb, NEW_T),
            (cls.OVER_SIDE + "/three.stl", zc, NEW_T),
            (cls.QUE_A + "/one.stl", qa, OLD_T), (cls.QUE_A + "/two.stl", qb, OLD_T),
            (cls.QUE_B + "/one.stl", qa, NEW_T), (cls.QUE_B + "/two.stl", qb, NEW_T),
            (cls.TAKE_A + "/one.stl", ta, OLD_T), (cls.TAKE_A + "/two.stl", tb, OLD_T),
            (cls.TAKE_A + "/three.stl", tc, OLD_T),
            (cls.TAKE_B + "/one copy.stl", ta, NEW_T), (cls.TAKE_B + "/two copy.stl", tb, NEW_T),
            (cls.TAKE_B + "/three copy.stl", tc, NEW_T),
            (cls.STAB_A + "/one.stl", sa, OLD_T), (cls.STAB_A + "/two.stl", sb, OLD_T),
            (cls.STAB_B + "/one copy.stl", sa, NEW_T), (cls.STAB_B + "/two copy.stl", sb, NEW_T),
        ])

    @classmethod
    def tearDownClass(cls):
        dupesjob.ROOT, library.ROOT, dupesjob.MEMO, library.QUEUE_STORE, dupesjob._STATE = cls.orig
        dupesjob._go.set()
        if dupesjob._thread is not None:
            dupesjob._thread.join(timeout=30)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        dupesjob._go.set()
        dupesjob._thread = None
        dupesjob._STATE = dupesjob.JsonStore(os.path.join(self.data, "dupes.json"), dupesjob._default)
        try:
            os.remove(os.path.join(self.data, "dupes.json"))
        except OSError:
            pass

    def tearDown(self):
        dupesjob._go.set()
        if dupesjob._thread is not None:
            dupesjob._thread.join(timeout=30)

    def scan(self):
        dupesjob._work()
        out = dupesjob.status()
        self.assertEqual(out["state"], "done")
        return out

    def card(self, out, tier, *paths):
        want = set(paths)
        found = [g for g in out["groups"] if g["tier"] == tier and {s["path"] for s in g.get("sides", [])} == want]
        self.assertEqual(len(found), 1, "want one " + tier + " card")
        return found[0]

    def side(self, g, path):
        return next(s for s in g["sides"] if s["path"] == path)

    def file(self, g, path):
        return next(f for f in g["files"] if f["path"] == path)

    def test_a_folder_card_comes_back_with_its_sides(self):
        g = self.card(self.scan(), "folder", self.FILED, self.UNFILED)
        self.assertEqual(set(g), CARD_KEYS)
        self.assertEqual(g["label"], "Same models in two folders")
        self.assertTrue(g["certain"])
        self.assertEqual(g["keep"], self.FILED)
        self.assertEqual(g["why"], "Filed copy")
        self.assertEqual(len(g["sides"]), 2)
        self.assertTrue(self.side(g, self.FILED)["deletable"])
        self.assertFalse(self.side(g, self.UNFILED)["deletable"])
        self.assertEqual(self.side(g, self.UNFILED)["why_not"],
                         "Only models, pictures and packs inside a project folder can be moved to the trash here.")
        for s in g["sides"]:
            self.assertLessEqual(SIDE_KEYS, set(s))
        for f in g["files"]:
            self.assertEqual(set(f), {"path", "bytes", "mtime", "in_pack", "deletable", "why_not"})
            self.assertRegex(f["mtime"], ISO)
        self.assertEqual({f["path"] for f in g["files"]},
                         {self.FILED + "/one.stl", self.FILED + "/two.stl", self.UNFILED + "/one.stl",
                          self.UNFILED + "/two.stl"})

    def test_a_pack_beside_its_own_folder_recommends_the_whole_pack(self):
        g = self.card(self.scan(), "pack-folder", self.PACK, self.PACK_SIDE)
        self.assertIs(g["beside"], True)
        self.assertEqual(g["keep"], self.PACK)
        self.assertEqual(g["why"], "Whole pack")
        self.assertEqual(self.side(g, self.PACK)["models"], 2)
        self.assertEqual(self.side(g, self.PACK_SIDE)["models"], 2)
        self.assertEqual(self.file(g, self.PACK)["path"], self.PACK)
        self.assertFalse(self.file(g, self.PACK)["in_pack"])
        self.assertTrue(self.file(g, self.PACK)["deletable"])
        self.assertIn("readme.txt", self.side(g, self.PACK)["only_here"][0])
        self.assertIn("photo.png", self.side(g, self.PACK_SIDE)["only_here"][0])

    def test_a_bigger_bundle_card_leaves_the_choice_to_the_person(self):
        g = self.card(self.scan(), "overlap", self.OVER_PACK, self.OVER_SIDE)
        self.assertFalse(g["certain"])
        self.assertIsNone(g["keep"])
        self.assertEqual(self.side(g, self.OVER_PACK)["loses"], "nothing: every model in it is also in the other copy")
        self.assertEqual(self.side(g, self.OVER_SIDE)["loses"], "1 model the other copy does not have")

    def test_a_card_whose_models_are_in_the_queue_has_no_copy_to_keep(self):
        g = self.card(self.scan(), "folder", self.QUE_A, self.QUE_B)
        self.assertTrue(g["certain"])
        self.assertIsNone(g["keep"])
        self.assertEqual(g["why"], "Nothing here can be moved to the trash")
        for s in g["sides"]:
            self.assertFalse(s["deletable"])
            self.assertEqual(s["why_not"], "In the print queue")

    def test_a_whole_pack_can_be_thrown_away_and_then_the_card_is_gone(self):
        g = self.card(self.scan(), "pack-folder", self.PACK, self.PACK_SIDE)
        f = self.file(g, self.PACK)
        self.assertTrue(f["deletable"])
        out = dupesjob.delete_checked(self.PACK, f["mtime"])
        self.assertTrue(out["ok"])
        self.assertFalse(os.path.exists(os.path.join(self.root, self.PACK)))
        self.assertTrue(os.path.isfile(os.path.join(self.root, out["trash"])))
        again = dupesjob.status()
        self.assertEqual(len([x for x in again["groups"] if self.PACK in {s["path"] for s in x.get("sides", [])}]), 0)

    def test_a_card_outlives_one_of_the_models_on_one_side(self):
        g = self.card(self.scan(), "folder", self.TAKE_A, self.TAKE_B)
        gone = self.TAKE_A + "/one.stl"
        out = dupesjob.delete_checked(gone, self.file(g, gone)["mtime"])
        self.assertTrue(out["ok"])
        again = dupesjob.status()
        g = self.card(again, "folder", self.TAKE_A, self.TAKE_B)
        self.assertNotIn(gone, {f["path"] for f in g["files"]})
        self.assertEqual(self.side(g, self.TAKE_A)["models"], 2)
        self.assertEqual(self.side(g, self.TAKE_B)["models"], 3)

    def test_the_oldest_filed_copy_is_kept_when_both_copies_are_filed(self):
        g = self.card(self.scan(), "folder", self.OLD_A, self.OLD_B)
        self.assertEqual(g["keep"], self.OLD_A)
        self.assertEqual(g["why"], "Oldest copy")
        for s in g["sides"]:
            self.assertTrue(s["deletable"])
        self.assertEqual({self.side(g, p)["models"] for p in (self.OLD_A, self.OLD_B)}, {2})

    def test_the_same_copies_keep_the_same_card_id_when_the_library_is_searched_again(self):
        first = self.card(self.scan(), "folder", self.STAB_A, self.STAB_B)
        again = self.card(self.scan(), "folder", self.STAB_A, self.STAB_B)
        self.assertEqual(first["id"], again["id"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
