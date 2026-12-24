"""Time-lapses with a stub camera and a clock that runs as fast as the test likes."""
import io
import os
import sys
import tempfile
import time
import zipfile

tmp = tempfile.mkdtemp()
os.environ.update(PRINTS_ROOT=os.path.join(tmp, "root"), PRINTS_DATA=os.path.join(tmp, "data"),
                  PRINTS_CACHE=os.path.join(tmp, "cache"), PRINTS_PRINTER_URL="")
os.makedirs(os.environ["PRINTS_ROOT"])
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "app"), os.path.join(HERE, "..", "app", "lib")]

from PIL import Image  # noqa: E402

import backup  # noqa: E402
import timelapse  # noqa: E402

checks = 0


def check(cond, what):
    global checks
    checks += 1
    if not cond:
        raise SystemExit("FAILED: " + what)


def jpeg(w=1920, h=1080, shade=0):
    out = io.BytesIO()
    Image.new("RGB", (w, h), (90, shade * 37 % 256, 60)).save(out, "JPEG")
    return out.getvalue()


class World:
    def __init__(self, data):
        self.now, self.shots, self.broken, self.data = 1_800_000_000.0, 0, False, data
        self.t0 = self.now
        self.rec = self.restart()

    def camera(self):
        self.shots += 1
        if self.broken:
            raise OSError("no camera")
        return jpeg(shade=self.shots)

    def restart(self):
        self.rec = timelapse.Recorder(self.data, camera=self.camera, clock=lambda: self.now)
        return self.rec

    def run(self, minutes, state="printing", file="box.gcode", step=5):
        for _ in range(int(minutes * 60 / step)):
            self.now += step
            self.rec.observe({"state": state, "file": file, "total_duration": self.now - self.t0},
                             lambda f: {"id": "0000000a", "title": "Box"})

    def end(self, state="complete"):
        self.now += 5
        self.rec.observe({"state": state, "file": "box.gcode"})

    def next(self, gap=3600):
        self.now += gap
        self.t0 = self.now


# a short print
w = World(os.path.join(tmp, "a"))
w.run(10)
check(w.rec.all()[0]["end"] is None and w.rec.listing()["items"][0]["recording"], "running print is listed")
w.run(5, "paused")
check(w.shots == 10, f"a pause adds no picture ({w.shots})")
w.end()
r = w.rec.all()[0]
check(len(r["frames"]) == 11 and r["end"] and r["title"] == "Box" and r["queue_id"] == "0000000a", f"short print {r}")
check(w.rec.view(r)["ended"] == time.strftime("%Y-%m-%d %H:%M", time.localtime(r["end"])), "end time as History writes it")
with Image.open(w.rec.frame_path(r["id"], r["frames"][-1])) as im:
    check(max(im.size) == 960, f"picture made smaller {im.size}")

# a very long print
w = World(os.path.join(tmp, "b"))
for hours in (3, 5, 9, 30):
    w.run(hours * 60, step=20)
    n = len(w.rec.all()[0]["frames"])
    check(n < 240, f"never 240 pictures ({n})")
w.end()
r = w.rec.all()[0]
check(120 <= len(r["frames"]) <= 240 and r["every"] == 960, f"long print: {len(r['frames'])}, every {r['every']}")
check(r["frames"][-1] == int(w.now), "the last picture is kept")
files = {f for f in os.listdir(os.path.join(w.rec.folder, r["id"])) if f.endswith(".jpg")}
check(files == {f"{t}.jpg" for t in r["frames"]}, "dropped pictures are removed from disk")

# a restart in the middle
w = World(os.path.join(tmp, "c"))
w.run(10)
w.restart()
w.run(10)
w.end()
check(len(w.rec.all()) == 1 and len(w.rec.all()[0]["frames"]) == 21, f"goes on after a restart {w.rec.all()}")
w.next()
w.run(5)
w.restart()
w.next()
w.run(5)
check(len(w.rec.all()) == 3, "the same file printed later is a new time-lapse")
check([r["end"] is None for r in w.rec.all()] == [True, False, False], "the one left open is closed")
w.restart()
w.end("standby")
check(all(r["end"] for r in w.rec.all()), "a print that ended while the site was off is closed")

# no camera
w = World(os.path.join(tmp, "d"))
w.broken = True
said = []
timelapse.log = lambda *a: said.append(a)
w.run(30)
w.end()
check(w.rec.all() == [] and not os.path.exists(w.rec.folder), "no camera: nothing stored")
check(len(said) == 1 and w.shots == 30, f"one line in the log ({len(said)}), one try a minute ({w.shots})")

# off, clearing old ones, keep
w = World(os.path.join(tmp, "e"))
w.rec.set_setup({"on": False})
w.run(3)
check(w.shots == 0, "switched off")
w.rec.set_setup({"on": True, "keep": 2})
for i in range(5):
    w.run(2)
    w.end()
    if i == 0:
        first = w.rec.all()[0]["id"]
        w.rec.set_keep(first, True)
    w.next()
ids = [r["id"] for r in w.rec.all()]
check(len(ids) == 3 and ids[-1] == first, f"two newest and the kept one stay {ids}")
check(w.rec.listing()["bytes"] > 0, "space used")

# one that broke off: the printer comes back much later, idle or on the same file again
w = World(os.path.join(tmp, "broke"))
w.run(10)
last = w.rec.all()[0]["frames"]
w.next()
w.end("standby")
r = w.rec.all()[0]
check(r["frames"] == last and r["end"] == last[-1], f"closed where it broke off {r}")
w.next()
w.run(10)
w.next()
w.run(10)
check(len(w.rec.all()) == 3, f"the next print of the same file is its own {len(w.rec.all())}")
w.now += 3600
w.run(5)
check(len(w.rec.all()) == 3, "the same print, out of reach for an hour, goes on")

# saving as a file, as the helper process does it
r = w.rec.all()[0]
out = os.path.join(tmp, "out.webp")
timelapse.encode([w.rec.frame_path(r["id"], t) for t in r["frames"]], out)
with Image.open(out) as im:
    check(im.size == (960, 540) and im.n_frames == len(r["frames"]), f"animated WebP {im.size}, {im.n_frames} frames")

# the backup leaves them out unless ticked
d = os.path.join(os.environ["PRINTS_DATA"], "timelapses", "0123abcd")
os.makedirs(d)
for name, body in (("info.json", b"{}"), ("1.jpg", jpeg(32, 24))):
    with open(os.path.join(d, name), "wb") as f:
        f.write(body)


def packed():
    name = backup.create("manual")["name"]
    with zipfile.ZipFile(os.path.join(backup.BACKUP_DIR, name)) as z:
        return [n for n in z.namelist() if "timelapses/" in n]


check(packed() == [], "left out of the backup")
backup.set_schedule({"timelapses": True, "pictures": False})
check(len(packed()) == 2, "in the backup when ticked, also without print photos")

# the helper process
import config  # noqa: E402
timelapse.CACHE = config.CACHE
path = timelapse.export(r["id"], w.rec)
check(os.path.getsize(path) > 0 and timelapse.export(r["id"], w.rec) == path, "made in the helper, then reused")

print(f"{checks} checks passed")
