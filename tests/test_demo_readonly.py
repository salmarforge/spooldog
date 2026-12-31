"""The look-only demo (SPOOLDOG_DEMO=1 with SPOOLDOG_DEMO_READONLY=1): every address the site names is
walked with POST, PUT, PATCH and DELETE and must answer 403 with the same plain sentence, uploads are refused
before their body is read, a new address is closed, and a settings answer carries no key. A made-up demo
library in a throwaway cache folder; no printer."""
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

_TMP = tempfile.mkdtemp(prefix="spooldog-demo-readonly-")
os.environ.update(PRINTS_ROOT=os.path.join(_TMP, "root"), PRINTS_DATA=os.path.join(_TMP, "data"),
                  PRINTS_CACHE=os.path.join(_TMP, "cache"), PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent",
                  PRINTS_WISH_PORT="0", PRINTS_WARM="0", SPOOLDOG_DEMO="1", SPOOLDOG_DEMO_READONLY="1")
for _d in ("PRINTS_ROOT", "PRINTS_DATA", "PRINTS_CACHE"):
    os.makedirs(os.environ[_d])

import config  # noqa: E402  (needs the temp folders and the demo switch above)
import demo_guard  # noqa: E402
import server  # noqa: E402

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")
METHODS = ("POST", "PUT", "PATCH", "DELETE")
NEW = "/api/a-route-nobody-has-added-yet"

# Addresses the site's own files name as "/api/..."; the site declares its routes this way.
_ROUTES = re.compile(r'"(/api/[^"]*)"')


def named_routes():
    """Every address the site names, read out of its own files: a route added later shows up here too."""
    found = set()
    for name in sorted(os.listdir(APP)):
        if not name.endswith(".py"):
            continue
        with open(os.path.join(APP, name), encoding="utf-8") as f:
            for lit in _ROUTES.findall(f.read()):
                lit = lit.split("?")[0].rstrip()
                if lit.count("/") >= 2 and not any(c in lit for c in " {%["):
                    found.add(lit)
    return sorted(found)


