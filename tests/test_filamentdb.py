"""The shared filament list: a throwaway list, the real server in-process and a stub list server."""
import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_TMP = tempfile.mkdtemp(prefix="spooldog-filamentdb-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent")
os.makedirs(os.environ["PRINTS_ROOT"])
os.makedirs(os.environ["PRINTS_DATA"])

import server  # noqa: E402  (needs the temp folders above)
import filamentdb  # noqa: E402
import settings  # noqa: E402

WEEK, CAP = filamentdb.WEEK, filamentdb.MAX_ANSWER
TABLE = ("# Filaments\n\n"
         "| Colour | Hex | Material | Finish | Brand | Spool | Status | Notes |\n"
         "|---|---|---|---|---|---|---|---|\n"
         "| Wobble | #226633 | PLA | matte | Zorbworks | 1 kg | have | Shed |\n"
         "| Two Tone | #c8102e | PETG | silk | Zorbworks | 750 g | have | Gifts |\n")


def entry(i, **kw):
    """One made-up entry in the shape the shared list uses."""
    e = {"id": f"madeup-{i}", "manufacturer": "Zorbworks", "name": f"Colour {i}", "material": "PLA",
         "density": 1.24, "weight": 1000, "spool_weight": 189, "spool_type": None, "diameter": 1.75,
         "color_hex": "FFFFFF", "color_hexes": None, "transmission_distance": None, "extruder_temp": 210,
         "extruder_temp_range": None, "bed_temp": 60, "bed_temp_range": None, "finish": None,
         "multi_color_direction": None, "pattern": None, "translucent": False, "glow": False,
         "country_of_origin": None}
    e.update(kw)
    return e


SMALL = [
    entry(1, id="zorbworks-pla-matte-white", name="Matte White", finish="matte", color_hex="F5F5F0",
          extruder_temp=215, bed_temp=55),
    entry(2, id="zorbworks-pla-matte-white-285", name="Matte White", finish="matte", color_hex="F5F5F0",
          extruder_temp=215, bed_temp=55, diameter=2.85),     # the same spool in another diameter
    entry(3, id="petgworks-petg-matte-white", manufacturer="Petgworks", material="PETG", name="Matte White",
          finish="matte", color_hex="EFEFEF"),
    entry(4, id="wobbleworks-abs-white", manufacturer="Wobbleworks", material="ABS", name="White",
          extruder_temp=245, bed_temp=90),
    entry(5, id="zorbworks-pla-twotone", name="Two Tone", finish="silk", color_hex=None, weight=750,
          spool_weight=None, extruder_temp=None, bed_temp=None, color_hexes=["C8102E", "D4AF37"]),
    entry(6, id="not-a-spool", name="", material="", weight=None, spool_weight=None, color_hex="zzz"),
]
MAKERS = [f"Zorp{x}" for x in range(50)]
MATERIALS = ["PLA", "PETG", "ABS", "ASA", "TPU", "Nylon"]
FINISHES = [None, "matte", "glossy", "silk"]
BIG = [entry(10000 + i, id=f"madeup-{i}", manufacturer=MAKERS[i % 50], material=MATERIALS[i % 6],
             name=f"Wobble {i}", finish=FINISHES[i % 4], color_hex="%06X" % (i * 2654435761 % 0xFFFFFE),
             extruder_temp=180 + i % 60, bed_temp=45 + i % 25) for i in range(10000)]

STUB = {"status": 200, "body": json.dumps(SMALL).encode(), "seen": []}


class Stub(BaseHTTPRequestHandler):
    def do_GET(self):
        STUB["seen"].append(self.path)
        self.send_response(STUB["status"])
        self.send_header("Content-Length", str(len(STUB["body"])))
        self.end_headers()
        self.wfile.write(STUB["body"])

    def log_message(self, *a):
        pass


