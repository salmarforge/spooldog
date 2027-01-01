"""The demo library, filled up: a long print log, many time-lapses, long names, many spools and a project
with several plates. Used by walk.mjs; made-up data only.

    PYTHONPATH=app/lib python3 tests/walk/make_walk_library.py <folder>      # writes <folder>/root and <folder>/data
"""
import io
import json
import os
import shutil
import sys
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "app"))
from demo_library import build, box, cylinder, stl_bytes, threemf_bytes  # noqa: E402

LONG = "Extra long name for a replacement bracket that holds the second shelf above the workbench"
UNBROKEN = "adjustable_cable_holder_version_7_final_final_with_longer_screw_posts_printed_flat"


def plated(path):
    """A slicer project with four plates, each with its own object."""
    parts = [(box(30, 30, 10, x=i * 300), 1 + i % 2) for i in range(4)]
    blob = io.BytesIO(threemf_bytes(parts, ["#C0392B", "#2C5FA8"]))
    plates = "".join(
        f'<plate><metadata key="plater_id" value="{i}"/><metadata key="plater_name" value="Plate {i}: {LONG[:40]}"/>'
        f"</plate>" for i in range(1, 5))
    sliced = "".join(
        f'<plate><metadata key="index" value="{i}"/><metadata key="prediction" value="{3600 * i}"/>'
        f'<metadata key="weight" value="{20 * i}"/></plate>' for i in range(1, 5))
    with zipfile.ZipFile(blob) as old, zipfile.ZipFile(path, "w") as z:
        for name in old.namelist():
            text = old.read(name)
            if name == "Metadata/model_settings.config":
                text = text.replace(b"</config>", plates.encode() + b"</config>")
            z.writestr(name, text)
        z.writestr("Metadata/slice_info.config", f"<config>{sliced}</config>")


def main(folder):
    root, data = build(folder)

    def put(rel, content):
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(content)

    def edit(name, change):
        p = os.path.join(data, name)
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        change(d)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(d, f)

    names = [f"{LONG} {i:02d}" for i in range(1, 7)] + [f"{UNBROKEN}_{i:02d}" for i in range(1, 7)]
    models = []
    for i, n in enumerate(names):
        rel = f"Workshop/{LONG}/source/{n}.stl"
        put(rel, stl_bytes(box(20 + i, 20, 5)))
        models.append(rel)
    for i in range(1, 61):
        rel = f"Workshop/Many Parts/source/part_{i:02d}.stl"
        put(rel, stl_bytes(cylinder(5 + i % 9, 4 + i % 7)))
        models.append(rel)
    os.makedirs(os.path.join(root, "Workshop/Plated Project/source"), exist_ok=True)
    plated(os.path.join(root, "Workshop/Plated Project/source/four_plates.3mf"))

    def queue(d):
        for i in range(150):
            path = models[i % len(models)]
            title = os.path.splitext(os.path.basename(path))[0]
            day = f"2026-{1 + i % 11:02d}-{1 + i % 27:02d}"
            status = "queued" if i < 14 else "printed"
            d["items"].append({
                "id": f"beef{i:04x}", "path": path, "title": title, "scale": 100.0, "copies": 1 + i % 3,
                "colours": [{"slot": 1, "hex": "#2F6B3A", "colour": "Forest", "finish": "", "brand": "Acme",
                             "material": "PETG"}],
                "note": LONG + ", with a brim" if i % 5 == 0 else "", "info": "", "status": status,
                "added": day + " 10:00", "by": "site", "estimate": {"grams": 12 + i, "minutes": 30 + i * 3},
                "history": [] if status == "queued" else [{"t": day + " 18:00", "status": "printed"}],
            })
    edit("queue.json", queue)

    def collections(d):
        d["collections"].append({"id": "d3m0long", "name": LONG, "items": models[:40]})
        for i in range(18):
            d["collections"].append({"id": f"d3m1{i:04x}", "name": f"Shelf {i + 1:02d}", "items": models[i:i + 3]})
    edit("collections.json", collections)

    colours = [("Moss", "#4d6b35"), ("Ocean", "#1c6ea4"), ("Plum", "#6b2d5c"), ("Sand", "#c9b27c")]
    with open(os.path.join(root, ".spooldog/Filaments.md"), "a", encoding="utf-8") as f:
        for i in range(44):
            c, h = colours[i % 4]
            f.write(f"| {c} {i + 1} | {h} | PLA | matte | Brightline Extra Long Maker Name | 1 kg | have | "
                    f"{'Second shelf, behind the others' if i % 3 == 0 else ''} | {100 + i * 18} | 240 | 2026-12-09 | | 22.00 / 1000 g |\n")

    laps = os.path.join(data, "timelapses")
    first = os.path.join(laps, "d3a00001")
    with open(os.path.join(first, "info.json"), encoding="utf-8") as f:
        info = json.load(f)
    for i in range(2, 26):
        tid = f"d3a{i:05x}"
        os.makedirs(os.path.join(laps, tid))
        shift = i * 90000
        frames = [t - shift for t in info["frames"][:4]]
        for old, new in zip(info["frames"], frames):
            shutil.copy(os.path.join(first, f"{old}.jpg"), os.path.join(laps, tid, f"{new}.jpg"))
        title = LONG if i % 4 == 0 else f"Part {i:02d}"
        with open(os.path.join(laps, tid, "info.json"), "w", encoding="utf-8") as f:
            json.dump(dict(info, id=tid, title=title, file=f"part_{i:02d}.gcode", queue_id="",
                           start=frames[0], end=frames[-1], seen=frames[-1], frames=frames), f)
    print(json.dumps({"root": root, "data": data, "camera": os.path.join(first, f"{info['frames'][-1]}.jpg")}))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
