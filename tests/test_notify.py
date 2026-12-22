"""Print messages: a stub printer and clock, and a real little web server that receives them."""
import contextlib
import http.server
import io
import json
import os
import stat
import sys
import tempfile
import threading
import zipfile

tmp = tempfile.mkdtemp()
os.environ.update(PRINTS_ROOT=os.path.join(tmp, "root"), PRINTS_DATA=os.path.join(tmp, "data"),
                  PRINTS_CACHE=os.path.join(tmp, "cache"), PRINTS_PRINTER_URL="")
os.makedirs(os.environ["PRINTS_ROOT"])
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "app"), os.path.join(HERE, "..", "app", "lib")]

from PIL import Image  # noqa: E402

import backup  # noqa: E402
import notify  # noqa: E402
from config import ValidationError  # noqa: E402

checks = 0


def check(cond, what):
    global checks
    checks += 1
    if not cond:
        raise SystemExit("FAILED: " + what)


got, answers = [], []


class Hook(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        got.append((self.path, self.headers["Content-Type"], self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(answers.pop(0) if answers else 204)
        self.send_header("Location", "/elsewhere")
        self.end_headers()

    def log_message(self, *a):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), Hook)
threading.Thread(target=srv.serve_forever, daemon=True).start()
SECRET = "very-secret-part"
URL = f"http://127.0.0.1:{srv.server_port}/hook/{SECRET}"
pic = io.BytesIO()
Image.new("RGB", (1920, 1080), (90, 60, 30)).save(pic, "JPEG")


class World:
    """A printer that does what the test says; run() is a stretch of it, one look every five seconds."""
    def __init__(self, on=True):
        self.data = tempfile.mkdtemp()
        self.now, self.took, self.history, self.slept, self.cam = 1_800_000_000.0, 0, [], [], True
        self.restart()
        if on:
            self.w.set({"url": URL})

    def restart(self):
        self.w = notify.Watch(self.data, self.camera, lambda: self.history, lambda: self.now, self.slept.append)

    def camera(self):
        if not self.cam:
            raise OSError("no camera")
        return pic.getvalue()

    def look(self, state, file="gear_box.gcode", **kw):
        st = {"state": state, "file": file, "print_duration": self.took, "total_duration": self.took,
              "progress": min(1, self.took / 7200), "filament_mm": self.took * 2, "layer": 12, "layers": 40, "why": []}
        self.w.observe(dict(st, **kw), lambda f: {"title": "Gear box", "estimate": {"grams": 38}} if f == "gear_box.gcode" else None)

    def run(self, state="printing", secs=60, **kw):
        for _ in range(int(secs / 5)):
            self.now += 5
            self.took += 5 if state == "printing" else 0
            self.look(state, **kw)

    def sent(self):
        self.w.queue.join()
        out = [json.loads(b) for _, _, b in got]
        got.clear()
        return out


# finish, pause and failure: one message each
w = World()
w.run(secs=7200)
check(w.sent() == [], "nothing while it prints")
w.run("complete", 600)
m = w.sent()
check(len(m) == 1 and m[0]["event"] == "finished", "a finish sends once")
check(m[0]["text"] == "Gear box is finished\n2 h 0 min · 38 g" and m[0]["grams"] == 38 and m[0]["seconds"] == 7200, "model, time and grams")
import base64  # noqa: E402
with Image.open(io.BytesIO(base64.b64decode(m[0]["photo_base64"]))) as im:
    check(im.format == "JPEG" and max(im.size) == 960, "with the camera photo, made small")
w.restart()
w.run("complete", 60)
check(w.sent() == [], "not again after a restart")

w.took = 0
w.run(secs=1800)
w.run("paused", 600, why=["Filament ran out"])
m = w.sent()
check([x["event"] for x in m] == ["paused"], "a pause sends once")
check(m[0]["text"] == "Gear box is paused\n30 min · about 11 g · layer 12 of 40\nThe printer says: Filament ran out", "with the reason: " + m[0]["text"])
w.restart()
w.run("paused", 60)
w.run(secs=10)
w.run("paused", 30)
check(w.sent() == [], "one pause, also over a restart and a try to go on that stops at once")
w.run(secs=60)
w.run("paused", 30)
check([x["event"] for x in w.sent()] == ["paused"], "a later pause is a new one")
w.run("error", 600, why=["Nozzle not heating"])
m = w.sent()
check([x["event"] for x in m] == ["failed"] and "stopped with an error" in m[0]["text"], "a failure sends once")

# stopped by a person, ended while the site was away, gone to standby
w.took = 0
w.run(secs=600)
w.run("cancelled", 60)
check(w.sent() == [], "a print stopped by hand sends nothing")
w.took = 0
w.run(secs=600)
w.restart()
w.run("complete", 60)
check([x["event"] for x in w.sent()] == ["finished"], "finished while the site was away: still once")
for status, want in (("completed", ["finished"]), ("cancelled", []), ("klippy_shutdown", ["failed"]), (None, [])):
    w.took = 0
    w.run(secs=600)
    w.history = [{"filename": "gear_box.gcode", "status": status, "start_time": w.now - 600, "end_time": w.now,
                  "print_duration": 590, "metadata": {"filament_weight_total": 21.4}}] if status else []
    w.run("standby", 60, file="")
    m = w.sent()
    check([x["event"] for x in m] == want, f"standby, the printer's list says {status}")
    check(status != "completed" or m[0]["grams"] == 21.4, "the printer's own weight wins")
w.history = []

# prints started before it was switched on
w = World(on=False)
w.run(secs=600)
w.w.set({"url": URL})
w.run(secs=60)
w.restart()
w.run(secs=60)
w.run("paused", 60)
w.run("complete", 60)
check(w.sent() == [], "nothing for a print that ran when it was switched on")
w.took = 0
w.run(secs=60)
w.run("complete", 30)
check(len(w.sent()) == 1, "the next one does send")
w = World(on=False)
w.took = 900
w.w.set({"url": URL})
w.run(secs=60, print_duration=0, total_duration=0)
w.run("complete", 30, print_duration=0, total_duration=0)
check(w.sent() == [], "nor when the site first sees it after that, at a printer that does not tell the time")

# a try that did not arrive is tried again, one that may have arrived is not
w = World()
w.cam = False
answers[:] = [429]
w.run(secs=600)
w.run("complete", 30)
m = w.sent()
check(len(m) == 2 and 30 in w.slept and m[0]["photo_base64"] is None and w.w.last["ok"], "told to wait: once more, also without a photo")
for code in (500, 302):
    answers[:] = [code]
    w.took = 0
    w.run(secs=600)
    w.run("complete", 30)
    check(len(w.sent()) == 1 and w.w.last["ok"] is False, f"{code}: no second try, no following")

# the address is a secret
said = io.StringIO()
notify.log = lambda text: print(text)
with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
    for u in (URL, f"http://127.0.0.1:1/{SECRET}", f"http://nowhere.invalid/{SECRET}"):
        answers[:] = [404]
        w.w.set({"url": u})
        w.took = 0
        w.run(secs=60)
        w.run("complete", 30)
        w.w.queue.join()
        r = w.w.test({"url": u})
        check(SECRET not in json.dumps([r, w.w.public()]), "never shown back")
        check(u == URL or not r["ok"], "a test that fails says so")
    for bad in ("ftp://x/y", "hooks", "https://", f"https://a:{SECRET}@b/c", "https://x/a b", "http://x:port/", 5, None):
        try:
            w.w.set({"url": bad})
            check(False, f"taken: {bad}")
        except ValidationError as e:
            check(SECRET not in str(e), "a refused address is not repeated")
check(said.getvalue() and SECRET not in said.getvalue(), "in the log, without the address")
check(stat.S_IMODE(os.stat(w.w.file).st_mode) == 0o600, "readable by the site only")
got.clear()
notify.WATCH.set({"url": URL})
backup.create("manual")
with zipfile.ZipFile(os.path.join(backup.BACKUP_DIR, sorted(os.listdir(backup.BACKUP_DIR))[-1])) as z:
    check(not any("notify" in n or SECRET.encode() in z.read(n) for n in z.namelist()), "in no backup")
w.w.set({"url": ""})
with open(w.w.file) as f:
    check(SECRET not in f.read() and w.w.public()["on"] is False, "switched off: forgotten")
w.took = 0
w.run(secs=60)
w.run("complete", 30)
check(w.sent() == [], "off: nothing sent")

# Discord
calls = []
notify._post = lambda *a: calls.append(a)
D = "https://discord.com/api/webhooks/1/x"
notify.send(D, {"text": "gear_box *v2* is finished\n5 min"}, b"\xff\xd8picture")
url, body, ctype = calls[0]
edge = ctype.split("boundary=")[1].encode()
parts = body.split(b"--" + edge)
payload = json.loads(parts[1].split(b"\r\n\r\n", 1)[1])
check(payload["content"] == "**gear\\_box \\*v2\\* is finished**\n5 min" and payload["allowed_mentions"] == {"parse": []}, "Discord text")
check(len(parts) == 4 and parts[2].endswith(b"\r\n\r\n\xff\xd8picture\r\n") and parts[3] == b"--\r\n", "Discord photo")
notify.send(D, {"text": "a\nb"}, None)
check(calls[1][2] == "application/json", "Discord without a photo")

print(f"{checks} checks passed")
