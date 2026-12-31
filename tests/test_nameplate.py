import errno
import json
import os
import re
import shutil
import struct
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from unittest import mock
from xml.etree import ElementTree

import numpy as np

os.environ.setdefault("PRINTS_CACHE", os.path.join(tempfile.gettempdir(), "spooldog-nameplate-cache"))

import config  # noqa: E402
import nameplate  # noqa: E402  (needs the temp cache path above)
import platefonts  # noqa: E402


class NameplateIconTest(unittest.TestCase):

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

    @staticmethod
    def _logo(body, box="0 0 24 24"):
        status, out = nameplate.api_icon({"svg": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}">{body}</svg>'})
        return status, out.get("error") or [(len(g["outer"]) // 2, len(g["holes"])) for g in out["groups"]]

    def test_what_a_drawing_program_hides_is_not_built(self):
        dot = '<circle cx="12" cy="12" r="5"/>'
        alone = self._logo(dot)
        square = '<rect width="24" height="24"{}/>'
        for label, body in (
            ("clip", f'{dot}<defs><clipPath id="a">{square.format("")}</clipPath></defs>'),
            ("no fill", square.format(' style="stroke:#000;fill:none"') + dot),
            ("hidden", f'<g style="display:none">{square.format("")}</g>{dot}'),
        ):
            self.assertEqual(self._logo(body), alone, label)
        ring = '<path style="fill-rule:evenodd" d="M0 0H20V20H0ZM5 5H15V15H5Z"/>'
        self.assertEqual(self._logo(ring), (200, [(4, 1)]))

    def test_curves_are_as_fine_at_any_scale(self):
        def points(k):
            return f'<path d="M0 {12 / k}C0 0 {24 / k} 0 {24 / k} {12 / k}C{24 / k} {24 / k} 0 {24 / k} 0 {12 / k}Z"/>'

        plain = self._logo(points(1))
        self.assertGreater(plain[1][0][0], 40)
        self.assertEqual(self._logo(f'<g transform="scale(100)">{points(100)}</g>'), plain)
        self.assertEqual(self._logo(points(24), "0 0 1 1"), plain)

    def test_arcs_and_smooth_curves(self):
        import nameplate

        def extent(d):
            (c,), _ = nameplate._svg_contours(f'<svg viewBox="0 0 24 24"><path d="{d}"/></svg>')
            xs, ys = zip(*c)
            return [round(v, 1) for v in (min(xs), max(xs), min(ys), max(ys))]

        self.assertEqual(extent("M2 12A10 10 0 1 1 22 12A10 10 0 1 1 2 12Z"), [2, 22, 2, 22])
        self.assertEqual(extent("M2 12a10 10 0 0120 0z"), [2, 22, 2, 12])      # flags written together
        self.assertEqual(extent("M0 12C0 4 12 4 12 12S24 20 24 12L12 24Z")[1:], [24, 6, 24])
        self.assertEqual(extent("M0 12Q6 0 12 12T24 12L12 24Z"), [0, 24, 6, 24])

    def test_a_colour_set_by_a_class_is_read(self):
        dot = '<circle cx="12" cy="12" r="5"/>'
        sheet = '<defs><style>.a, .cls-1 { fill: none; stroke: #000 }</style></defs>'
        self.assertEqual(self._logo(f'{sheet}<rect class="cls-1" width="24" height="24"/>{dot}'), self._logo(dot))

    def test_a_logo_with_no_size_has_smooth_curves(self):
        status, out = nameplate.api_icon({"svg": '<svg><path d="M0 1C0 0 2 0 2 1C2 2 0 2 0 1Z"/></svg>'})
        self.assertEqual(status, 200, out)
        self.assertGreater(len(out["groups"][0]["outer"]), 80)

    def test_a_line_after_a_closed_shape_starts_where_that_began(self):
        self.assertEqual(self._logo('<path d="M0 0h9v9zl-5 0l0 -5z"/>'), (200, [(3, 0), (3, 0)]))

    def test_a_logo_that_cannot_be_read_says_so_at_once(self):
        for label, body in (
            ("a number after the end", '<path d="M0 0L9 0L9 9Z 5 5"/>'),
            ("groups in groups", "<g>" * 5000 + "</g>" * 5000),
            ("wild curves", '<path d="M0 0' + "c1e6 1e6 -1e6 1e6 9 9" * 2500 + 'z"/>'),
            ("turned for ever", '<g transform="rotate(1e999)"><rect width="5" height="5"/></g>'),
            ("endless", '<circle r="inf"/>'),
            ("half a letter", '<g id="\ud83d"/>'),
        ):
            status, said = self._logo(body)
            self.assertEqual(status, 400, label)
            self.assertRegex(said, r"^This SVG .*\.$", label)

    def test_icon_api_lists_builtin_icons(self):
        import nameplate

        status, out = nameplate.api_nameplate_icons()
        self.assertEqual(status, 200)
        names = {item["name"] for item in out["icons"]}
        import plateicons

        self.assertEqual(names, set(nameplate.ICONS) | set(plateicons.SHAPES))
        for item in out["icons"]:
            self.assertTrue(item["label"])
            self.assertTrue(item["svg"].startswith("<svg"))
            self.assertIn("<path", item["svg"])


class NameplateQRTest(unittest.TestCase):
    """An optional text or link cut into the back of the plate as a shallow recessed QR code."""

    def test_encoder_matches_reference_vectors_for_two_short_strings(self):
        """Whole matrices for two short strings, taken from python-qrcode 8.3.1 (byte mode, error M).

        The reference library lives outside the repo; the vectors below are its output for the same
        two strings, and the module's own encoder reproduces them exactly.
        """
        import nameplate

        vectors = {
            "hi": (1, 21, [
                "111111100111101111111",
                "100000100110101000001",
                "101110101101101011101",
                "101110101100101011101",
                "101110101001101011101",
                "100000101100101000001",
                "111111101010101111111",
                "000000001011100000000",
                "101111100000101111100",
                "011101010010100100001",
                "001100110101010011110",
                "111010000100000110100",
                "111010100001010010101",
                "000000001001111001001",
                "111111100010101100010",
                "100000101111111001001",
                "101110101000100100100",
                "101110101110100100100",
                "101110101001010011100",
                "100000100110000110100",
                "111111101011010011110",
            ]),
            "https://example.com/p/7": (2, 25, [
                "1111111000011100101111111",
                "1000001001100111101000001",
                "1011101011001010001011101",
                "1011101010011111001011101",
                "1011101010011100101011101",
                "1000001010101011001000001",
                "1111111010101010101111111",
                "0000000011100010100000000",
                "1011111000000100001111100",
                "0100000101001100010100010",
                "0010001100010111100101011",
                "0110110000000011101100001",
                "1011101100111111011010111",
                "1011010001000010100101010",
                "1000111001011001001111011",
                "1010100011110001111110001",
                "1001101001110100111110100",
                "0000000010001101100011000",
                "1111111001000110101010111",
                "1000001011001010100011010",
                "1011101010101101111110111",
                "1011101011000011011011111",
                "1011101010011111000001101",
                "1000001000110010110111001",
                "1111111010011000011111111",
            ]),
        }

        for text, (version, size, rows) in vectors.items():
            grid, got_version = nameplate._qr_encode(text)
            self.assertEqual(got_version, version, text)
            self.assertEqual(len(grid), size, text)
            self.assertEqual(["".join(str(v) for v in row) for row in grid], rows, text)

        codewords = nameplate._qr_codewords(b"hi", 1)
        self.assertEqual(codewords[:4], [64, 38, 134, 144], codewords)
        self.assertEqual(len(codewords), 26, codewords)

    def test_encoder_picks_the_lowest_penalty_mask_like_the_reference(self):
        import nameplate

        for text in ("hi", "https://example.com/p/7"):
            data = text.encode("utf-8")
            grid, version = nameplate._qr_encode(text)
            size = nameplate._qr_matrix_size(version)
            reserved = nameplate._qr_reserved_cells(version)
            fn = nameplate._qr_function_modules(version)

            def masked(mask):
                data_grid = [[0] * size for _ in range(size)]
                nameplate._qr_place_codewords(data_grid, reserved, version, data)
                out = [row[:] for row in data_grid]
                for r in range(size):
                    for c in range(size):
                        if reserved[r][c]:
                            out[r][c] = fn[r][c]
                        elif nameplate._QR_MASK_FN[mask](r, c):
                            out[r][c] ^= 1
                bits = nameplate._qr_format_bits(mask)
                for r, c, bit in nameplate._qr_format_positions(size):
                    out[r][c] = bits[bit]
                return out

            scores = [nameplate._qr_mask_penalty(masked(mask)) for mask in range(8)]
            chosen = next(mask for mask in range(8) if masked(mask) == grid)
            self.assertEqual(chosen, min(range(8), key=lambda mask: scores[mask]), (text, scores))

    def test_versions_and_matrix_sizes_follow_byte_mode_limits(self):
        import nameplate

        for byte_len, version in ((1, 1), (14, 1), (15, 2), (26, 2), (27, 3), (42, 3), (43, 4), (62, 4), (63, 5), (84, 5), (85, 6), (100, 6)):
            self.assertEqual(nameplate._qr_pick_version(byte_len), version, byte_len)
        self.assertEqual(len(nameplate._qr_encode("x" * 100)[0]), 41)
        with self.assertRaises(ValueError) as ctx:
            nameplate._qr_pick_version(107)
        self.assertEqual(str(ctx.exception), nameplate._QR_TOO_LONG_ERROR)


class NameplateShapeTest(unittest.TestCase):
    def test_the_form_gets_the_font_files(self):
        for font_id in platefonts.FONTS:
            self.assertGreater(len(platefonts.font_bytes(font_id, nameplate.DEFAULT_FONT)), 1000)
        with self.assertRaises(platefonts.LetterError):
            platefonts.font_bytes("../server", nameplate.DEFAULT_FONT)


class NameplateLettersTest(unittest.TestCase):
    def _crafted(self, change):
        """The default font with some tables replaced."""
        with open(nameplate.DEFAULT_FONT, "rb") as f:
            data = bytearray(f.read())
        for i in range(struct.unpack(">H", data[4:6])[0]):
            at = 12 + 16 * i
            tag, _sum, off, size = struct.unpack(">4sIII", data[at:at + 16])
            new = change(tag.decode("latin1"), bytes(data[off:off + size]))
            if new is not None:
                data[at + 8:at + 16] = struct.pack(">II", len(data), len(new))
                data += new
        return bytes(data)

    def test_an_overlapping_letter_map_is_refused(self):
        n = 3
        sub = struct.pack(">7H", 4, 16 + 8 * n, 0, 2 * n, 0, 0, 0)
        sub += struct.pack(f">{n}H", *[0xFFFE] * n) + bytes(2) + bytes(6 * n)
        cmap = struct.pack(">4HI", 0, 1, 3, 1, 12) + sub
        data = self._crafted(lambda tag, _old: cmap if tag == "cmap" else None)
        self.assertEqual(platefonts.api_upload(data)[0], 400)

    def test_a_letter_of_nested_parts_is_refused(self):
        font = nameplate._TTFont(nameplate.DEFAULT_FONT)
        a = font.glyph_id("A")
        parts = 2000       # "A" this many times over
        glyph = struct.pack(">5h", -1, 0, 0, 0, 0) + b"".join(
            struct.pack(">HHbb", 0x0022 if i < parts - 1 else 0x0002, font.glyph_id("l"), 0, 0) for i in range(parts))
        real = font._data[font._glyf_off:]
        loca = [x + len(glyph) for x in font._loca]
        loca[a], loca[a + 1] = 0, len(glyph)
        # the glyph after "A" moves with the rest and is not read here
        font._data, font._glyf_off, font._loca = glyph + real, 0, loca
        with self.assertRaisesRegex(ValueError, "too many points"):
            font._read_glyph_raw(a)


    def test_a_damaged_letter_is_left_out(self):
        font = nameplate._TTFont(nameplate.DEFAULT_FONT)
        z = font.glyph_id("Z")

        def damage(tag, old):
            if tag != "glyf":
                return None
            at = font._loca[z]
            return old[:at] + struct.pack(">h", 0x7FFF) + bytes(8) + b"\xff" * (font._loca[z + 1] - at - 10) \
                + old[font._loca[z + 1]:]

        status, out = platefonts.api_upload(self._crafted(damage))
        self.assertEqual(status, 200, out)
        _, sheet = platefonts.api_glyphs(out["id"], False, nameplate.DEFAULT_FONT)
        self.assertNotIn("Z", sheet["glyphs"])
        self.assertIn("Y", sheet["glyphs"])

    def test_a_font_two_people_choose_at_once(self):
        with open(platefonts.path_of("lobster", ""), "rb") as f:
            data = f.read()
        with ThreadPoolExecutor(8) as pool:
            found = list(pool.map(lambda _: platefonts.api_upload(data), range(16)))
        self.assertEqual({status for status, _ in found}, {200})
        self.assertEqual([n for n in os.listdir(platefonts._own_dir()) if n.endswith(".tmp")], [])

    def test_only_fonts_are_taken(self):
        for data in (b"", b"no font at all", b"\x00\x01\x00\x00" + bytes(40), bytes(platefonts.MAX_UPLOAD + 1)):
            self.assertEqual(platefonts.api_upload(data)[0], 400)

    def test_every_font_comes_with_a_licence_and_its_letters(self):
        folder = os.path.dirname(platefonts.path_of("archivo", nameplate.DEFAULT_FONT))
        self.assertGreaterEqual(len([n for n in os.listdir(folder) if not n.endswith((".ttf", ".otf"))]), 1)
        for font_id in platefonts.FONTS:
            _, sheet = platefonts.api_glyphs(font_id, False, nameplate.DEFAULT_FONT)
            for ch in "ABCXYZabcxyz0123456789-&":
                advance, *contours = sheet["glyphs"][ch]
                self.assertTrue(advance > 0 and contours and all(len(c) >= 6 for c in contours), f"{font_id} {ch}")
        with self.assertRaises(platefonts.LetterError):
            platefonts.api_glyphs("nope", False, nameplate.DEFAULT_FONT)


class NameplateDraftTest(unittest.TestCase):
    """What the page built, checked and written by the server."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="spooldog-np-draft-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        patch = mock.patch.object(nameplate, "_draft_dir", lambda: self.dir)
        patch.start()
        self.addCleanup(patch.stop)

    @staticmethod
    def _box(x, y, z0, z1):
        v = [(sx * x / 2, sy * y / 2, z) for z in (z0, z1) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7)]
        for i in range(4):
            j = (i + 1) % 4
            t += [(i, j, j + 4), (i, j + 4, i + 4)]
        return np.array(v, "<f4"), np.array(t, "<u4")

    def _pack(self, names=("Biscuit",), size=(40.0, 20.0), change=None, **header):
        items, raw = [], b""
        for name in names:
            bodies = {"plate": self._box(*size, 0, 2), "text": self._box(20, 8, 2, 3)}
            if change:
                change(bodies)
            items.append({"name": name, "plate_mm": 2.0, "outline_top_mm": 0.0, "bodies": [
                {"part": k, "corners": len(v), "triangles": len(t)} for k, (v, t) in bodies.items()]})
            raw += b"".join(v.tobytes() + t.tobytes() for v, t in bodies.values())
        head = json.dumps({"many": len(names) > 1, "colours": {"plate": "#112233", "text": "#FFEEDD"}, "items": items, **header}).encode()
        head += b" " * (-len(head) % 4)
        return len(head).to_bytes(4, "little") + head + raw

    def _model(self, key):
        with zipfile.ZipFile(nameplate.draft_path(key)) as zf:
            return zf.read("3D/3dmodel.model").decode(), {n: zf.read(n).decode() for n in zf.namelist()}

    def test_one_tag_becomes_a_two_colour_3mf_with_its_swap(self):
        status, out = nameplate.api_draft(self._pack())
        self.assertEqual(status, 200, out)
        model, files = self._model(out["key"])
        self.assertEqual((model.count("<object "), model.count("<triangle ")), (2, 24))
        self.assertIn('displaycolor="#112233FF"', model)
        self.assertIn('top_z="2.01"', files["Metadata/custom_gcode_per_layer.xml"])
        self.assertEqual(nameplate._swaps_in(nameplate.draft_path(out["key"])), [2.0])
        body, name = nameplate.draft_stl(out["key"], "Biscuit")
        self.assertEqual((name, int.from_bytes(body[80:84], "little"), len(body)), ("Biscuit.stl", 24, 84 + 24 * 50))
        self.assertGreater(len(nameplate.draft_mesh(out["key"])), 100)

    def test_no_swap_when_none_is_asked(self):
        _, out = nameplate.api_draft(self._pack(colour_change=False))
        self.assertNotIn("Metadata/custom_gcode_per_layer.xml", self._model(out["key"])[1])

    def test_many_names_are_laid_out_apart_on_the_plates_they_need(self):
        names = [f"Tag {i}" for i in range(30)] + ["Tag 1"]
        status, out = nameplate.api_draft(self._pack(names, size=(60.0, 40.0)))
        self.assertEqual((status, out["count"]), (200, 31), out)
        self.assertGreater(out["plates"], 1)
        model, files = self._model(out["key"])
        self.assertEqual(files["Metadata/custom_gcode_per_layer.xml"].count("<plate_info"), out["plates"])
        self.assertIn("Tag 1 (2)", model)
        at = [tuple(map(float, m.split()[9:11])) for m in re.findall(r'transform="([^"]+)"', model)]
        turned = [m.split()[0] == "0" for m in re.findall(r'transform="([^"]+)"', model)]
        boxes = [(x, y, 40 if t else 60, 60 if t else 40) for (x, y), t in zip(at, turned)]
        for i, (x, y, w, h) in enumerate(boxes):
            for a, b, c, d in boxes[i + 1:]:
                self.assertTrue(abs(x - a) >= (w + c) / 2 + 2.9 or abs(y - b) >= (h + d) / 2 + 2.9)

    def test_a_tag_bigger_than_the_bed_stops_a_batch(self):
        status, out = nameplate.api_draft(self._pack(["A", "B"], size=(900.0, 40.0)))
        self.assertEqual(status, 400, out)

    def test_what_is_not_a_sound_solid_is_refused(self):
        def swap(part, f):
            return lambda bodies: bodies.__setitem__(part, f(*bodies[part]))

        nan = lambda v, t: (np.where(np.arange(24).reshape(8, 3) == 4, np.float32("nan"), v).astype("<f4"), t)  # noqa: E731
        for label, change in (
            ("a hole", swap("plate", lambda v, t: (v, t[1:]))),
            ("inside out", swap("plate", lambda v, t: (v, t[:, ::-1].copy()))),
            ("one face turned", swap("text", lambda v, t: (v, np.vstack([t[:1, ::-1], t[1:]])))),
            ("no number", swap("plate", nan)),
            ("a corner that is not there", swap("plate", lambda v, t: (v, np.where(t == 7, 99, t).astype("<u4")))),
            ("far too big", swap("plate", lambda v, t: (v * 1000, t))),
            ("under the bed", swap("plate", lambda v, t: (v - np.float32(5), t))),
            ("no letters", lambda bodies: bodies.pop("text")),
        ):
            status, out = nameplate.api_draft(self._pack(change=change))
            self.assertEqual(status, 400, label)
            self.assertTrue(out["error"].endswith("."), out)
        good = self._pack()
        for data in (b"", good[:3], good[:-8], b"\xff\xff\xff\xff" + good[4:], good[:4] + b"[" + good[5:], self._pack(["x"] * 201)):
            self.assertEqual(nameplate.api_draft(data)[0], 400)
        for head in (b"[" * 9000, b'{"items":' + b"9" * 9000 + b"}", b'{"items":[{"plate_mm":2,"bodies":[]}]}',
                     b'{"items":[{"bodies":[{"part":"plate","corners":"lots","triangles":4}]}]}'):
            said = nameplate.api_draft(len(head).to_bytes(4, "little") + head)
            self.assertEqual(said, (400, {"error": "The nameplate could not be read. Reload the page and try again."}))
        self.assertEqual(os.listdir(self.dir), [])

    def test_a_name_with_marks_no_file_may_hold(self):
        for names in (["Bis\x0bcuit \ud83d"], ["Bis\x0bcuit \ud83d", "B"]):
            status, out = nameplate.api_draft(self._pack(names))
            self.assertEqual(status, 200, out)
            for name, text in self._model(out["key"])[1].items():
                if name.endswith((".model", "settings.config")) and text.startswith("<"):
                    ElementTree.fromstring(text.encode())
        self.assertIn('name="Biscuit"', self._model(out["key"])[0])

    def _library(self):
        root = tempfile.mkdtemp(prefix="spooldog-np-lib-")
        self.addCleanup(shutil.rmtree, root, True)
        patch = mock.patch.object(config, "ROOT", root)
        patch.start()
        self.addCleanup(patch.stop)
        return root, nameplate.api_draft(self._pack())[1]["key"]

    def test_two_people_save_the_same_name_at_once(self):
        root, key = self._library()
        with ThreadPoolExecutor(6) as pool:
            found = list(pool.map(lambda _: nameplate.api_save({"key": key, "name": "Same"}), range(6)))
        self.assertEqual({status for status, _ in found}, {200}, found)
        self.assertEqual(len({out["path"] for _, out in found}), 6)
        self.assertEqual(len(os.listdir(os.path.join(root, "Nameplates"))), 6)

    def test_a_save_that_cannot_be_done_says_why(self):
        root, key = self._library()
        with open(os.path.join(root, "Taken"), "w"):
            pass
        real = shutil.copyfile
        full = OSError(errno.ENOSPC, "No space left on device", root)

        def tidied(src, dst):
            os.remove(src)
            return real(src, dst)

        for label, body, copy, status, words in (
            ("a file in the way", {"folder": "Taken"}, real, 400, "There is a file called Taken"),
            ("too deep", {"folder": "/".join(["y" * 100] * 60)}, real, 400, "too long"),
            ("full", {}, mock.Mock(side_effect=full), 400, "The disk is full"),
            ("tidied away", {}, tidied, 404, "no longer on the server"),
        ):
            with mock.patch.object(shutil, "copyfile", copy):
                got, out = nameplate.api_save({"key": key, "name": "Tag", **body})
            self.assertEqual(got, status, label)
            self.assertIn(words, out["error"], label)
            self.assertNotIn(root, out["error"], label)
        self.assertEqual(sorted(n for _, dirs, files in os.walk(root) for n in dirs + files), ["Nameplates", "Taken"])

    @unittest.skipIf(os.geteuid() == 0, "root may write anywhere")
    def test_a_read_only_library_keeps_nothing(self):
        root, key = self._library()
        os.chmod(root, 0o555)
        self.addCleanup(os.chmod, root, 0o755)
        status, out = nameplate.api_save({"key": key, "name": "Tag"})
        self.assertEqual((status, out["error"]), (409, "read_only"))
        self.assertIn("read-only", out["message"])
        self.assertEqual(os.listdir(root), [])

    def test_only_the_newest_drafts_are_kept(self):
        for i in range(nameplate._MAX_DRAFTS + 3):
            self.assertEqual(nameplate.api_draft(self._pack([f"Tag {i}"]))[0], 200)
        self.assertEqual(len([n for n in os.listdir(self.dir) if n.endswith(".3mf")]), nameplate._MAX_DRAFTS)

    def test_a_logo_and_a_code_come_as_outlines(self):
        ring = '<svg xmlns="http://www.w3.org/2000/svg"><path fill-rule="evenodd" d="M0 0H20V20H0ZM5 5H15V15H5Z"/></svg>'
        status, out = nameplate.api_icon({"svg": ring})
        self.assertEqual((status, len(out["groups"]), len(out["groups"][0]["holes"])), (200, 1, 1))
        self.assertIn("no closed shapes", nameplate.api_icon({"svg": '<svg><path d="M 0 0 L 10 0"/></svg>'})[1]["error"])
        self.assertEqual(nameplate.api_icon({})[0], 400)
        status, out = nameplate.api_qr(" https://example.com ")
        self.assertEqual((status, len(out["grid"])), (200, len(out["grid"][0])))
        self.assertEqual(nameplate.api_qr("x" * 101)[0], 400)
        self.assertEqual(nameplate.api_qr("")[0], 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