def _secret_leaves(obj, out):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if any(w in str(k).lower() for w in ("key", "token", "secret", "password")):
                out.append((k, v))
            _secret_leaves(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _secret_leaves(v, out)
    return out


class DemoReadonly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert config.DEMO and config.DEMO_READONLY and demo_guard.DEMO_READONLY
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.port = cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    # ------------------------------------------------------------ helpers
    def ask(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    def refused(self, method, path, body=None, headers=None):
        status, raw = self.ask(method, path, body=body, headers=headers)
        self.assertEqual(status, 403, f"{method} {path}: {raw[:120]!r}")
        self.assertEqual(json.loads(raw), {"error": demo_guard.MESSAGE, "code": demo_guard.CODE},
                         f"{method} {path}")

    def get(self, path):
        status, raw = self.ask("GET", path)
        self.assertEqual(status, 200, f"GET {path}: {raw[:160]!r}")
        return raw

    # ------------------------------------------------------------ nothing is written
    def test_every_address_the_site_names_refuses_a_change(self):
        routes = named_routes()
        self.assertGreater(len(routes), 60, "the site's own addresses were not found")
        for path in routes:
            for method in METHODS:
                if not (method == "POST" and path in demo_guard.READ_POST):
                    self.refused(method, path)

    def test_your_own_logo_is_read(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect width="5" height="5"/></svg>'
        status, raw = self.ask("POST", "/api/nameplate/icon", body=json.dumps({"svg": svg}).encode(),
                               headers={"Content-Type": "application/json"})
        self.assertEqual(status, 200, raw)

    def test_a_change_on_a_page_address_is_refused_too(self):
        for path in ("/", "/app.js", "/css/01-base.css", "/docs/index.md", "/thumb?path=a.stl", "/release"):
            for method in METHODS:
                self.refused(method, path)

    def test_a_route_that_is_not_on_the_list_is_closed(self):
        for method in METHODS:
            self.refused(method, NEW)
        self.assertEqual(403, self.ask("GET", NEW)[0])

    def test_an_upload_is_refused_before_its_body_is_read(self):
        """Nothing of the body is sent: a server that wanted it would sit and wait for it here."""
        s = socket.create_connection(("127.0.0.1", self.port), timeout=15)
        try:
            s.sendall(b"POST /api/upload HTTP/1.1\r\nHost: h\r\nContent-Length: 500000000\r\n\r\n")
            s.settimeout(15)
            answer = http.client.HTTPResponse(s)
            answer.begin()
            status, raw = answer.status, answer.read()
        finally:
            s.close()
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(raw), {"error": demo_guard.MESSAGE, "code": demo_guard.CODE})
        status, raw = self.ask("POST", "/api/upload", body=b"x" * 4096,
                               headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(raw)["code"], demo_guard.CODE)

    def test_the_demo_answers_are_plain_and_not_an_error_page(self):
        status, raw = self.ask("POST", "/api/queue", body=b"{}", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(raw)["error"], demo_guard.MESSAGE)

    # ------------------------------------------------------------ reading stays open
    def test_the_pages_and_their_files_are_still_read(self):
        for path in ("/", "/index.html", "/app.js", "/manifest.webmanifest", "/docs/index.md", "/docs/demo.md"):
            body = self.get(path)
            self.assertTrue(body, path)

    def test_the_viewer_is_told_the_spool_of_a_file_colour(self):
        self.assertEqual(len(json.loads(self.get("/api/filaments/match?hex=%23FF0000,%230000FF"))["matches"]), 2)

    def test_the_reading_addresses_are_open(self):
        closed = {"/api/filament-list"}          # open as a reading, but it never asks another machine
        for path in sorted(demo_guard.READ - closed):
            status, raw = self.ask("GET", path)
            self.assertNotEqual(status, 403, f"GET {path} should be reading: {raw[:120]!r}")
            self.assertNotEqual(status, 500, f"GET {path}: {raw[:120]!r}")

    def test_the_shown_pages_answer(self):
        for path in ("/api/list", "/api/library/grid", "/api/queue", "/api/credits", "/api/collections",
                     "/api/uploads", "/api/recent", "/api/history", "/api/catalog", "/api/tags",
                     "/api/scan", "/api/sources", "/api/dupes", "/api/notify", "/api/timelapse",
                     "/api/backup", "/api/proposals", "/api/presets", "/api/health", "/api/care",
                     "/api/printer", "/api/ai", "/api/firstrun", "/api/filaments"):
            status, raw = self.ask("GET", path)
            self.assertEqual(status, 200, f"GET {path}: {raw[:160]!r}")
            self.assertNotIn(demo_guard.CODE, raw.decode("utf-8", "replace"), path)

    # ------------------------------------------------------------ nothing leaves the server
    def test_spoolman_and_the_shared_list_are_off(self):
        data = json.loads(self.get("/api/settings"))
        self.assertEqual(data["spoolmanUrl"], "")
        self.assertEqual(data["filament_list"], False)
        raw = json.loads(self.get("/api/filaments"))
        self.assertEqual(raw["source"], "list", raw.get("spoolman"))
        self.assertNotIn("spoolman", raw)
        status, body = self.ask("GET", "/api/filament-list")
        self.assertEqual(status, 200)
        self.assertNotIn(demo_guard.CODE, body.decode(), body[:120])

    def test_a_settings_answer_carries_no_key(self):
        data = json.loads(self.get("/api/settings"))
        self.assertTrue(data["demo"])
        self.assertTrue(data["demoReadOnly"])
        for name, value in _secret_leaves(data, []):
            self.assertTrue(value is False or value is True or value == "", f"{name}: {value!r}")
        self.assertFalse(data["ai"]["has_key"])
        self.assertEqual(data["ai"]["url"], "")
        self.assertEqual(data["wishPage"], False)
        self.assertEqual(data["printer"]["configured"], False)

    # ------------------------------------------------------------ only with the demo
    def test_the_switch_needs_the_demo_library(self):
        env = {k: v for k, v in os.environ.items() if k != "SPOOLDOG_DEMO" and v != ""}
        env["SPOOLDOG_DEMO_READONLY"] = "1"
        self.assertEqual(_answer(env), ["False", "False"])

    def test_without_the_switch_the_demo_still_lets_you_work(self):
        self.assertEqual(_answer(dict(os.environ, SPOOLDOG_DEMO="1", SPOOLDOG_DEMO_READONLY="0")),
                         ["False", "True"])


def _answer(env):
    """What config says for one set of switches (the last line: importing the site logs one line)."""
    out = subprocess.run([sys.executable, "-c", "import config; print(config.DEMO_READONLY, config.DEMO)"],
                         cwd=APP, env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-400:]
    return out.stdout.strip().splitlines()[-1].split()


if __name__ == "__main__":
    unittest.main()
