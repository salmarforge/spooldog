"""A folder's picture: the card shows the model filling the tile, not a slicer's picture of its whole bed with the
model as a speck in it. A throwaway library under a temp folder; no printer, no network."""
import base64
import hashlib
import io
import os
import shutil
import tempfile
import unittest
import zipfile

import numpy as np
from PIL import Image, ImageChops

_TMP = tempfile.mkdtemp(prefix="spooldog-covers-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent",
                  PRINTS_WARM="0")
os.makedirs(os.environ["PRINTS_ROOT"])
os.makedirs(os.environ["PRINTS_DATA"])

import library  # noqa: E402  (needs the temp folders above)
import media  # noqa: E402
import ownthumb  # noqa: E402

ROOT = library.ROOT
BED = (38, 42, 48)
OBJECT = (215, 218, 224)
DARK = (8, 8, 10)
WHITE = (250, 250, 250)


def tearDownModule():
    shutil.rmtree(_TMP, ignore_errors=True)


def plate(objects, side=320):
    """A slicer's picture of a whole bed: models drawn as squares on an empty frame."""
    im = Image.new("RGB", (side, side), BED)
    for left, top, size in objects:
        for y in range(top, top + size):
            for x in range(left, left + size):
                im.putpixel((x, y), OBJECT)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def transparent_plate(objects, side=320):
    """The same bed, but see-through where nothing is drawn: the models sit on it with nothing behind them."""
    im = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    for left, top, size, colour in objects:
        for y in range(top, top + size):
            for x in range(left, left + size):
                im.putpixel((x, y), colour + (255,))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def put(rel, data):
    full = os.path.join(ROOT, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(data)


def sliced_3mf(png):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("3D Model/model.model", "<model/>")
        z.writestr("Metadata/plate_1.png", png)
    return out.getvalue()


def sliced_gcode(png):
    b64 = base64.b64encode(png).decode()
    head = f"; thumbnail begin 320x320 {len(png)}\n" + "\n".join("; " + b64[i:i + 76] for i in range(0, len(b64), 76))
    return (head + "\n; thumbnail end\nG28\nG1 X10 Y10 E1\n").encode()


def biggest(image_path):
    """How big the biggest drawn thing in a thumbnail is, as a share of the tile. Where the picture is see-through
    its alpha says what is drawn; otherwise the colour its corners share is the empty bed."""
    with Image.open(image_path) as got:
        im = got.convert("RGBA")
    w, h = im.size
    alpha = im.getchannel("A")
    if alpha.getextrema()[0] < 255:
        mask = alpha.point(lambda v: 255 if v > 18 else 0)
    else:
        rgb = im.convert("RGB")
        corners = [rgb.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
        bg = max(set(corners), key=corners.count)
        mask = ImageChops.difference(rgb, Image.new("RGB", (w, h), bg)).convert("L").point(lambda v: 255 if v > 18 else 0)
    cell = 8
    gw, gh = w // cell, h // cell
    a = np.asarray(mask, dtype=bool)[:gh * cell, :gw * cell].reshape(gh, cell, gw, cell).any(axis=(1, 3))
    seen = np.zeros_like(a)
    best = 0
    for cy in range(gh):
        for cx in range(gw):
            if not a[cy, cx] or seen[cy, cx]:
                continue
            seen[cy, cx] = True
            stack, cells = [(cx, cy)], []
            while stack:
                x, y = stack.pop()
                cells.append((x, y))
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < gw and 0 <= ny < gh and a[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((nx, ny))
            xs = [c[0] for c in cells]
            ys = [c[1] for c in cells]
            best = max(best, max(max(xs) - min(xs) + 1, max(ys) - min(ys) + 1) * cell / min(w, h))
    return best


class CoverPicture(unittest.TestCase):
    SPECKS = [(60, 150, 22), (150, 150, 22), (240, 150, 22)]

    @classmethod
    def setUpClass(cls):
        put("Parts/Bracket/print/bracket.3mf", sliced_3mf(plate(cls.SPECKS)))
        put("Machine/loose.gcode", sliced_gcode(plate(cls.SPECKS)))
        put("Shelf/Full/mug.3mf", sliced_3mf(plate([(60, 60, 200)])))

    def test_a_category_cover_of_a_small_model_fills_the_tile(self):
        self.assertEqual(media.cover_for("Parts"), ["Parts/Bracket/print/bracket.3mf"])
        file_thumb = media.make_thumb("Parts/Bracket/print/bracket.3mf", 320)
        cover = media.make_thumb("Parts", 320)
        self.assertIsNotNone(file_thumb)
        self.assertIsNotNone(cover)
        self.assertLess(biggest(file_thumb), 0.15, "the file's own picture is what the slicer drew: a speck")
        self.assertGreater(biggest(cover), 0.5, "the folder's picture shows the model at the size of the tile")

    def test_a_cover_from_a_loose_sliced_file_fills_the_tile(self):
        cover = media.make_thumb("Machine", 320)
        self.assertIsNotNone(cover)
        self.assertGreater(biggest(cover), 0.5)

    def test_a_cover_that_is_already_big_enough_is_left_alone(self):
        file_thumb = media.make_thumb("Shelf/Full/mug.3mf", 320)
        cover = media.make_thumb("Shelf", 320)
        self.assertIsNotNone(cover)
        self.assertAlmostEqual(biggest(cover), biggest(file_thumb), delta=0.05)

    def test_a_dark_model_on_a_see_through_bed_is_cut_too(self):
        put("Clear/cone.3mf", sliced_3mf(transparent_plate([(140, 140, 40, DARK)])))
        file_thumb = media.make_thumb("Clear/cone.3mf", 320)
        cover = media.make_thumb("Clear", 320)
        self.assertIsNotNone(file_thumb)
        self.assertIsNotNone(cover)
        self.assertLess(biggest(file_thumb), 0.2, "the slicer's own picture still shows it small")
        self.assertGreater(biggest(cover), 0.5, "a near-black model on a see-through bed counts as drawn")

    def test_a_big_transparent_cover_is_left_alone(self):
        put("Wide/flask.3mf", sliced_3mf(transparent_plate([(60, 40, 240, DARK), (10, 292, 20, WHITE)])))
        file_thumb = media.make_thumb("Wide/flask.3mf", 320)
        cover = media.make_thumb("Wide", 320)
        self.assertIsNotNone(file_thumb)
        self.assertIsNotNone(cover)
        self.assertGreater(biggest(cover), 0.6, "the big model stays the cover's subject, not the small bright one")
        self.assertAlmostEqual(biggest(cover), biggest(file_thumb), delta=0.05)

    def test_a_cover_cached_before_the_cut_is_not_served(self):
        rel = "Old"
        put("Old/Bracket/bracket.3mf", sliced_3mf(plate(self.SPECKS)))
        file_thumb = media.make_thumb("Old/Bracket/bracket.3mf", 320)
        old_key = hashlib.sha1(f"{rel}|{library.version_of(rel)}|320|3{ownthumb.suffix(rel)}".encode()).hexdigest()
        old_path = os.path.join(media.CACHE, "thumbs", old_key[:2], old_key + ".webp")
        os.makedirs(os.path.dirname(old_path), exist_ok=True)
        shutil.copyfile(file_thumb, old_path)      # the speck cover, exactly as it sat in the cache before
        self.assertNotEqual(media.thumb_key(rel, 320), old_key, "a folder cover is keyed apart from a file's picture")
        self.assertNotEqual(media.thumb_key("Old/Bracket/bracket.3mf", 320), old_key, "a file's own key is unchanged")
        cover = media.make_thumb(rel, 320)
        self.assertNotEqual(cover, old_path, "the cached speck is not served for the folder")
        self.assertGreater(biggest(cover), 0.5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
