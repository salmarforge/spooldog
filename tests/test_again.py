"""Print again: what the new job takes over, what the sheet is told, and an old job whose file is gone. A
throwaway library under a temp folder; no server, no printer."""
import json
import os
import shutil
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="spooldog-again-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent")
os.makedirs(os.environ["PRINTS_ROOT"])
os.makedirs(os.environ["PRINTS_DATA"])

import queue_service as qs  # noqa: E402  (needs the temp folders above)

PATH = "Garden/Hook/source/hook.stl"


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


class PrintAgain(unittest.TestCase):
    def setUp(self):
        self.file = os.path.join(os.environ["PRINTS_ROOT"], PATH)
        os.makedirs(os.path.dirname(self.file), exist_ok=True)
        with open(self.file, "w", encoding="utf-8") as f:
            f.write("solid a\nendsolid a\n")
        qs.FILAMENT_STORE.parse = lambda: ([{"colour": "Forest", "hex": "#2F6B3A", "material": "PETG", "left_g": 100}], [])
        old = qs.q_add({"path": PATH, "title": "Hook", "scale": 120, "copies": 3, "note": "4 walls",
                        "size": [10, 20, 30], "estimate": {"grams": 40, "minutes": 60, "profile": "strong"},
                        "colours": [{"slot": 1, "hex": "#2F6B3A", "colour": "Forest", "material": "PETG"}]})
        qs.q_change(old["id"], {"outcome": "failed", "minutes": 20, "used_g": 9})
        qs.q_change(old["id"], {"log": "Lifted at one corner."})
        qs.q_change(old["id"], {"log": "Sent to the printer from the site."})
        self.old = old["id"]

    def item(self, qid):
        return next(x for x in qs.q_list()["items"] if x["id"] == qid)

    def test_carries_the_job_and_links_last_time(self):
        new = qs.q_reprint(self.old)
        old = self.item(self.old)
        for k in ("path", "title", "scale", "size", "colours", "estimate", "copies", "note", "list"):
            self.assertEqual(new[k], old[k], k)
        self.assertEqual((new["again_of"], new["status"], new["copies_done"]), (self.old, "queued", 0))
        self.assertNotIn("outcome", new)
        last = self.item(new["id"])["last_time"]
        self.assertEqual((last["outcome"], last["minutes"], last["grams"], last["note"]),
                         ("failed", 20, 9, "Lifted at one corner."))
        qs.q_change(new["id"], {"status": "printed"})
        self.assertNotIn("last_time", self.item(new["id"]))

    def test_copies_can_be_changed(self):
        self.assertEqual(qs.q_reprint(self.old, {"copies": 5})["copies"], 5)
        with self.assertRaises(qs.ValidationError):
            qs.q_reprint(self.old, {"copies": "many"})

    def test_sheet_shows_the_spool_or_that_it_is_used_up(self):
        a = qs.q_again(self.old)
        self.assertEqual((a["copies"], a["grams"], a["missing"], a["waiting"]), (3, 40, "", True))
        self.assertEqual(a["colours"][0]["spool"]["left_g"], 100)
        qs.FILAMENT_STORE.parse = lambda: ([{"colour": "Forest", "hex": "#2F6B3A", "material": "PETG", "left_g": 0}], [])
        c = qs.q_again(self.old)["colours"][0]
        self.assertEqual((c["spool"], c["used_up"]), (None, True))

    def test_a_failed_print_is_not_an_estimate(self):
        with qs.QUEUE_STORE.lock:
            q = qs.QUEUE_STORE.load()
            next(x for x in q["items"] if x["id"] == self.old).pop("estimate")
            qs.QUEUE_STORE.save(q)
        a = qs.q_again(self.old)
        self.assertEqual((a["grams"], a["minutes"], a["last"]["grams"]), (None, None, 9))

    def test_missing_file_answers_in_words(self):
        os.remove(self.file)
        self.assertIn("is gone", qs.q_again(self.old)["missing"])
        before = len(qs.QUEUE_STORE.load()["items"])
        with self.assertRaisesRegex(qs.ValidationError, "moved, renamed or deleted"):
            qs.q_reprint(self.old)
        self.assertEqual(len(qs.QUEUE_STORE.load()["items"]), before)


if __name__ == "__main__":
    unittest.main()
