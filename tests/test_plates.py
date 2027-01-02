"""The plates of a 3MF: two, one, none, and lists that make no sense. Small boxes made here; no slicer, no printer."""
import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from unittest import mock

from PIL import Image

_TMP = tempfile.mkdtemp(prefix="spooldog-plates-")
ROOT = os.path.join(_TMP, "root")
os.environ.update(PRINTS_ROOT=ROOT, PRINTS_DATA=os.path.join(_TMP, "data"), PRINTS_CACHE=os.path.join(_TMP, "cache"),
                  PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent", PRINTS_FILER="0", PRINTS_WARM="0")
os.environ.pop("SPOOLDOG_DEMO", None)
os.makedirs(ROOT)
os.makedirs(os.environ["PRINTS_DATA"])

import canprint  # noqa: E402  (needs the temp folders above)
import estimate  # noqa: E402
import media  # noqa: E402
import plates  # noqa: E402
import printer  # noqa: E402
import printsheet  # noqa: E402
import queue_again  # noqa: E402
import queue_estimate  # noqa: E402
import queue_history  # noqa: E402
import queue_items  # noqa: E402
import queue_send  # noqa: E402
import server  # noqa: E402
from config import NotFound, ValidationError  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n-plate 2"
FACES = ((0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2), (2, 4, 6), (1, 3, 5), (3, 7, 5))


def obj(oid, w, d, h):
    v = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for z in (0, h) for y in (0, d) for x in (0, w))
    t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in FACES)
    return f'<object id="{oid}" type="model"><mesh><vertices>{v}</vertices><triangles>{t}</triangles></mesh></object>'


def plate(n, items, name=""):
    return (f'<plate><metadata key="plater_id" value="{n}"/><metadata key="plater_name" value="{name}"/>' + "".join(
        f'<model_instance><metadata key="object_id" value="{o}"/><metadata key="instance_id" value="{i}"/></model_instance>'
        for o, i in items) + "</plate>")


TWO = (plate(1, [(1, 0)], "Bottom &amp; lid"), plate(2, [(2, 0), (1, 1)]))


def project(name, plate_list, slots=(1, 2), sliced=""):
    """Box 1 (10 x 20 x 5) stands on the first plate and once more on the second, next to box 2 (30 x 10 x 8)."""
    with zipfile.ZipFile(os.path.join(ROOT, name), "w") as z:
        z.writestr("3D/3dmodel.model", '<model unit="millimeter"><metadata name="Application">OrcaSlicer</metadata><resources>'
                   + obj(1, 10, 20, 5) + obj(2, 30, 10, 8) + "</resources><build>"
                   + "".join(f'<item objectid="{o}" transform="1 0 0 0 1 0 0 0 1 {x} 0 0"/>' for o, x in ((1, 0), (2, 300), (1, 340)))
                   + "</build></model>")
        if plate_list is not None:
            z.writestr("Metadata/model_settings.config", "<config>" + "".join(
                f'<object id="{i}"><metadata key="name" value="Box {i}"/><metadata key="extruder" value="{s}"/></object>'
                for i, s in enumerate(slots, 1)) + "".join(plate_list) + "</config>")
        z.writestr("Metadata/project_settings.config", json.dumps(
            {"filament_colour": ["#CC2222", "#2222CC"], "filament_type": ["PLA", "PETG"]}))
        z.writestr("Metadata/plate_2.png", PNG)
        if sliced:
            z.writestr("Metadata/slice_info.config", sliced)
    return name



