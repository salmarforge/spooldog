"""Printer care reminders: hours from the finished jobs, each counted once; Done, Undo and changes. No printer."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
_tmp = tempfile.mkdtemp()
for k in ("ROOT", "DATA", "CACHE"):
    os.environ.setdefault("PRINTS_" + k, os.path.join(_tmp, k.lower()))
    os.makedirs(os.environ["PRINTS_" + k], exist_ok=True)
os.environ.setdefault("PRINTS_PRINTER_URL", "")

import care  # noqa: E402
from config import NotFound, ValidationError  # noqa: E402
from queue_service import q_history  # noqa: E402
from queue_again import _last_time  # noqa: E402
from store import QUEUE_STORE  # noqa: E402

OLD = int(time.mktime((2026, 11, 3, 7, 55, 0, 0, 0, -1)))
URL = "http://printer.invalid"


def job(end, hours, status="completed"):
    return {"end_time": end, "print_duration": hours * 3600, "status": status, "filename": "a.gcode"}


class Care(unittest.TestCase):
    def setUp(self):
        care.PRINTER_URL = URL
        if os.path.exists(care.STORE.path):
            os.remove(care.STORE.path)
        q = QUEUE_STORE.load()
        q["items"] = [{"id": "00000001", "path": "a.stl", "title": "A", "status": "printed", "copies": 1, "log": [
            {"t": "2026-11-03 07:55", "outcome": "printed", "minutes": 600, "note": ""},
            {"t": "2026-11-04 07:55", "outcome": "failed", "minutes": 60, "note": ""}]}]
        QUEUE_STORE.save(q)

    def plate(self):
        return care.view()["tasks"][0]

    def test_hours_count_once(self):
        self.assertEqual(care.view()["minutes"], 660)       # the history, a failed print too
        rows = [job(OLD + 86400 * 9, 2), job(OLD + 86400 * 8, 3, "cancelled"), job(0, 1, "in_progress"), job(OLD + 41, 10)]
        asked = []
        for _ in range(2):
            care.count(lambda n: asked.append(n) or rows)
        self.assertEqual((care.view()["minutes"], asked), (960, [40, 10]))
        many = [job(OLD + 86400 * 10 + i * 3600, 1) for i in range(300)][::-1]
        for _ in range(3):
            care.count(lambda n: many[:n])
        self.assertEqual(care.view()["minutes"], 960 + 40 * 60)     # what fell off the list in between is not guessed
        care.count(lambda n: many)
        self.assertLessEqual(len(care.STORE.load()["seen"]), care.MAX_SEEN)

    def test_history_counts_every_copy(self):
        q = QUEUE_STORE.load()
        q["items"] = [{"id": "00000002", "path": "a.stl", "status": "printed", "copies": 3,
                       "history": [{"t": "2026-11-05 09:00", "status": "printed"}],
                       "log": [{"t": "2026-11-04 07:55", "outcome": "printed", "note": ""}]}]
        QUEUE_STORE.save(q)
        self.assertEqual(sum(r["copies"] for d in q_history()["days"] for r in d["rows"]), 3)

    def test_print_again_keeps_the_logged_numbers(self):
        it = {"id": "00000003", "path": "a.stl", "status": "printed", "copies": 3, "estimate": {"minutes": 60, "grams": 20},
              "history": [{"t": "2026-11-05 09:00", "status": "printed"}],
              "log": [{"t": "2026-11-04 07:55", "outcome": "printed", "minutes": 100, "grams": 33, "note": ""}]}
        for t in ("2026-11-05 09:00", "2026-11-04 07:55", "2026-11-03 07:55"):      # +1 last, same minute, log last
            it["history"][0]["t"] = t
            last = _last_time(it)
            self.assertEqual((last["minutes"], last["grams"]), (100, 33), t)
        it["history"][0]["t"] = "2026-11-05 09:00"
        it["log"][0]["outcome"] = "failed"
        self.assertEqual(_last_time(it)["outcome"], "printed")

    def test_due_done_undo(self):
        care.count(lambda n: [job(OLD + 86400 * 9, 14)])
        self.assertEqual(care.due(), ["Clean the plate"])
        t = self.plate()
        care.change(t["id"], {"do": "done"})
        self.assertEqual((care.due(), self.plate()["since"], self.plate()["log"][0]["min"]), ([], 0, 1500))
        care.count(lambda n: [job(int(time.time()) - 60, 5)])       # ended before Done, read after it
        self.assertEqual((self.plate()["since"], self.plate()["log"][0]["min"]), (0, 1800))
        self.assertEqual(care.view()["tasks"][1]["since"], 1800)
        care.count(lambda n: [job(int(time.time()) + 60, 1)])
        self.assertEqual(self.plate()["since"], 60)
        care.change(t["id"], {"do": "undo"})
        self.assertEqual((self.plate()["since"], self.plate()["log"]), (1860, []))
        with self.assertRaises(ValidationError):
            care.change(t["id"], {"do": "undo"})

    def test_a_double_tap_on_done_counts_once(self):
        t = self.plate()
        for _ in range(2):
            care.change(t["id"], {"do": "done"})
        self.assertEqual(len(self.plate()["log"]), 1)

    def test_change_add_remove(self):
        t = self.plate()
        care.change(t["id"], {"do": "change", "name": " Wash  the plate ", "every": 10})
        self.assertEqual(care.due(), ["Wash the plate"])
        v = care.change(None, {"name": "Change the filter", "every": 100})
        self.assertEqual((v["tasks"][-1]["name"], v["tasks"][-1]["since"]), ("Change the filter", 0))
        for bad in ({"name": "", "every": 5}, {"name": "x", "every": 0}, {"name": "x", "every": "5"},
                    {"name": "x", "every": float("nan")}, {"name": "x" * 61, "every": 5}):
            with self.assertRaises(ValidationError):
                care.change(None, bad)
        for x in v["tasks"]:
            care.change(x["id"], {"do": "remove"})
        self.assertEqual((care.view()["tasks"], care.due()), ([], []))      # removed defaults stay away
        with self.assertRaises(NotFound):
            care.change(t["id"], {"do": "done"})

    def test_nothing_without_a_printer(self):
        care.PRINTER_URL = ""
        self.assertEqual(care.view(), {"configured": False, "tasks": []})
        with self.assertRaises(NotFound):
            care.change(None, {"name": "x", "every": 5})
        self.assertFalse(os.path.exists(care.STORE.path))


if __name__ == "__main__":
    unittest.main()