def serve(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def setUpModule():
    global SRV, LIST, GOOD_URL, DEAD_URL
    with open(os.path.join(os.environ["PRINTS_ROOT"], server.FILAMENT_FILE), "w", encoding="utf-8") as f:
        f.write(TABLE)
    SRV, LIST = serve(server.Handler), serve(Stub)
    GOOD_URL = f"http://127.0.0.1:{LIST.server_port}/filaments.json"
    DEAD_URL = "http://127.0.0.1:9/filaments.json"      # nothing answers on this port
    filamentdb.URL = GOOD_URL


def tearDownModule():
    for s in (SRV, LIST):
        s.shutdown()
        s.server_close()
    shutil.rmtree(_TMP, ignore_errors=True)


def req(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", SRV.server_port, timeout=30)
    c.request(method, path, None if body is None else json.dumps(body).encode())
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, json.loads(data)


def listing(q="", limit=""):
    return req("GET", "/api/filament-list?" + urllib.parse.urlencode({"q": q, "limit": limit}))[1]


def turn(on=True):
    return req("POST", "/api/settings", {"filament_list": on})[1]["filament_list"]


def idle(tries=600):
    for _ in range(tries):
        if not filamentdb._busy:
            return
        time.sleep(0.02)
    raise AssertionError("still asking for the list")


def settle(want=("ready",), tries=600):
    for _ in range(tries):
        st = listing()
        if st["state"] in want:
            return st
        time.sleep(0.02)
    raise AssertionError("the list never settled")


def refetch(**kw):
    """One fresh attempt at the list (the week is shortened for it), and what the site says afterwards."""
    filamentdb.WEEK = 0
    for k, v in kw.items():
        if k == "cap":
            filamentdb.MAX_ANSWER = v
        elif k == "url":
            filamentdb.URL = v
        else:
            STUB[k] = v
    listing()          # this one asks, with the week shortened
    idle()
    filamentdb.WEEK, filamentdb.MAX_ANSWER, filamentdb.URL = WEEK, CAP, GOOD_URL
    STUB.update(status=200, body=json.dumps(SMALL).encode())
    idle()             # the week is back, so nothing else asks now
    return listing()


def reset():
    for f in ("settings.json", "filament-list.json"):
        try:
            os.remove(os.path.join(os.environ["PRINTS_DATA"], f))
        except OSError:
            pass
    with open(os.path.join(os.environ["PRINTS_ROOT"], server.FILAMENT_FILE), "w", encoding="utf-8") as f:
        f.write(TABLE)
    idle()
    settings._cache.update(mtime=None)
    filamentdb.WEEK, filamentdb.MAX_ANSWER, filamentdb.URL = WEEK, CAP, GOOD_URL
    filamentdb._cache.update(sig=None, day=None, tried=None, items=[])
    filamentdb._problem = ""
    STUB.update(status=200, body=json.dumps(SMALL).encode(), seen=[])


class SharedList(unittest.TestCase):
    def setUp(self):
        reset()

    def test_off_makes_no_request_at_all(self):
        st = listing()
        self.assertEqual((st["state"], st["items"], st["updated"], st["message"]), ("off", [], None, ""))
        self.assertIs(turn(False), False)
        listing()
        listing("zorbworks pla")
        self.assertEqual(STUB["seen"], [])

    def test_turning_it_on_fetches_once(self):
        self.assertIs(turn(True), True)
        st = settle()
        self.assertEqual(st["state"], "ready")
        self.assertEqual(STUB["seen"], ["/filaments.json"])
        self.assertEqual(st["updated"], time.strftime("%Y-%m-%d"))
        self.assertEqual(st["message"], "")
        self.assertEqual(sorted(i["id"] for i in st["items"]),   # the 2.85 mm twin and the not-a-spool entry are not kept
                         ["petgworks-petg-matte-white", "wobbleworks-abs-white", "zorbworks-pla-matte-white",
                          "zorbworks-pla-twotone"])
        for _ in range(3):
            listing("zorbworks pla")
        self.assertEqual(len(STUB["seen"]), 1)     # page loads do not keep asking
        turn(False)
        self.assertEqual((listing()["state"], listing()["items"]), ("off", []))
        turn(True)                                  # switched on again: the copy that stayed is used again
        self.assertEqual(listing()["state"], "ready")
        self.assertEqual(len(STUB["seen"]), 1)

    def test_every_word_must_match_and_the_best_shortest_come_first(self):
        turn(True)
        settle()
        ids = lambda q, limit="": [i["id"] for i in listing(q, limit)["items"]]  # noqa: E731
        self.assertEqual(ids("zorbworks pla matte white")[0], "zorbworks-pla-matte-white")   # any order
        self.assertEqual(ids("white matte pla zorbworks")[0], "zorbworks-pla-matte-white")
        self.assertEqual(ids("matte white"), ["zorbworks-pla-matte-white", "petgworks-petg-matte-white"])
        self.assertEqual(ids("MATTE  WHITE"), ["zorbworks-pla-matte-white", "petgworks-petg-matte-white"])
        self.assertEqual(ids("matte white zorbworks"), ["zorbworks-pla-matte-white"])
        self.assertEqual(ids("matte white zebra"), [])       # one word nowhere: not an answer
        self.assertEqual(ids("zebra"), [])
        self.assertEqual(ids("white matte", 1), ["zorbworks-pla-matte-white"])   # the shorter label first
        self.assertEqual(ids("silk"), ["zorbworks-pla-twotone"])
        self.assertNotIn("zorbworks-pla-matte-white-285", ids("matte white"))    # kept once, the 1.75 mm one
        self.assertEqual(req("GET", "/api/filament-list?limit=nonsense")[0], 400)

    def test_facts_the_list_does_not_have_stay_null(self):
        turn(True)
        st = settle()
        items = {i["id"]: i for i in st["items"]}
        self.assertEqual(set(items["zorbworks-pla-matte-white"]),
                         {"id", "label", "maker", "material", "finish", "colour", "hex", "hex2", "weight_g",
                          "empty_g", "nozzle_c", "bed_c"})
        self.assertEqual(items["zorbworks-pla-matte-white"]["label"], "Zorbworks PLA Matte White")
        self.assertEqual(items["zorbworks-pla-matte-white"]["hex"], "#F5F5F0")
        self.assertEqual((items["zorbworks-pla-matte-white"]["nozzle_c"],
                          items["zorbworks-pla-matte-white"]["bed_c"]), (215, 55))
        self.assertEqual(items["zorbworks-pla-twotone"]["hex"], "#C8102E")
        self.assertEqual(items["zorbworks-pla-twotone"]["hex2"], "#D4AF37")
        self.assertEqual((items["zorbworks-pla-twotone"]["weight_g"], items["zorbworks-pla-twotone"]["empty_g"]),
                         (750, None))
        self.assertIsNone(items["zorbworks-pla-twotone"]["nozzle_c"])
        self.assertIsNone(items["zorbworks-pla-twotone"]["bed_c"])
        self.assertNotIn("not-a-spool", items)

    def test_a_bad_answer_keeps_the_copy_that_was(self):
        turn(True)
        st = settle()
        before = ([i["id"] for i in st["items"]], st["updated"])
        self.assertEqual(refetch(status=503)["message"],
                         "The shared filament list could not be read: it says it is not ready.")
        after = listing()
        self.assertEqual(([i["id"] for i in after["items"]], after["updated"]), before)
        self.assertEqual(refetch(status=200, body=b"this is not the list")["message"],
                         "The shared filament list answer was not a list of filaments.")
        self.assertEqual(([i["id"] for i in listing()["items"]], listing()["updated"]), before)
        self.assertEqual(refetch(status=200, cap=400, body=b'["' + b'x",' * 400 + b'x"]')["message"],
                         "The shared filament list answer was too big to keep.")
        self.assertEqual(([i["id"] for i in listing()["items"]], listing()["updated"]), before)
        st = refetch()      # a good answer again
        self.assertEqual((st["state"], st["message"]), ("ready", ""))

    def test_no_network_keeps_the_old_copy(self):
        turn(True)
        st = settle()
        before = ([i["id"] for i in st["items"]], st["updated"])
        st = refetch(url=DEAD_URL)
        self.assertEqual(st["state"], "ready")      # the copy is here, so the page still has its list
        self.assertIn("the address did not answer", st["message"])
        self.assertEqual(([i["id"] for i in st["items"]], st["updated"]), before)

    def test_a_failed_answer_waits_out_the_week_too(self):
        STUB.update(status=502, body=b"")
        turn(True)
        st = settle(("failed",))
        self.assertEqual((st["state"], st["items"]), ("failed", []))
        self.assertIn("error 502", st["message"])
        self.assertIsNone(st["updated"])
        for _ in range(3):
            listing()
        self.assertEqual(len(STUB["seen"]), 1)      # a page load does not keep knocking
        turn(False)
        turn(True)                                  # switched on again tries once more
        settle(("failed", "ready"))
        self.assertEqual(len(STUB["seen"]), 2)

    def test_it_asks_again_once_the_week_has_passed(self):
        turn(True)
        settle()
        self.assertEqual(len(STUB["seen"]), 1)
        refetch()
        self.assertEqual(len(STUB["seen"]), 2)

    def test_searching_10000_entries_answers_in_under_50_ms(self):
        STUB.update(body=json.dumps(BIG).encode())
        turn(True)
        st = settle()
        self.assertEqual((st["state"], len(filamentdb._cache["items"])), ("ready", 10000))
        warm = listing("zorp1", 5)                  # the copy is read and its index built once
        self.assertEqual(len(warm["items"]), 5)
        target = BIG[4201]
        slowest = 0.0
        for _ in range(5):
            t = time.perf_counter()
            out = listing(f"{target['finish']} {target['name']} {target['manufacturer']} {target['material']}", 20)
            slowest = max(slowest, time.perf_counter() - t)
            self.assertEqual(out["items"][0]["id"], target["id"])
        self.assertLess(slowest, 0.05)
        t = time.perf_counter()
        out = listing("wobble", 100)
        self.assertEqual((len(out["items"]), out["items"][0]["id"].startswith("madeup-")), (100, True))
        self.assertLess(time.perf_counter() - t, 0.05)


class Entries(unittest.TestCase):
    def test_ids_with_signs_and_every_spool_weight_are_kept(self):
        got = [filamentdb._clean(entry(i, id=f"zorbworks_pla+_white(new)_{w}_{d}_n", name="White", weight=w, diameter=d))
               for i, (w, d) in enumerate([(500, 1.75), (1000, 2.85), (1000, 1.75)])]
        self.assertNotIn(None, got)
        self.assertEqual([(e["weight_g"], e["_d"]) for e in filamentdb._dedupe(got)], [(500, 1750), (1000, 1750)])


class NewSpoolColumns(unittest.TestCase):
    def setUp(self):
        reset()

    def filaments(self):
        return {r["colour"]: r for r in req("GET", "/api/filaments")[1]["filaments"]}

    def table(self):
        with open(os.path.join(os.environ["PRINTS_ROOT"], server.FILAMENT_FILE), encoding="utf-8") as f:
            return f.read()

    def test_a_new_spool_starts_with_the_filament_on_it(self):
        status, data = req("POST", "/api/filaments", {"op": "add", "row": {
            "colour": "Fresh", "hex": "#112233", "material": "PLA", "finish": "matte", "brand": "Zorbworks",
            "full_g": 1000, "empty_g": 189}})
        self.assertEqual(status, 200)
        fresh = {r["colour"]: r for r in data["filaments"]}["Fresh"]
        self.assertEqual((fresh["full_g"], fresh["left_g"], fresh["empty_g"]), (1000, 1000, 189))
        self.assertIn("| Full (g) |", self.table())
        self.assertIn("| 189 | 1000 | 1000 |", self.table())
        # an amount from the form wins over the full weight
        req("POST", "/api/filaments", {"op": "add", "row": {"colour": "Partly", "hex": "#445566",
                                                            "full_g": 1000, "left_g": 300}})
        self.assertEqual((self.filaments()["Partly"]["full_g"], self.filaments()["Partly"]["left_g"]), (1000, 300))
        # an empty amount, as the form sends it, is no amount
        req("POST", "/api/filaments", {"op": "add", "row": {"colour": "Unsaid", "hex": "#556677",
                                                            "full_g": 750, "left_g": ""}})
        self.assertEqual(self.filaments()["Unsaid"]["left_g"], 750)
        # no full weight: no new column and nothing invented
        req("POST", "/api/filaments", {"op": "add", "row": {"colour": "Plain", "hex": "#778899"}})
        self.assertEqual(self.filaments()["Plain"]["left_g"], None)

    def test_full_and_temps_are_their_own_columns(self):
        row = self.filaments()["Wobble"]
        status, data = req("POST", "/api/filaments", {"op": "save", "line": row["line"],
                                                      "was": {"colour": "Wobble", "hex": row["hex"]},
                                                      "row": {**row, "full_g": 750, "nozzle_c": 210, "bed_c": 60}})
        self.assertEqual(status, 200)
        wobble = {r["colour"]: r for r in data["filaments"]}["Wobble"]
        self.assertEqual((wobble["full_g"], wobble["nozzle_c"], wobble["bed_c"]), (750, 210, 60))
        text = self.table()
        self.assertIn("| Full (g) | Temps |", text)
        self.assertIn("| 750 | 210 / 60 |", text)
        # saving something else leaves both cells as they are
        req("POST", "/api/filaments", {"op": "save", "line": wobble["line"], "was": {"colour": "Wobble",
                                      "hex": wobble["hex"]}, "row": {**wobble, "notes": "Shed shelf"}})
        wobble = self.filaments()["Wobble"]
        self.assertEqual((wobble["full_g"], wobble["nozzle_c"], wobble["bed_c"]), (750, 210, 60))
        self.assertEqual((wobble["left_g"], wobble["empty_g"]), (None, None))
        # one temperature on its own is the nozzle; clearing both empties the cell
        req("POST", "/api/filaments", {"op": "save", "line": wobble["line"], "was": {"colour": "Wobble",
                                      "hex": wobble["hex"]}, "row": {**wobble, "nozzle_c": 230, "bed_c": ""}})
        wobble = self.filaments()["Wobble"]
        self.assertEqual((wobble["nozzle_c"], wobble["bed_c"]), (230, None))
        req("POST", "/api/filaments", {"op": "save", "line": wobble["line"], "was": {"colour": "Wobble",
                                      "hex": wobble["hex"]}, "row": {**wobble, "nozzle_c": "", "bed_c": ""}})
        self.assertEqual((self.filaments()["Wobble"]["nozzle_c"], self.filaments()["Wobble"]["bed_c"]), (None, None))
        self.assertEqual(req("POST", "/api/filaments", {"op": "save", "line": wobble["line"],
                                                        "was": {"colour": "Wobble", "hex": wobble["hex"]},
                                                        "row": {**wobble, "full_g": "lots"}})[0], 400)
        self.assertEqual(req("POST", "/api/filaments", {"op": "save", "line": wobble["line"],
                                                        "was": {"colour": "Wobble", "hex": wobble["hex"]},
                                                        "row": {**wobble, "bed_c": "hot"}})[0], 400)


if __name__ == "__main__":
    unittest.main()