class Plates(unittest.TestCase):
    def test_a_plate_for_the_viewer(self):
        """A one-colour plate keeps its slot and colour, and has its own filament line and AR scene."""
        name = project("view.3mf", TWO)
        one = plates.pick(name, 1)
        tris, slots, palette = plates.mesh(open(os.path.join(ROOT, name), "rb").read(), one["items"])
        self.assertEqual((len(tris), set(slots.tolist()), palette[0]), (12, {1}, "#CC2222"))
        needs = canprint._plate_needs(one)
        self.assertEqual([(p["slot"], p["hex"], p["material"]) for p in needs["parts"]], [(1, "#CC2222", "PLA")])
        self.assertLess(needs["parts"][0]["g"], canprint._plate_needs(plates.pick(name, 2))["parts"][0]["g"] * 2)
        self.assertGreater(needs["parts"][0]["g"], 0)
        spec, key = media._ar_spec({"items": [{"path": name, "plate": 1}]})
        whole, other = media._ar_spec({"items": [{"path": name}]})
        self.assertEqual(spec["items"][0]["items"], one["items"])
        self.assertNotIn("items", whole["items"][0])
        self.assertNotEqual(key, other)
        media._ar_files(json.loads(json.dumps(spec)), key)
        self.assertTrue(os.path.exists(media.ar_path(key, "usdz")))

    def test_print_again_of_a_plate_that_is_gone(self):
        name = project("again.3mf", TWO)
        with mock.patch.object(estimate, "configured", return_value=False):
            item = queue_items.q_add({"path": name, "plate": 2, "by": "claude"})
        self.assertEqual(queue_again.q_again(item["id"])["missing"], "")
        project("again.3mf", None)
        self.assertIn("plate", queue_again.q_again(item["id"])["missing"])
        self.assertRaises(ValidationError, queue_again.q_reprint, item["id"])

    def test_two_plates(self):
        got = plates.listing(project("two.3mf", TWO))["plates"]
        red = {"slot": 1, "hex": "#CC2222", "material": "PLA"}
        blue = {"slot": 2, "hex": "#2222CC", "material": "PETG"}
        link = got[1].pop("picture")
        self.assertIsNone(got[0].pop("picture"))
        self.assertEqual(got, [
            {"n": 1, "name": "Bottom & lid", "objects": ["Box 1"], "colours": [red], "size": [10.0, 20.0, 5.0]},
            {"n": 2, "name": "", "objects": ["Box 2", "Box 1"], "colours": [red, blue], "size": [50.0, 20.0, 8.0]}])
        self.assertTrue(link.startswith("/api/plates/picture?path=two.3mf&plate=2&v="))
        self.assertEqual(plates.picture("two.3mf", "2"), PNG)
        self.assertRaises(NotFound, plates.picture, "two.3mf", "1")

    def test_one_plate_and_none_are_one_model(self):
        for name, listed in (("one.3mf", TWO[:1]), ("none.3mf", None), ("blank.3mf", (TWO[0], plate(2, [])))):
            project(name, listed)
            self.assertEqual(plates.listing(name)["plates"], [], name)
            self.assertEqual(media.make_mesh(name, plate="1"), media.make_mesh(name), name)

    def test_an_odd_list_is_one_model(self):
        for i, listed in enumerate((
                (TWO[0], plate(1, [(2, 0)])),                       # two plates with one number
                (TWO[0], plate(2, [(1, 0)])),                       # one thing on two plates
                (TWO[0], plate(2, [(9, 0)])),                       # a thing that is not there
                (TWO[0], "<plate>"))):                              # cut off
            name = project(f"odd{i}.3mf", listed)
            self.assertEqual(plates.listing(name)["plates"], [], i)
            self.assertIsNone(plates.pick(name, 2))
            self.assertTrue(media.make_mesh(name, plate=2))

    def test_the_mesh_of_one_plate(self):
        name = project("mesh.3mf", TWO)
        with open(os.path.join(ROOT, name), "rb") as f:
            data = f.read()
        one, two = (plates.mesh(data, plates.pick(name, n)["items"]) for n in (1, 2))
        self.assertEqual((len(one[0]), set(one[1].tolist()), float(one[0].max())), (12, {1}, 20.0))
        self.assertEqual((len(two[0]), sorted(set(two[1].tolist())), float(two[0][..., 0].min())), (24, [1, 2], 300.0))
        self.assertEqual(len({media.make_mesh(name), media.make_mesh(name, plate=1), media.make_mesh(name, plate=2)}), 3)
        self.assertRaises(NotFound, media.make_mesh, name, plate=3)
        self.assertRaises(ValidationError, media.make_mesh, name, plate="x")

    def test_a_big_project_is_read_in_the_helper(self):
        name = project("helper.3mf", TWO)
        with mock.patch.object(media, "_needs_child", return_value=True):
            self.assertEqual([p["n"] for p in plates.listing(name)["plates"]], [1, 2])
            helped = media.make_mesh(name, plate=2)
        self.assertEqual(helped, media.make_mesh(name, plate=2))

    def test_each_plate_has_its_own_estimate(self):
        out = tempfile.mkdtemp(dir=_TMP)
        for d in ("req", "done", "out"):
            os.mkdir(os.path.join(out, d))
        sliced = ('<config><plate><metadata key="index" value="2"/><metadata key="prediction" value="600"/><metadata key="weight" '
                  'value="5"/><filament id="1" used_g="2"/><filament id="2" used_g="3"/></plate></config>')
        plain, known = project("est.3mf", TWO), project("sliced.3mf", TWO, sliced=sliced)
        start = queue_estimate.estimate_start
        with mock.patch.object(estimate, "ESTIMATE_DIR", out), mock.patch.object(queue_estimate, "estimate", estimate), \
                mock.patch.object(estimate, "available", return_value=True):
            ids = [start(plain, 100, "everyday", plate=n)["id"] for n in (None, 1, 2)]
            self.assertEqual(len(set(ids)), 3)
            sizes = [os.path.getsize(os.path.join(out, "req", i + ".stl")) for i in ids]
            self.assertEqual(sizes, [84 + 50 * n for n in (36, 12, 24)])
            for i, grams in zip(ids[1:], (4.0, 9.0)):
                with open(os.path.join(out, "done", i + ".json"), "w") as f:
                    json.dump({"ok": True, "grams": grams, "minutes": 7}, f)
            one, two = (start(plain, 100, "everyday", plate=n) for n in (1, 2))
            self.assertEqual((one["state"], one["plate"], one["grams"], one["per_g"]), ("ready", 1, 4.0, [4.0]))
            self.assertEqual((two["plate"], two["grams"], two["fallback"], "per_g" in two), (2, 9.0, True, False))
            self.assertEqual(queue_estimate.estimate_get(ids[1], plain, "1"), one)
            self.assertEqual(start(plain, 100, "everyday")["state"], "pending")
            two = start(known, 100, "everyday", plate=2)
            self.assertEqual((two["state"], two["minutes"], two["grams"], two["per_g"]), ("ready", 10.0, 5.0, [2.0, 3.0]))

    def test_a_plate_is_a_print_of_its_own(self):
        """Two plates are two queue items; Send slices only the plate asked for. A pretend printer and slicer."""
        os.makedirs(os.path.join(ROOT, "Things", "Tray"), exist_ok=True)
        name = project("Things/Tray/tray.3mf", TWO)
        with mock.patch.object(queue_items, "_auto_estimate"):
            one, two = (queue_items.q_add({"path": name, "plate": n}) for n in (1, 2))
            whole = queue_items.q_add({"path": name})
        self.assertEqual([(i["title"], i.get("plate")) for i in (one, two, whole)],
                         [("tray, plate 1", 1), ("tray, plate 2", 2), ("tray", None)])
        self.assertEqual(one["size"], [10.0, 20.0, 5.0])
        self.assertEqual(queue_again.q_reprint(one["id"])["plate"], 1)
        self.assertEqual(printer.matches(two, "tray_plate_2_SMOOTH.gcode"), 1)
        self.assertEqual(printer.matches(two, "tray_SMOOTH.gcode"), 0)
        first, eleventh, twelfth = ({"title": f"Desk tray, plate {n}", "plate": n} for n in (1, 11, 12))
        self.assertIs(printer.item_for_gcode([first, {**twelfth, "status": "printed"}], "Desk_tray_plate_12_PLA.gcode")["plate"], 12)
        self.assertIs(printer.item_for_gcode([first, eleventh], "Desk_tray_plate_1_1h20m.gcode")["plate"], 1)

        sent = []
        with mock.patch.object(queue_send, "PRINTER_URL", "http://pretend"), \
                mock.patch.object(queue_send, "printer_loaded", return_value={"heads": []}), \
                mock.patch.object(queue_send, "_send_watch"), \
                mock.patch.multiple(estimate, configured=lambda: True, available=lambda: True, supports_send=lambda: True,
                                    submit_send=lambda tris, *a: sent.append(len(tris)) or "send-1"):
            queue_send.q_send(one["id"])
            self.assertEqual(sent, [12])            # the one box on plate 1
            with self.assertRaisesRegex(ValidationError, "several colours"):
                queue_send.q_send(two["id"])
            with self.assertRaisesRegex(ValidationError, "several colours"):
                queue_send.q_send(whole["id"])
        self.assertEqual(sent, [12])

    def test_over_http(self):
        name = project("web.3mf", TWO)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        base = f"http://127.0.0.1:{httpd.server_port}"

        def get(path):
            with urllib.request.urlopen(base + path) as r:
                return r.headers, r.read()
        listed = json.loads(get("/api/plates?path=" + name)[1])["plates"]
        head, body = get(listed[1]["picture"])
        self.assertEqual((head["Content-Type"], body), ("image/png", PNG))
        whole, one = get("/mesh?path=" + name), get(f"/mesh?path={name}&plate=1")
        self.assertNotEqual(whole[0]["ETag"], one[0]["ETag"])
        self.assertLess(len(one[1]), len(whole[1]))
        with self.assertRaises(urllib.error.HTTPError) as gone:
            get(f"/mesh?path={name}&plate=7")
        self.assertEqual(gone.exception.code, 404)

    def test_history_says_which_plate(self):
        log = [{"t": "2026-12-01 10:00", "outcome": "printed"}]
        rows = queue_history._history_rows([{"id": "a", "path": "x.3mf", "plate": 2, "log": log}, {"id": "b", "path": "y.stl", "log": log}])
        self.assertEqual([r.get("plate") for r in rows], [2, None])

    def test_the_printed_queue_and_history_show_each_plate(self):
        """Each plate's own picture on paper, the file's when a plate has none or is gone, and the plate's number."""
        name = project("paper.3mf", TWO)
        whole = os.path.join(_TMP, "whole.png")
        Image.new("RGB", (400, 400), "blue").save(whole)
        with zipfile.ZipFile(os.path.join(ROOT, name)) as z:
            kept = {n: z.read(n) for n in z.namelist()}
        for n, colour in ((1, "red"), (2, "lime")):
            buf = io.BytesIO()
            Image.new("RGB", (400, 400), colour).save(buf, "PNG")
            kept[f"Metadata/plate_{n}.png"] = buf.getvalue()
        with zipfile.ZipFile(os.path.join(ROOT, name), "w") as z:
            for n, body in kept.items():
                z.writestr(n, body)
        bare = project("paper-bare.3mf", TWO)           # no picture of plate 1
        log = [{"t": "2026-12-01 10:00", "outcome": "printed"}]
        items = [{"id": str(i), "path": path, "title": title, "plate": n, "log": log} for i, (path, title, n) in enumerate((
            (name, "Tray, plate 1", 1), (name, "My tray", 2), (bare, "Bare", 1), (name, "Gone", 9), (name, "All", None)))]

        def drawn(row, *args):
            page = mock.Mock()
            row(page, *args, 0)
            (jpg, w, h), *_ = page.picture.call_args[0]
            self.assertEqual((w, h), (200, 200))
            rgb = Image.open(io.BytesIO(jpg)).convert("RGB").getpixel((100, 100))
            line = page.text.call_args_list[1][0][2] if row is printsheet._list_row else "".join(t for t, _ in page.run.call_args[0][2])
            return "RGB"[rgb.index(max(rgb))], "plate" in line
        want = [("R", False), ("G", True), ("B", True), ("B", True), ("B", False)]      # the title says plate 1 already
        with mock.patch.object(media, "make_thumb", return_value=whole):
            self.assertEqual([drawn(printsheet._list_row, it, {}) for it in items], want)
            self.assertEqual([drawn(printsheet._history_row, r) for r in queue_history._history_rows(items)], want)


if __name__ == "__main__":
    unittest.main()
