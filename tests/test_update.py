"""Updating in place from 1.5.0: this server, started on the data folder 1.5.0 wrote, has everything in it.

fixtures/update-1.5.0 is that data folder, filled through 1.5.0's own pages and API on the demo library. The library
itself is rebuilt here from library.txt with tiny stand-in files. No printer."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
import urllib.request
import zipfile

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "..", "app")
FIXTURE = os.path.join(HERE, "fixtures", "update-1.5.0")
TOKEN = "sp_update-test"        # the fixture's agent has this token, hashed as 1.5.0 hashed it

STL = "solid t\n" + "".join(
    "facet normal 0 0 0\nouter loop\n" + "".join(f"vertex {v}\n" for v in f) + "endloop\nendfacet\n"
    for f in (("0 0 0", "0 9 0", "9 0 0"), ("0 0 0", "9 0 0", "0 0 9"),
              ("0 0 0", "0 0 9", "0 9 0"), ("9 0 0", "0 9 0", "0 0 9"))) + "endsolid t\n"


def build_library(root):
    with open(os.path.join(FIXTURE, "library.txt"), encoding="utf-8") as f:
        names = f.read().splitlines()
    for name in names:
        path = os.path.join(root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ext = os.path.splitext(name)[1].lower()
        if ext == ".zip":
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("part_a.stl", STL)
                z.writestr("part_b.stl", STL)
        elif ext in (".jpg", ".png"):
            Image.new("RGB", (32, 24), "teal").save(path)
        else:
            with open(path, "w", encoding="utf-8") as f:
                f.write(STL)
    os.makedirs(os.path.join(root, ".spooldog"))
    shutil.copy(os.path.join(FIXTURE, "Filaments.md"), os.path.join(root, ".spooldog"))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def tree(top):
    out = {}
    for base, _dirs, files in os.walk(top):
        for name in files:
            with open(os.path.join(base, name), "rb") as f:
                out[os.path.relpath(os.path.join(base, name), top)] = f.read()
    if "queue.json" in out:     # "v" is the model file's own stamp, and the library here is made of new files
        out["queue.json"] = re.sub(rb'"v": "\d+-\d+"', b'"v": ""', out["queue.json"])
    return out


class Update(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root, self.data = os.path.join(self.tmp, "root"), os.path.join(self.tmp, "data")
        shutil.copytree(os.path.join(FIXTURE, "data"), self.data)
        build_library(self.root)
        self.proc = None
        self.addCleanup(self.stop)

    def start(self):
        port = free_port()
        self.base = f"http://127.0.0.1:{port}"
        env = dict({k: v for k, v in os.environ.items() if not k.startswith(("PRINTS_", "SPOOLDOG_"))},
                   PRINTS_ROOT=self.root, PRINTS_DATA=self.data, PRINTS_CACHE=os.path.join(self.tmp, "cache"),
                   PRINTS_PORT=str(port), PRINTS_WISH_PORT="0", PRINTS_SEND="0", PRINTS_WARM="0",
                   PRINTS_FILAMENTS=".spooldog/Filaments.md")
        self.log = open(os.path.join(self.tmp, "server.log"), "w+", encoding="utf-8")
        self.proc = subprocess.Popen([sys.executable, "-s", "server.py"], cwd=APP, env=env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(300):
            try:
                if self.get("/api/library/grid")["items"]:
                    return
            except OSError:
                pass
            time.sleep(0.1)
        self.log.seek(0)
        self.fail("the server did not come up:\n" + self.log.read())

    def stop(self):
        """Stop the server and return what it logged."""
        if not self.proc:
            return ""
        self.proc.terminate()
        self.proc.wait(30)
        self.proc = None
        self.log.seek(0)
        text = self.log.read()
        self.log.close()
        return text

    def call(self, path, body=None, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(self.base + path, None if body is None else json.dumps(body).encode(), headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if "json" in r.headers.get("Content-Type", "") else raw

    get = call

    def everything_is_there(self):
        queue = self.get("/api/queue")
        items = {i["id"]: i for i in queue["items"]}
        self.assertEqual([x["name"] for x in queue["lists"]], ["Queue", "Gifts"])
        self.assertEqual(len(items), 10)
        drill = items["2abf0a0c"]
        self.assertEqual((drill["note"], drill["copies"], drill["copies_done"], drill["priority"], len(drill["log"])),
                         ("Leave a gap for the big bits", 3, 1, "high", 2))
        self.assertEqual((items["d3e00007"]["note"], queue["items"][0]["id"]), ("Roof first, then the tray", "d3e00007"))
        self.assertEqual((items["1a0b61cc"]["title"], items["1a0b61cc"]["list"]), ("Egg cups for brunch", "a75f1112"))
        self.assertEqual(items["ef4a0167"]["outcome"], "failed")
        photo = next(e["photo"] for e in drill["log"] if e.get("photo"))
        self.assertTrue(self.get("/photo/" + photo).startswith(b"\xff\xd8"))

        cols = {c["name"]: c for c in self.get("/api/collections")["collections"]}
        self.assertEqual(set(cols), {"Favourites", "Gift ideas", "To paint", "Under To paint", "All dragons"})
        self.assertEqual(cols["Under To paint"]["parent"], cols["To paint"]["id"])
        self.assertEqual({t["tag"] for t in self.get("/api/tags")["tags"]}, {"gift", "painted"})
        self.assertEqual(self.get("/api/hidden")["paths"], ["Kitchen/Napkin Rings"])
        self.assertIn("Bench Models", json.dumps(self.get("/api/credits")))
        self.assertIn("Brunch table", json.dumps(self.get("/api/catalogs")))
        self.assertEqual([r["words"] for r in self.get("/api/filing/learned")["rules"]], [["gizmo"]])
        refs = self.get("/api/refs?path=" + urllib.parse.quote("Kitchen/Egg Cup/source/egg_cup.stl"))
        self.assertEqual([r["name"] for r in refs["items"]], ["ref.jpg"])
        self.assertEqual([p["id"] for p in self.get("/api/proposals")["proposals"]], ["f8ea6463"])
        self.assertIn("My strong parts", [p["name"] for p in self.get("/api/presets")["presets"]])
        spools = {s["colour"]: s for s in self.get("/api/filaments")["filaments"]}
        self.assertEqual(spools["Deep plum"]["left_g"], 640)
        self.assertEqual([b["name"] for b in self.get("/api/backup")["backups"]],
                         ["spooldog-backup-20261223-024552.zip"])
        tools = self.call("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": "get_queue", "arguments": {}}}, TOKEN)
        self.assertFalse(tools["result"].get("isError"))

    def test_update_from_1_5_0(self):
        before = tree(self.data), tree(self.root)
        for _ in range(2):          # the update, then a second start
            self.start()
            self.everything_is_there()
            log = self.stop()
            self.assertNotRegex(log, r"Traceback|ERROR")
            self.assertEqual((tree(self.data), tree(self.root)), before)      # starting rewrites nothing

        self.start()
        self.call("/api/queue/2abf0a0c", {"note": "changed after the update"})
        self.stop()
        self.start()
        items = {i["id"]: i for i in self.get("/api/queue")["items"]}
        self.assertEqual(items["2abf0a0c"]["note"], "changed after the update")

        # a backup made by 1.5.0 still restores
        name = "spooldog-backup-20261223-024552.zip"
        self.assertTrue(self.call("/api/backup/restore", {"name": name})["ok"])
        items = {i["id"]: i for i in self.get("/api/queue")["items"]}
        self.assertEqual(items["2abf0a0c"]["note"], "Leave a gap for the big bits")


if __name__ == "__main__":
    unittest.main()
