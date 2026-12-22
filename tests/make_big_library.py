#!/usr/bin/env python3
"""Build a big made-up library for measuring: <folder>/root holds tiny real STL and 3MF files in a few
hundred folders, some packs of 200 files, some folders with 2,000 files, and some long accented names;
<folder>/data holds matching tags on a third of the files, 50 collections and a queue of 500 printed jobs.
Names are generic and made up. Quick to make and small on disk.

Not part of the normal test run; measure_big.py drives it, or run it on its own:

    python3 tests/make_big_library.py <folder> --files 5000|20000 [--seed N]
"""
import argparse
import datetime as dt
import io
import json
import os
import random
import struct
import sys
import zipfile

CATS = ["Workshop", "Garden", "Kitchen", "Office", "Toys", "Garage"]
ADJ = ["quick", "simple", "sturdy", "light", "deep", "wide", "tall", "small", "flexible", "smooth",
       "rough", "curved", "flat", "tilted", "double", "triple", "mini", "soft", "hard", "round"]
NOUN = ["gear", "bracket", "stand", "holder", "clamp", "hook", "tray", "lid", "case", "box", "wheel",
        "pin", "arm", "base", "clip", "dial", "funnel", "vase", "pan", "ring", "shelf", "rack", "bin",
        "cap", "plug", "spacer", "washer", "lever", "knob", "guide"]
COMBO_WORDS = ["gear", "bracket", "stand", "holder", "clamp", "hook", "tray"]
ACCENT_WORDS = ["Ánálisis", "Corazón", "Ëxtrüder", "Ñüvel", "Möünt", "Crösshair", "Bättery",
                "Ångulär", "Törqiise", "Déco", "Grün-dïe", "Wëllenschlïcht"]
TAGS = ["flexible", "outdoor", "kitchen", "gift", "prototype", "spare", "kids", "workshop",
        "draft", "accent", "heavy", "light"]

_STL = None
_3MF = None


def tiny_stl():
    """One triangle, 134 bytes: a real binary STL a mesh reader can open."""
    global _STL
    if _STL is None:
        header = b"tiny made-up stl for measuring".ljust(80, b"\0")[:80]
        tri = struct.pack("<12fH", 0.0, 0.0, 1.0,
                          0.0, 0.0, 0.0, 10.0, 0.0, 0.0, 0.0, 10.0, 0.0, 0)
        _STL = header + struct.pack("<I", 1) + tri
    return _STL


def tiny_3mf():
    """A real 3MF (a zip with one tetrahedron): small, and its table of contents reads."""
    global _3MF
    if _3MF is None:
        types = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                 '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
                 '  <Default Extension="model" '
                 'ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
                 "</Types>")
        model = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                 '<model unit="millimeter" xml:lang="en-US" '
                 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
                 '  <resources>\n'
                 '    <object id="1" type="model" name="tiny">\n'
                 "      <mesh>\n        <vertices>\n"
                 '          <vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/>'
                 '<vertex x="0" y="10" z="0"/><vertex x="0" y="0" z="10"/>\n'
                 "        </vertices>\n        <triangles>\n"
                 '          <triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="1" v3="3"/>'
                 '<triangle v1="0" v2="3" v3="2"/><triangle v1="1" v2="2" v3="3"/>\n'
                 "        </triangles>\n      </mesh>\n    </object>\n  </resources>\n"
                 "  <build><item objectid=\"1\"/></build>\n</model>")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", types)
            z.writestr("3D/3dmodel.model", model)
        _3MF = buf.getvalue()
    return _3MF


def _write_model(folder, stem, rng):
    """One model file: 3MF now and then, else the tiny STL. Returns the relative library path."""
    ext = ".3mf" if rng.random() < 0.3 else ".stl"
    name = stem + ext
    with open(os.path.join(folder, name), "wb") as f:
        f.write(tiny_3mf() if ext == ".3mf" else tiny_stl())
    return name


def _long_accented(i):
    parts = [ACCENT_WORDS[i % len(ACCENT_WORDS)], ACCENT_WORDS[(i + 5) % len(ACCENT_WORDS)],
             "für-die-Werkstatt", "Prototyp-Ëxtrüder", "Ångulär-Ñüvel", "Crösshair-Déco"]
    name = "-".join(parts) + f"-{i:04d}"
    while len(name.encode("utf-8")) > 190:
        parts.pop(len(parts) // 2)
        name = "-".join(parts) + f"-{i:04d}"
    return name


def build(folder, n, seed=7):
    """Write the library and its data under <folder>; returns what was made."""
    rng = random.Random(seed)
    root = os.path.join(folder, "root")
    data = os.path.join(folder, "data")
    os.makedirs(root, exist_ok=True)
    os.makedirs(data, exist_ok=True)

    n_big = max(1, n // 5000)                     # folders holding 2,000 files each
    n_packs = max(4, n // 800)                    # packs of 200 files each
    n_combo = max(30, n // 100)                   # files whose name carries the search words
    n_long = 12
    big_files = 2000 * n_big
    pack_files = 200 * n_packs
    rest = n - big_files - pack_files - n_combo - n_long
    n_proj = max(20, rest // 17)

    big_folders = []
    used = set()

    def stem():
        while True:
            s = f"{rng.choice(ADJ)}-{rng.choice(NOUN)}-{len(used):05d}"
            if s not in used:
                used.add(s)
                return s

    # the folders with 2,000 files each
    for i in range(n_big):
        rel = f"{CATS[i % len(CATS)]}/Bulk {chr(65 + i)}"
        big_folders.append(rel)
        full = os.path.join(root, rel.replace("/", os.sep))
        os.makedirs(full, exist_ok=True)
        for _ in range(2000):
            _write_model(full, stem(), rng)

    # packs of 200 files: five subfolders of 40 inside one zip
    for i in range(n_packs):
        cat = CATS[i % len(CATS)]
        pdir = os.path.join(root, cat, "Boxed sets")
        os.makedirs(pdir, exist_ok=True)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for s in range(5):
                for k in range(40):
                    z.writestr(f"set-{s + 1}/{stem()}.stl", tiny_stl())
        with open(os.path.join(pdir, f"Box {i:02d}.zip"), "wb") as f:
            f.write(buf.getvalue())

    # project folders: <Category>/<Project>/source/<file>
    per_proj = [-(-rest // n_proj)] * n_proj      # as even as possible
    spots = []
    for j in range(n_proj):
        cat = CATS[j % len(CATS)]
        pname = f"{rng.choice(ADJ).capitalize()} {rng.choice(NOUN).capitalize()} {j:03d}"
        pdir = os.path.join(root, cat, pname, "source")
        os.makedirs(pdir, exist_ok=True)
        spots.append(pdir)
        for _ in range(per_proj[j]):
            _write_model(pdir, stem(), rng)

    # the search-word files and the long accented ones, spread over the project folders
    for i in range(n_combo):
        _write_model(spots[i % len(spots)], f"gear-bracket-stand-{i:04d}", rng)
    for i in range(n_long):
        _write_model(spots[(i * 7) % len(spots)], _long_accented(i), rng)

    # every model path on disk, for tags, collections and the queue
    on_disk = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            if fn.lower().endswith((".stl", ".3mf")):
                rel = os.path.relpath(os.path.join(dirpath, fn), root).replace(os.sep, "/")
                on_disk.append(rel)

    # tags on a third of them
    tagged = rng.sample(on_disk, len(on_disk) // 3)
    tag_map = {p: rng.sample(TAGS, rng.randint(1, 3)) for p in tagged}
    with open(os.path.join(data, "tags.json"), "w", encoding="utf-8") as f:
        json.dump({"version": 1, "paths": tag_map, "orphaned": []}, f, ensure_ascii=False)

    # 50 collections (plus the site's own empty Favourites)
    cols = [{"id": "fav", "name": "Favourites", "items": []}]
    for i in range(50):
        cols.append({"id": f"{i + 1:08x}", "name": f"Set {rng.choice(NOUN).capitalize()} {i:02d}",
                     "items": rng.sample(on_disk, rng.randint(10, 40))})
    with open(os.path.join(data, "collections.json"), "w", encoding="utf-8") as f:
        json.dump({"version": 1, "collections": cols}, f, ensure_ascii=False)

    # a queue of 500 printed jobs, spread over the last two months
    now = dt.datetime.now()
    items = []
    for i, path in enumerate(rng.sample(on_disk, 500)):
        added = now - dt.timedelta(days=rng.randint(61, 120), minutes=rng.randint(0, 1439))
        done = added + dt.timedelta(days=rng.randint(1, 30), minutes=rng.randint(0, 1439))
        done = min(done, now - dt.timedelta(hours=1))
        t_added = added.strftime("%Y-%m-%d %H:%M")
        t_done = done.strftime("%Y-%m-%d %H:%M")
        items.append({
            "id": f"{i + 1:08x}", "path": path, "title": os.path.splitext(os.path.basename(path))[0],
            "scale": 100.0, "copies": 1, "copies_done": 1, "colours": [], "note": "", "info": "",
            "status": "printed", "added": t_added, "by": "site", "list": "main",
            "history": [{"t": t_added, "status": "queued"}, {"t": t_done, "status": "printed"}],
            "log": [{"t": t_done, "outcome": "printed", "minutes": rng.randint(15, 720),
                     "grams": rng.randint(4, 300)}],
        })
    with open(os.path.join(data, "queue.json"), "w", encoding="utf-8") as f:
        json.dump({"version": 2, "lists": [{"id": "main", "name": "Queue", "due": None}], "items": items},
                  f, ensure_ascii=False)

    folders = sum(len(d) for _r, d, _f in os.walk(root))
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in filenames:
            total += os.path.getsize(os.path.join(dirpath, fn))
    return {"files": n, "on_disk": len(on_disk), "pack_files": pack_files, "folders": folders,
            "bytes": total, "big_folder": big_folders[0], "tagged": len(tag_map),
            "collections": len(cols), "queue": len(items)}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", help="where root/ and data/ are made")
    ap.add_argument("--files", type=int, choices=(5000, 20000), required=True)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    stats = build(a.folder, a.files, a.seed)
    print(f"made {stats['files']} model files ({stats['on_disk']} on disk, {stats['pack_files']} in packs), "
          f"{stats['folders']} folders, {stats['bytes'] / 1e6:.1f} MB")
    print(f"tags on {stats['tagged']}, collections {stats['collections']}, queue {stats['queue']}, "
          f"big folder: {stats['big_folder']}")


if __name__ == "__main__":
    sys.exit(main())