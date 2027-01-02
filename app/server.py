"""prints: HTTP server and thin route controller.

All domain logic lives in focused sibling modules:
  config.py         configuration, logging, typed errors
  store.py          mtime-cached atomic JSON & Filaments.md persistence
  library.py        path resolution, read-only library guard, atomic search index, file ops
  media.py          thumbnails, PMSH meshes, AR USDZ builds, throttled cache pruning
  printer.py        strictly read-only printer status, job list, camera & finish-photo watcher
  printers.py       one read-only driver per kind of printer (Moonraker, OctoPrint, PrusaLink, Bambu)
  queue_service.py  print queue, collections, estimates, Ask <agent>, Send-to-printer
  tags.py           tags (own, folder-inherited, catalog) and the hidden list, in the data folder
  care.py           reminders to look after the printer, by the hours it printed
  backup.py         backup and restore of the data folder, scheduled backups, the file list (CSV)
  credits.py        creator and licence per file, folder or catalog, and what the files themselves say
"""
import errno
import gc
import gzip
import json
import mimetypes
import os
import posixpath
import re
import signal
import tarfile
import threading
import time
import traceback
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from config import (
    DATA, DEMO, DEMO_READONLY, FILAMENT_FILE, FILAMENTS_LINK, IMAGE_EXT, MAX_FACES, MAX_JSON_BYTES,
    MAX_MODEL_BYTES, MAX_PHOTO_BYTES, PHOTO_DIR, PORT, PRINTER_URL, ROOT, STATIC,
    AppError, ForbiddenError, NotFound, PayloadTooLarge, RateLimitError, ValidationError,
    ext_of, libarchive, log, mem_mb,
)
from library import (
    INDEX_WAKE, VIDEO_TYPES, file_kind, gcode_facts, grid, path_exists, recent, filer_loop, get_index, indexer, library_counts, list_dir, read_bytes,
    refs_add, refs_bundle, refs_delete, refs_list, rename_project, resolve,
    read_head, save_upload, undelete_file, unpacked, upload_file, upload_undo, uploads, learn_rule, learned_rules, filing_try,
)
from media import MAX_DRAWN_BYTES, ar_path, ar_prepare, ar_status, make_mesh, make_thumb, make_usdz, save_drawn_thumb, warmer
from printer import (
    finish_cam, page_versions, printer_cam, printer_history, printer_loaded, printer_status,
    printer_watch,
)
from queue_service import (
    c_change, c_view, estimate_get, estimate_start, history_csv, history_for, l_add, l_change, l_delete, list_csv, q_add,
    q_again, q_ask, q_change, q_delete, q_history, q_list, q_photo, q_reprint, q_send, printed_by_path, resume_sends,
    spool_life, spool_prints, spool_rows,
    touch_ask_heartbeat,
)
import aisuggest
import assets
import backup
import canprint
import care
import convert_api
import credits
import demo_guard
import descriptions
import dupesjob
import filamentdb
import headspool
import catalogs
import mcp
import ownthumb
import printcheck
import printsheet
import meshio
import mover
import notify
import nameplate
import plates
import platefonts
import platettf
import profiles
import proposals
import scanner
import settings
import similar
import sources
import spoolman
import spoollabel
import spoolmatch
import tags
import timelapse
import versions
import wishes
import wishserver
from store import COLL_STORE, FILAMENT_STORE

# Compiled route regexes
TEXT_MAX = 1024 * 1024                     # a readme or text file read in the site
TEXT_CUT = b"\n(cut: the file is larger)\n"
_RE_Q_PHOTO = re.compile(r"^/api/queue/([0-9a-f]{8})/photo$")
_RE_Q_SEND = re.compile(r"^/api/queue/([0-9a-f]{8})/send$")
_RE_Q_ASK = re.compile(r"^/api/queue/([0-9a-f]{8})/ask$")
_RE_Q_REPRINT = re.compile(r"^/api/queue/([0-9a-f]{8})/reprint$")
_RE_Q_AGAIN = re.compile(r"^/api/queue/([0-9a-f]{8})/again$")
_RE_Q_ID = re.compile(r"^/api/queue/([0-9a-f]{8})$")
_RE_Q_LIST = re.compile(r"^/api/queue/lists/([0-9a-z]{4,8})$")
_RE_Q_LIST_CSV = re.compile(r"^/api/queue/lists/([0-9a-z]{4,8})\.csv$")
_RE_Q_LIST_PDF = re.compile(r"^/api/queue/lists/([0-9a-z]{4,8})\.pdf$")
_RE_COLL_ID = re.compile(r"^/api/collections/([0-9a-z]{3,8})$")
_RE_PRESET_ID = re.compile(r"^/api/presets/([a-z0-9_-]{1,24})$")
_RE_HEAD_SPOOLS = re.compile(r"^/api/printer/heads/([1-9][0-9]?)/spools$")
_RE_HEAD_SPOOL = re.compile(r"^/api/printer/heads/([1-9][0-9]?)/spool$")
_RE_WISH = re.compile(r"^/api/wishes/([0-9a-f]{8})$")
_RE_PROPOSAL = re.compile(r"^/api/proposals/([0-9a-f]{8})/(approve|deny)$")
_RE_AR_FILE = re.compile(r"^/ar/([0-9a-f]{20})\.(usdz|glb)$")
_RE_PHOTO_FILE = re.compile(r"^/photo/([0-9a-f]{8}-[0-9a-f]{6})\.jpg$")

# What an agent needs for each changing request (first match). People using the site are not checked.
_AGENT_ROUTES = [(re.compile(rx), p) for rx, p in (
    (r"^/api/queue/[0-9a-f]{8}/send$", "send"),
    (r"^/api/queue(/|$)", "queue"),
    (r"^/api/delete$", "delete"),
    (r"^/api/(refs|upload|rename-project|move|uploads/file|uploads/undo|filing/learned)$", "files"),
    (r"^/api/(filaments|collections|presets)(/|$)", "lists"),
    (r"^/api/(tags|hidden|credits)$", "lists"),
    (r"^/api/catalogs(/|$)", "lists"),
    (r"^/api/(estimate|ar)$", "any"),
)]

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "SAMEORIGIN",
}


class RateLimiter:
    """Lightweight in-memory token bucket for mutating/expensive endpoints (loopback exempt)."""

    def __init__(self, rate_per_min=120, burst=40):
        self._rate = rate_per_min / 60.0
        self._burst = float(burst)
        self._buckets = {}  # ip -> (tokens, last_t)
        self._lock = threading.Lock()

    def check(self, client_ip):
        if client_ip in ("127.0.0.1", "::1"):
            return
        now = time.monotonic()
        with self._lock:
            if len(self._buckets) > 256:
                self._buckets = {k: v for k, v in self._buckets.items() if now - v[1] < 300}
            tokens, last = self._buckets.get(client_ip, (self._burst, now))
            tokens = min(self._burst, tokens + (now - last) * self._rate)
            if tokens < 1.0:
                raise RateLimitError("Too many requests right now. Wait a moment and try again.")
            self._buckets[client_ip] = (tokens - 1.0, now)


_write_limiter = RateLimiter(rate_per_min=180, burst=60)
_heavy_limiter = RateLimiter(rate_per_min=45, burst=15)
_wish_limiter = RateLimiter(rate_per_min=10, burst=8)


def firstrun():
    """What a first-time visitor needs: library counts from the index and whether to show the welcome."""
    counts = library_counts()
    configured = settings.configured()
    dismissed = bool(settings.load().get("firstrunDismissed"))
    # The demo comes set up, but a visitor still gets the welcome (and its look at a model) until they dismiss it.
    out = {"show": (DEMO or not configured) and not dismissed, "configured": configured, "dismissed": dismissed,
           "demo": DEMO, "showcase": None}
    if counts is None:
        out.update(models=0, projects=0, folders=[], loose=0, indexing=True)
    else:
        out.update(counts)
        out["showcase"] = showcase_model()
    import library
    out["write"] = "ok" if DEMO else library.write_state()      # ok, readonly (mounted so on purpose) or owner
    return out


def showcase_model():
    """The model the welcome opens in the viewer: the demo's colourful one, else the newest model (every model has
    a rendered thumbnail and is not hidden); None in a library without models."""
    if DEMO:
        import demo_library
        return demo_library.SHOWCASE
    return next((r["path"] for r in recent() if r["kind"] == "model"), None)


def accepts_gzip(header):
    for part in (header or "").lower().split(","):
        name, _, q = part.partition(";")
        if name.strip() in ("gzip", "*"):
            return q.replace(" ", "") not in ("q=0", "q=0.0", "q=0.00", "q=0.000")
    return False


def send_thumb(h, path, v):
    """A model's picture; 204 when there is none to show (the card shows its placeholder)."""
    try:
        p = make_thumb(path)
    except NotFound:        # the queue and the filing log keep naming files that were renamed or removed since
        p = None
    except AppError:
        raise
    except Exception:       # a model the site cannot read has no picture
        p = None
    if not p:
        return h.send_bytes(b"", "image/webp", status=204)
    # an address without the current v is asked again each time, so a changed picture shows at once
    if ownthumb.current(path, v):
        cc, extra = "public, max-age=31536000, immutable", None
    else:
        cc, extra = "private, no-cache", {"ETag": '"' + os.path.basename(p)[:-5] + '"'}
        if h.headers.get("If-None-Match") == extra["ETag"]:
            return h.send_bytes(b"", "image/webp", cc, status=304, extra=extra)
    with open(p, "rb") as f:
        return h.send_bytes(f.read(), "image/webp", cc, extra=extra)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "prints"
    timeout = 60

    def log_message(self, fmt, *args):
        pass

    def _client_ip(self):
        xff = self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        return xff or (self.client_address[0] if self.client_address else "")

    def _content_length(self, max_bytes):
        raw = self.headers.get("Content-Length")
        if raw is None or raw == "":
            return 0
        try:
            n = int(raw)
        except ValueError:
            raise ValidationError("Invalid Content-Length header.")
        if n < 0:
            raise ValidationError("Invalid Content-Length header.")
        if n > max_bytes:
            raise PayloadTooLarge(f"Request is too large (over {round(max_bytes / 1e6) or 1} MB).")
        return n

    def _read_away(self, most):
        """Take in a body that is refused: a browser that is still sending would lose the answer and say the server is gone."""
        try:
            n = min(int(self.headers.get("Content-Length") or 0), most)
        except ValueError:
            return
        while n > 0 and (chunk := self.rfile.read(min(n, 1 << 20))):
            n -= len(chunk)

    def _read_exact(self, n):
        if n <= 0:
            return b""
        buf = self.rfile.read(n)
        if len(buf) < n:
            raise ValidationError("The request ended before all data was received.")
        return buf

    def _write_common_headers(self, ctype, length, cache, extra=None):
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", cache)
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        for k, v in (extra or {}).items():
            self.send_header(k, v)

    def send_bytes(self, body, ctype, cache="no-cache", status=200, extra=None):
        # Scripts, styles, pages and JSON go out compressed; pictures, models and videos already are or gain little.
        if status == 200 and len(body) > 1024 and (ctype.startswith("text/") or "json" in ctype):
            extra = dict(extra or {}, Vary="Accept-Encoding")
            if accepts_gzip(self.headers.get("Accept-Encoding")):
                body = gzip.compress(body, 6, mtime=0)
                extra["Content-Encoding"] = "gzip"
        self.send_response(status)
        self._write_common_headers(ctype, len(body), cache, extra)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_ranged(self, path, ctype, extra):
        """A file with byte ranges (a video: phones' players ask for parts of it)."""
        size = os.path.getsize(path)
        start, end, status = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            if start >= size or start > end:
                return self.send_bytes(b"", ctype, status=416, extra={"Content-Range": f"bytes */{size}"})
            status = 206
            extra = dict(extra, **{"Content-Range": f"bytes {start}-{end}/{size}"})
        n = max(0, end - start + 1)
        self.send_response(status)
        self._write_common_headers(ctype, n, "private, max-age=3600", dict(extra, **{"Accept-Ranges": "bytes"}))
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            while n > 0:
                chunk = f.read(min(n, 1 << 20))
                if not chunk:
                    break
                self.wfile.write(chunk)
                n -= len(chunk)

    def send_file(self, path, ctype, extra):
        size = os.path.getsize(path)
        self.send_response(200)
        self._write_common_headers(ctype, size, "private, max-age=3600", extra)
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def send_json(self, obj, status=200):
        self.send_bytes(json.dumps(ownthumb.mark(obj), ensure_ascii=False).encode(), "application/json", status=status)

    def body_json(self):
        n = self._content_length(MAX_JSON_BYTES)
        raw = self._read_exact(n) if n else b"{}"
        try:
            obj = json.loads(raw or b"{}")
        except ValueError:
            raise ValidationError("Expected a valid JSON object.")
        if not isinstance(obj, dict):
            raise ValidationError("Expected a JSON object.")
        return obj

    def _close_if_body(self):
        if self.command in ("POST", "PUT", "PATCH", "DELETE"):
            self.close_connection = True

    def guarded(self, fn):
        try:
            demo_guard.check(self.command, urllib.parse.urlsplit(self.path).path)   # the look-only demo's one gate
            return fn()
        except AppError as e:
            self._close_if_body()
            if hasattr(e, "payload"):       # e.g. read_only_source: {"error": code, "message": ...}
                return self.send_json(e.payload(), e.status)
            return self.send_json({"error": str(e)[:300], "code": e.code}, e.status)
        except meshio.MeshTooLarge as e:
            self._close_if_body()
            return self.send_json({"error": str(e)[:300], "code": "model_too_large"}, 413)
        except meshio.MeshError as e:
            self._close_if_body()
            return self.send_json({"error": str(e)[:300] or "Could not read this model.", "code": "invalid_model"}, 422)
        except MemoryError:
            gc.collect()
            log("memory limit hit while handling", self.path)
            self._close_if_body()
            return self.send_json(
                {"error": "This model needs too much memory to open safely.", "code": "out_of_memory"},
                413,
            )
        except (ValueError, TypeError, zipfile.BadZipFile) as e:
            self._close_if_body()
            msg = str(e)[:300] or "Invalid request."
            if "embedded null" in msg:      # a zero byte in a path, from the address or the request
                msg = "A file or folder name can't hold a zero byte."
            status = 413 if "too big" in msg.lower() else 400
            return self.send_json({"error": msg, "code": "payload_too_large" if status == 413 else "validation_error"}, status)
        except tarfile.TarError:
            self._close_if_body()
            return self.send_json({"error": "Could not read this pack.", "code": "bad_archive"}, 400)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except PermissionError:
            traceback.print_exc()
            self._close_if_body()
            return self.send_json(
                {
                    "error": "The site isn't allowed to change that folder. The folder's permissions need opening up.",
                    "code": "permission_denied",
                },
                400,
            )
        except Exception as e:
            if libarchive is not None and isinstance(e, getattr(getattr(libarchive, "exception", None), "ArchiveError", ())):
                self._close_if_body()
                return self.send_json({"error": "Could not read this pack.", "code": "bad_archive"}, 400)
            traceback.print_exc()
            self._close_if_body()
            try:
                why = {errno.ENOSPC: "The disk is full, so that was not saved.",
                       errno.EROFS: "The site can't save: its folder is read-only."}.get(getattr(e, "errno", None))
                return self.send_json({"error": why or "Something went wrong on the server.", "code": "internal_error"}, 500)
            except Exception:
                return

    @staticmethod
    def _filaments(rows, v):
        """The Filaments page's data: the spools from Spoolman when it is set and answers, else the list."""
        out = {"filaments": rows, "file": FILAMENT_FILE, "link": FILAMENTS_LINK, "v": v, "printer": printer_loaded(),
               "source": "list"}
        sm_rows, source, status = spool_rows()
        if source == "spoolman":
            out.update(filaments=sm_rows, source="spoolman")
        spool_life(out["filaments"])      # the used-up spools carry what they printed
        chosen = headspool.current(out["printer"]) if PRINTER_URL else {}     # the spools said to be on the heads
        out["printer"] = spoolmatch.match_heads(out["printer"], out["filaments"], chosen)   # each present head's spool
        if status is not None:
            out["spoolman"] = status
        return out

    def agent(self):
        """The agent this request comes from (it carries a token), or None for a person using the site."""
        tok = self.headers.get("X-Agent-Token") or ""
        auth = self.headers.get("Authorization") or ""
        if not tok and auth.lower().startswith("bearer "):
            tok = auth[7:]
        tok = tok.strip()
        return settings.agent_for(tok) if tok else None

    def allow(self, method, path):
        """An agent may only do what its permissions cover. Reading is always allowed; Setup never is."""
        ag = self.agent()
        if ag is None or method == "GET":
            return ag
        if path in ("/api/settings", "/api/catalog/suggest", "/api/filing/try", "/api/spoolman/test"):
            raise ForbiddenError("Setup is changed by a person on the site, not by an agent.", code="agent_not_allowed")
        if path.startswith("/api/proposals"):
            raise ForbiddenError("Approvals are for a person on the site, not for an agent.", code="agent_not_allowed")
        perm = next((p for rx, p in _AGENT_ROUTES if rx.match(path)), None)
        if perm is None:
            raise ForbiddenError("Agents can't use this part of the site.", code="agent_not_allowed")
        if perm != "any":
            settings.need(ag, perm)
        return ag

    def mcp_post(self):
        """POST /mcp: one MCP JSON-RPC message from an assistant with an agent token (mcp.py)."""
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlsplit(origin).netloc != (self.headers.get("Host") or ""):
            raise ForbiddenError("Requests from another web page are not allowed here.", code="bad_origin")
        ver = self.headers.get("MCP-Protocol-Version")
        if ver and ver not in mcp.PROTOCOLS:
            raise ValidationError(f"This site speaks MCP {mcp.PROTOCOL}, not {ver[:20]}.")
        ag = self.agent()
        if ag is None:
            self._close_if_body()
            body = json.dumps({"error": "Connect with an agent token from Setup → Agents (Authorization: Bearer sp_…).",
                               "code": "no_token"}, ensure_ascii=False).encode()
            return self.send_bytes(body, "application/json", status=401, extra={"WWW-Authenticate": 'Bearer realm="mcp"'})
        n = self._content_length(MAX_JSON_BYTES)
        status, out = mcp.handle_body(ag, self._read_exact(n) if n else b"")
        if out is None:
            return self.send_bytes(b"", "application/json", status=status)
        return self.send_json(out, status)

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        u = urllib.parse.urlsplit(self.path)
        ip = self._client_ip()

        def go():
            _write_limiter.check(ip)
            if u.path == "/mcp":
                return self.mcp_post()
            ag = self.allow("POST", u.path)
            r = (scanner.route("POST", u.path, self.body_json) or sources.route("POST", u.path, self.body_json)
                 or dupesjob.route("POST", u.path, self.body_json))
            if r:
                return self.send_json(r[1], r[0])
            m = _RE_PROPOSAL.match(u.path)
            if m:           # a person only: allow() has refused every agent token already (no route for agents)
                self.body_json()        # read it, or a kept-alive connection takes it as its next request
                return self.send_json(proposals.decide(m.group(1), m.group(2) == "approve"))
            if u.path == "/api/settings":
                out = settings.update(self.body_json())
                INDEX_WAKE.set()
                filamentdb.on_change()        # turning the shared filament list on asks for it in the background
                if settings.thumbs_all():
                    scanner.PICTURES_WANTED.set()
                return self.send_json(out)
            if u.path == "/api/catalog/suggest":
                out = settings.suggest_catalog(self.body_json().get("replace") is True)
                if out.get("exists"):
                    return self.send_json(dict(out, error="There are catalog rules already. Send replace to write new ones.",
                                               code="catalog_exists"), 409)
                INDEX_WAKE.set()
                return self.send_json(out)
            if u.path.startswith("/api/backup") and backup.handle_post(self, u.path, lambda: _heavy_limiter.check(ip)):
                return None
            if timelapse.handle_post(self, u.path) or notify.handle_post(self, u.path) or care.handle_post(self, u.path):
                return None
            if u.path == "/api/firstrun/dismiss":
                self.body_json()        # read it, or a kept-alive connection takes the body as its next request
                settings.update({"firstrunDismissed": True})
                return self.send_json(firstrun())
            m = _RE_WISH.match(u.path)
            if m:
                return self.send_json(wishes.decide(m.group(1), self.body_json().get("do")))
            if u.path == "/api/queue":
                return self.send_json(q_add(self.body_json()))
            if u.path == "/api/queue/lists":
                return self.send_json(l_add(self.body_json()))
            m = _RE_Q_LIST.match(u.path)
            if m:
                return self.send_json(l_change(m.group(1), self.body_json()))
            m = _RE_Q_PHOTO.match(u.path)
            if m:
                n = self._content_length(MAX_PHOTO_BYTES)
                qs = urllib.parse.parse_qs(u.query)
                return self.send_json(q_photo(m.group(1), self._read_exact(n), qs.get("note", [""])[0]))
            if u.path == "/api/thumb/own":
                qs = urllib.parse.parse_qs(u.query)
                if "path" in qs:        # the picture itself is the body
                    n = self._content_length(MAX_PHOTO_BYTES)
                    return self.send_json(ownthumb.upload(qs["path"][0], self._read_exact(n)))
                return self.send_json(ownthumb.change(self.body_json()))
            if u.path == "/api/thumb/drawn":
                qs = urllib.parse.parse_qs(u.query)
                n = self._content_length(MAX_DRAWN_BYTES)
                return self.send_json(save_drawn_thumb(qs.get("path", [""])[0], self._read_exact(n)))
            if u.path == "/api/rename-project":
                b = self.body_json()
                return self.send_json(rename_project(b.get("path", ""), b.get("name", "")))
            if u.path == "/api/move":
                return self.send_json(mover.move(self.body_json()))
            if u.path == "/api/delete":
                b = self.body_json()
                if b.get("undo"):
                    return self.send_json(undelete_file(str(b.get("trash", "")), str(b.get("was", ""))))
                return self.send_json(dupesjob.delete_checked(str(b.get("path", "")), b.get("mtime")))
            if u.path == "/api/refs":
                qs = urllib.parse.parse_qs(u.query)
                n = self._content_length(MAX_PHOTO_BYTES)
                return self.send_json(refs_add(qs.get("path", [""])[0], qs.get("name", [""])[0], self._read_exact(n)))
            if u.path == "/api/upload":
                _heavy_limiter.check(ip)
                qs = urllib.parse.parse_qs(u.query)
                n = self._content_length(MAX_MODEL_BYTES)
                return self.send_json(
                    save_upload(
                        qs.get("name", [""])[0],
                        self.rfile,
                        n,
                        qs.get("version_of", [""])[0],
                        qs.get("into", [""])[0],
                    )
                )
            if u.path == "/api/filaments":
                b = self.body_json()
                # a spool the page read from Spoolman is changed there; the filament list is changed when Spoolman
                # is not what the page shows (turned off, or set but not answering)
                sm = b.get("spoolman_id") is not None or spool_rows()[1] == "spoolman"
                rows, v, info = spoolman.edit(b) if sm else FILAMENT_STORE.edit(b)
                out = self._filaments(rows, v)
                if info:      # a weighing answers with what the scale said
                    out["weighed"] = info
                return self.send_json(out)
            if u.path == "/api/spoolman/test":      # Setup's Test button; always a plain answer, never an error
                return self.send_json(spoolman.test(self.body_json().get("url")))
            if u.path == "/api/ar":
                _heavy_limiter.check(ip)
                return self.send_json(ar_prepare(self.body_json()))
            if u.path == "/api/collections":
                return self.send_json(c_change(None, self.body_json()))
            if u.path == "/api/versions":
                return self.send_json(versions.change(self.body_json(), path_exists))
            if u.path == "/api/tags":
                return self.send_json(tags.change_tags(self.body_json(), path_exists))
            if u.path == "/api/description":
                return self.send_json(descriptions.change(self.body_json(), path_exists))
            if u.path == "/api/ai":
                return self.send_json(aisuggest.control(self.body_json()))
            if u.path == "/api/ai/test":            # always a plain answer, never an error
                return self.send_json(aisuggest.test(self.body_json()))
            if u.path == "/api/credits":
                return self.send_json(credits.change(self.body_json(), path_exists, catalogs.credit_exists))
            if u.path == "/api/catalogs":
                return self.send_json(catalogs.change(self.body_json()))
            if u.path == "/api/catalogs/cover":
                qs = urllib.parse.parse_qs(u.query)
                n = self._content_length(MAX_PHOTO_BYTES)
                return self.send_json(catalogs.cover_upload(qs.get("id", [""])[0], self._read_exact(n)))
            if u.path == "/api/hidden":
                ids = {c["id"] for c in COLL_STORE.load()["collections"]}
                return self.send_json(tags.change_hidden(self.body_json(), path_exists, ids))
            m = _RE_COLL_ID.match(u.path)
            if m:
                return self.send_json(c_change(m.group(1), self.body_json()))
            if u.path == "/api/uploads/file":
                return self.send_json(upload_file(self.body_json()))
            if u.path == "/api/uploads/undo":
                return self.send_json(upload_undo(self.body_json()))
            if u.path == "/api/filing/learned":
                return self.send_json(learn_rule(self.body_json()))
            if u.path == "/api/filing/try":
                return self.send_json(filing_try(self.body_json()))
            if u.path == "/api/presets":
                return self.send_json(settings.save_preset(self.body_json()))
            m = _RE_PRESET_ID.match(u.path)
            if m:
                return self.send_json(settings.save_preset(self.body_json(), pid=m.group(1)))
            if u.path == "/api/estimate":
                _heavy_limiter.check(ip)
                b = self.body_json()
                return self.send_json(
                    estimate_start(str(b.get("path", "")), b.get("scale"), b.get("profile"), b.get("tune"), bool(b.get("retry")), b.get("plate"))
                )
            if u.path == "/api/convert/inspect":
                _heavy_limiter.check(ip)
                status, out = convert_api.api_inspect(self.body_json())
                return self.send_json(out, status)
            if u.path == "/api/convert":
                _heavy_limiter.check(ip)
                status, out = convert_api.api_convert(self.body_json())
                return self.send_json(out, status)
            if u.path == "/api/nameplate/draft":
                _heavy_limiter.check(ip)
                try:
                    n = self._content_length(nameplate.MAX_BODIES)
                except PayloadTooLarge:
                    self._read_away(4 * nameplate.MAX_BODIES)
                    raise PayloadTooLarge("These nameplates are too detailed to make in one go. Make fewer names at a time.")
                status, out = nameplate.api_draft(self._read_exact(n))
                return self.send_json(out, status)
            if u.path == "/api/nameplate/icon":      # asked again with every key typed: the limit for all writes is enough
                status, out = nameplate.api_icon(self.body_json())
                return self.send_json(out, status)
            if u.path == "/api/nameplate/font":
                _heavy_limiter.check(ip)
                status, out = platefonts.api_upload(self._read_exact(self._content_length(platefonts.MAX_UPLOAD)))
                return self.send_json(out, status)
            if u.path == "/api/nameplate/save":
                _heavy_limiter.check(ip)
                status, out = nameplate.api_save(self.body_json())
                return self.send_json(out, status)
            m = _RE_Q_SEND.match(u.path)
            if m:
                _heavy_limiter.check(ip)
                return self.send_json(q_send(m.group(1)))
            m = _RE_Q_ASK.match(u.path)
            if m:
                _heavy_limiter.check(ip)
                return self.send_json(q_ask(m.group(1), self.body_json()))
            m = _RE_Q_REPRINT.match(u.path)
            if m:
                return self.send_json(q_reprint(m.group(1), self.body_json()))
            m = _RE_Q_ID.match(u.path)
            if m:
                return self.send_json(q_change(m.group(1), self.body_json(), ag))
            raise NotFound(u.path)

        return self.guarded(go)

    def do_PATCH(self):
        """Change a queue item, as a POST to it does (an outcome: {"outcome": "failed"})."""
        u = urllib.parse.urlsplit(self.path)
        ip = self._client_ip()

        def go():
            _write_limiter.check(ip)
            ag = self.allow("PATCH", u.path)
            r = sources.route("PATCH", u.path, self.body_json)
            if r:
                return self.send_json(r[1], r[0])
            m = _RE_PRESET_ID.match(u.path)
            if m:
                return self.send_json(settings.save_preset(self.body_json(), pid=m.group(1)))
            m = _RE_Q_ID.match(u.path)
            if not m:
                raise NotFound(u.path)
            return self.send_json(q_change(m.group(1), self.body_json(), ag))

        return self.guarded(go)

    def do_PUT(self):
        """Which spool is on a printer head, as the person says (remembered by the site; the printer is not told)."""
        u = urllib.parse.urlsplit(self.path)
        ip = self._client_ip()

        def go():
            _write_limiter.check(ip)
            self.allow("PUT", u.path)
            m = _RE_HEAD_SPOOL.match(u.path)
            if not m:
                raise NotFound(u.path)
            spool = self.body_json().get("spool")
            return self.send_json(headspool.choose(self._printer_heads(), int(m.group(1)), spool, spool_rows()[0]))

        return self.guarded(go)

    @staticmethod
    def _printer_heads():
        """What the printer says it holds, for the head spool routes; 404 no_printer when none is set up."""
        if not PRINTER_URL:
            raise NotFound("No printer is set up.", code="no_printer")
        return printer_loaded()

    def do_DELETE(self):
        u = urllib.parse.urlsplit(self.path)
        ip = self._client_ip()

        def go():
            _write_limiter.check(ip)
            self.allow("DELETE", u.path)
            r = sources.route("DELETE", u.path)
            if r:
                return self.send_json(r[1], r[0])
            m = _RE_HEAD_SPOOL.match(u.path)
            if m:
                return self.send_json(headspool.clear(self._printer_heads(), int(m.group(1)), spool_rows()[0]))
            if u.path == "/api/refs":
                qs = urllib.parse.parse_qs(u.query)
                return self.send_json(refs_delete(qs.get("path", [""])[0], qs.get("file", [""])[0]))
            m = _RE_PRESET_ID.match(u.path)
            if m:
                return self.send_json(settings.delete_preset(m.group(1)))
            m = _RE_Q_LIST.match(u.path)
            if m:
                l_delete(m.group(1))
                return self.send_json({"ok": True})
            m = _RE_Q_ID.match(u.path)
            if not m:
                raise NotFound(u.path)
            q_delete(m.group(1))
            return self.send_json({"ok": True})

        return self.guarded(go)

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        qs = urllib.parse.parse_qs(u.query)
        q = lambda k, d="": qs.get(k, [d])[0]  # noqa: E731

        def go():
            if u.path == "/mcp":        # no event stream: every answer comes back on its POST
                return self.send_bytes(b"", "application/json", status=405, extra={"Allow": "POST"})
            self.agent()        # a token the site does not know is refused, also for reading
            show_hidden = q("hidden") == "1"
            r = (scanner.route("GET", u.path) or sources.route("GET", u.path)
                 or dupesjob.route("GET", u.path))
            if r:
                return self.send_json(r[1], r[0])
            if u.path == "/api/list":
                return self.send_json(list_dir(q("path"), show_hidden))
            if u.path == "/api/library/grid":      # the library toolbar's listing: flat or a folder, sorted, filtered, paged
                split = lambda k: [x for x in q(k).split(",") if x.strip()]  # noqa: E731
                try:
                    off, lim = int(q("offset", "0") or 0), int(q("limit", "120") or 120)
                except ValueError:
                    raise ValidationError("Offset and limit are whole numbers.")
                return self.send_json(grid(
                    q("path"), q("flat") == "1", q("sort") or "name", q("printed") or "any", split("format"),
                    q("source"), split("tag"), q("q"), show_hidden, off, lim, printed_by_path(),
                    q("can") or "any", canprint.check))
            if u.path == "/api/canprint":
                return self.send_json(canprint.one(q("path"), q("plate")))
            if u.path == "/api/versions":
                if q("path"):
                    return self.send_json(versions.family(q("path"), path_exists, printed_by_path()))
                return self.send_json(versions.overview(path_exists, printed_by_path()))
            if u.path == "/api/similar":
                return self.send_json(similar.similar(q("path"), show_hidden))
            if u.path == "/api/search":
                snap = get_index()
                return self.send_json({"results": catalogs.search(q("q"), show_hidden, q("scope")), "indexed": len(snap.entries)})
            if u.path == "/api/catalogs":           # the catalog view: every catalog, with the rules' tags
                tag = '"' + catalogs.view_stamp(show_hidden) + '"'       # a big answer: sent again only when it changed
                if self.headers.get("If-None-Match") == tag:
                    return self.send_bytes(b"", "application/json", "private, no-cache", status=304, extra={"ETag": tag})
                return self.send_bytes(catalogs.view(show_hidden), "application/json", "private, no-cache", extra={"ETag": tag})
            if u.path == "/api/catalogs/one":       # one catalog's page: parts, attachments, notes, history
                return self.send_json(catalogs.get_catalog(q("id"), show_hidden))
            if u.path == "/api/catalogs/cards":     # cards for some ids, or every folder and hand-made catalog
                return self.send_json({"cards": catalogs.cards(qs.get("id") or None), "count": catalogs.count()})
            if u.path == "/api/catalogs/of":        # the catalog a file belongs to
                return self.send_json({"path": q("path"), "catalog": catalogs.catalog_of(q("path"))})
            if u.path == "/api/catalogs/suggest":   # a folder's files, to review before it becomes a catalog
                if q("files"):
                    return self.send_json(catalogs.suggest_name(qs.get("files", [])))
                return self.send_json(catalogs.suggest(q("path")))
            if u.path == "/api/catalogs/cover":
                return self.send_file(catalogs.cover_path(q("id")), "image/jpeg", {})
            if u.path == "/api/tags":
                if q("path"):
                    out = tags.tags_of(q("path"), get_index().catalog)
                    return self.send_json(dict(out, description=descriptions.get(out["path"])))
                ov = tags.overlay(get_index())
                return self.send_json({"tags": ov.counts, "orphaned": tags.orphaned()["tags"]})
            if u.path == "/api/credits":        # creator and licence: one subject, or the pick list and what is in use
                if q("path") or q("catalog"):
                    return self.send_json(credits.credit_of(q("path"), q("catalog")))
                return self.send_json(credits.summary(get_index()))
            if u.path == "/api/description":
                return self.send_json({"path": q("path"), "text": descriptions.get(q("path"))})
            if u.path == "/api/ai":
                return self.send_json(aisuggest.status())
            if u.path == "/api/filament-list":     # the shared public filament list (SpoolmanDB), searched here
                return self.send_json(filamentdb.listing(q("q"), q("limit")))
            if u.path == "/api/hidden":
                return self.send_json(tags.hidden_public())
            if u.path == "/api/gcode":         # a G-code file's facts (time, filament, layer, nozzle, printer)
                return self.send_json({"path": q("path"), "facts": gcode_facts(q("path"))})
            if u.path == "/api/spool-label":
                site = settings.site_url()
                if not site:
                    raise ValidationError("Give this site's address first, so the code knows where to go.")
                code = q("code")
                spool = spoollabel.find(code, spool_rows()[0])
                if q("format") == "check":
                    return self.send_json({"lost": spoollabel.lost(spool)})
                body, ctype = spoollabel.render(spool, spoollabel.link(site, code),
                                                q("size") or "50x30", q("format") or "png")
                name = f"spool-label-{code}.{ctype.rsplit('/', 1)[-1]}"
                return self.send_bytes(body, ctype, extra={"Content-Disposition": f'inline; filename="{name}"'})
            if u.path == "/api/filaments/prints":     # the prints one spool made, newest first
                return self.send_json({"prints": spool_prints(q("line"), q("hex"))})
            if u.path == "/api/filaments":
                return self.send_json(self._filaments(*FILAMENT_STORE.parse()))
            if u.path == "/api/filaments/match":    # the spool for each file colour, in the order asked
                rows = spool_rows()[0]
                return self.send_json({"matches": [spoolmatch.spool_for_colour(h, rows)
                                                   for h in q("hex").split(",")[:64]]})
            if u.path == "/api/wishes":
                return self.send_json({"on": wishes.is_on(), "wishes": wishes.listing()})
            if u.path == "/api/queue":
                out = q_list()
                ag = self.agent()
                if ag is not None:
                    out["me"] = ag["id"]        # a helper learns which requests are its own
                    if "worker=1" in (u.query or ""):
                        touch_ask_heartbeat(ag)
                        out = dict(q_list(), me=ag["id"])
                return self.send_json(out)
            m = _RE_Q_AGAIN.match(u.path)
            if m:
                return self.send_json(q_again(m.group(1)))
            if u.path == "/api/queue/history":
                return self.send_json(q_history(q("from"), q("to")))
            if u.path == "/api/queue/history.csv":
                return self.send_bytes(history_csv(q("from"), q("to")), "text/csv; charset=utf-8", "no-store",
                                       extra={"Content-Disposition": "attachment; filename=print-history.csv"})
            m = _RE_Q_LIST_CSV.match(u.path)
            if m:
                fname, body = list_csv(m.group(1))
                return self.send_bytes(body, "text/csv; charset=utf-8", "no-store", extra={
                    "Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(fname)})
            if u.path == "/api/queue/history.pdf":
                fname, body = printsheet.history_pdf(q("from"), q("to"))
                return self.send_bytes(body, "application/pdf", "no-store", extra={
                    "Content-Disposition": "attachment; filename=" + fname})
            m = _RE_Q_LIST_PDF.match(u.path)
            if m:
                fname, body = printsheet.list_pdf(m.group(1))
                return self.send_bytes(body, "application/pdf", "no-store", extra={
                    "Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(fname)})
            if u.path == "/api/settings":
                return self.send_json(settings.public())
            if u.path == "/api/proposals":         # what assistants and helpers asked to change; a person's page
                if self.agent() is not None:
                    raise ForbiddenError("Approvals are for a person on the site, not for an agent.", code="agent_not_allowed")
                return self.send_json(proposals.listing(q("state")))
            if u.path == "/api/presets":
                cat = profiles.catalog(settings.presets())
                if q("resolve"):
                    cat["resolved"] = profiles.resolve(q("resolve"), saved_presets=settings.presets())
                return self.send_json(cat)
            if u.path == "/api/move/targets":
                return self.send_json(mover.targets(q("q"), q("for")))
            if u.path == "/api/uploads":
                return self.send_json(uploads())
            if u.path == "/api/filing/learned":
                return self.send_json(learned_rules())
            if u.path.startswith(("/api/backup", "/api/files.csv")) and backup.handle_get(
                    self, u.path, q, SECURITY_HEADERS, lambda: _heavy_limiter.check(self._client_ip())):
                return None
            if timelapse.handle_get(self, u.path, lambda: _heavy_limiter.check(self._client_ip())) or notify.handle_get(self, u.path):
                return None
            if u.path == "/api/recent":
                return self.send_json({"items": recent(show_hidden)})
            if u.path == "/api/catalog":
                body = get_index().catalog_json
                if not os.path.isfile(settings.catalog_rules_file()):     # no rules yet: the page offers the starter
                    body = b'{"rules": false, ' + body[1:]
                return self.send_bytes(body, "application/json", "no-cache")
            if u.path == "/api/history":
                return self.send_json({"items": history_for(q("path"))})
            if u.path == "/api/collections":
                return self.send_json(tags.mark_collections(c_view(COLL_STORE.load(), show_hidden), show_hidden))
            if u.path == "/api/firstrun":
                return self.send_json(firstrun())
            # With no printer address nothing below asks the network: the page learns there is no printer.
            if u.path == "/api/health":         # is the site up, and how much memory it holds
                rss, peak = mem_mb()
                return self.send_json({"ok": True, "rss_mb": rss, "peak_mb": peak})
            if u.path == "/api/printer":
                if not PRINTER_URL:
                    return self.send_json(dict(page_versions(), state="offline", configured=False))
                return self.send_json(dict(printer_status(), configured=True, care=care.due()))
            if u.path == "/api/care":
                return self.send_json(care.view())
            if u.path == "/api/printer/history":
                if not PRINTER_URL:
                    return self.send_json({"configured": False, "jobs": []})
                return self.send_json(dict(printer_history(), configured=True))
            m = _RE_HEAD_SPOOLS.match(u.path)
            if m:
                return self.send_json(headspool.pick_list(self._printer_heads(), int(m.group(1)), spool_rows()[0], q("q")))
            if u.path == "/api/printer/cam":
                if not PRINTER_URL:
                    return self.send_json({"error": "No printer is set up.", "code": "no_printer"}, 404)
                try:
                    return self.send_bytes(printer_cam(), "image/jpeg", "no-store")
                except Exception:
                    return self.send_json({"error": "Camera frame is not available right now.", "code": "camera_unavailable"}, 503)
            if u.path == "/api/ar":
                return self.send_json(ar_status(q("key")))
            if u.path == "/api/estimate":
                return self.send_json(estimate_get(q("id"), q("path"), q("plate")))
            if u.path == "/api/check":
                return self.send_json(printcheck.check(q("path"), q("scale", "100")))
            m = _RE_AR_FILE.match(u.path)
            if m:
                key, ext = m.group(1), m.group(2)
                p = ar_path(key, ext)
                if not os.path.exists(p):
                    raise NotFound(u.path)
                ctype = "model/gltf-binary" if ext == "glb" else "model/vnd.usdz+zip"
                return self.send_file(p, ctype, {"Content-Disposition": f"inline; filename=model.{ext}"})
            m = _RE_PHOTO_FILE.match(u.path)
            if m:
                p = os.path.join(PHOTO_DIR, m.group(1) + ".jpg")
                if not os.path.isfile(p):
                    raise NotFound(u.path)
                return self.send_file(p, "image/jpeg", {})
            if u.path == "/thumb":
                return send_thumb(self, q("path"), q("v"))
            if u.path == "/api/plates":
                return self.send_json(plates.listing(q("path")))
            if u.path == "/api/plates/picture":
                return self.send_bytes(plates.picture(q("path"), q("plate")), "image/png", "private, max-age=86400")
            if u.path == "/mesh":
                # revalidated on every open: a file replaced in place must never show its old mesh
                # (was max-age=86400 with no version in the address)
                try:
                    import hashlib
                    from library import version_of
                    tag = '"' + hashlib.sha1(f'{q("path")}|{version_of(q("path").strip("/"))}|{q("max")}|{q("plate")}'.encode()).hexdigest() + '"'
                except Exception:
                    tag = ""
                if tag and self.headers.get("If-None-Match") == tag:
                    return self.send_bytes(b"", "application/octet-stream", "private, no-cache", status=304, extra={"ETag": tag})
                body = make_mesh(q("path"), q("max") or MAX_FACES, q("plate"))
                return self.send_bytes(body, "application/octet-stream", "private, no-cache", extra={"ETag": tag} if tag else None)
            if u.path == "/api/nameplate/mesh":
                body = nameplate.draft_mesh(q("key"), q("max") or MAX_FACES)
                return self.send_bytes(body, "application/octet-stream", "private, max-age=3600")
            if u.path == "/api/nameplate/printers":
                status, out = nameplate.api_printers()
                return self.send_json(out, status)
            if u.path == "/api/nameplate/fonts":
                status, out = platefonts.api_fonts()
                return self.send_json(out, status)
            if u.path == "/api/nameplate/fontfile":
                try:
                    body = platefonts.font_bytes(q("id"), platettf.DEFAULT_FONT)
                except platefonts.LetterError as e:
                    return self.send_json({"error": str(e)}, 404)
                return self.send_bytes(body, "font/ttf", "private, max-age=86400")
            if u.path == "/api/nameplate/icons":
                status, out = nameplate.api_nameplate_icons()
                return self.send_json(out, status)
            if u.path == "/api/nameplate/glyphs":     # a font's letters as outlines, which the page builds tags from
                try:
                    status, out = platefonts.api_glyphs(q("id"), q("more") == "1", platettf.DEFAULT_FONT)
                except platefonts.LetterError as e:
                    return self.send_json({"error": str(e)}, 404)
                return self.send_bytes(json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode(),
                                       "application/json", "private, max-age=86400")
            if u.path == "/api/nameplate/qr":
                status, out = nameplate.api_qr(q("text"))
                return self.send_json(out, status)
            if u.path == "/api/nameplate/stl":
                _heavy_limiter.check(self._client_ip())
                body, fname = nameplate.draft_stl(q("key"), q("name"))
                return self.send_bytes(body, "model/stl", extra={
                    "Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(fname)}"})
            if u.path == "/api/nameplate/draft":
                p, dl_name = nameplate.draft_download(q("key"), q("name"))
                return self.send_file(
                    p,
                    "model/3mf",
                    {"Content-Disposition": f"attachment; filename*=UTF-8''{urllib.parse.quote(dl_name)}"},
                )
            if u.path.endswith(".usdz") and u.path.startswith("/ar"):
                body = make_usdz(q("path"), q("scale", "100"), q("c"))
                name = os.path.splitext(q("path").rsplit("/", 1)[-1])[0] + ".usdz"
                return self.send_bytes(
                    body,
                    "model/vnd.usdz+zip",
                    "private, max-age=3600",
                    extra={"Content-Disposition": f"inline; filename*=UTF-8''{urllib.parse.quote(name)}"},
                )
            if u.path == "/api/refs":
                return self.send_json(refs_list(q("path")))
            if u.path == "/api/bundle":
                body, fname = refs_bundle(q("path"))
                return self.send_bytes(
                    body,
                    "application/zip",
                    "no-store",
                    extra={"Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(fname)},
                )
            if u.path == "/raw":
                rel = q("path")
                name = rel.rsplit("/", 1)[-1]
                ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
                kind = file_kind(name)
                disp = "inline" if ext_of(name) in IMAGE_EXT or kind in ("pdf", "text") else "attachment"
                disk, inner = resolve(rel)
                in_pack = inner not in (None, "")
                if kind == "video" and settings.pack_videos():
                    disp, ctype = "inline", VIDEO_TYPES[ext_of(name)]
                elif kind == "video" and in_pack:
                    return self.send_json({"error": "Videos in packs are off; turn them on in Setup."}, 404)
                extra = {"Content-Disposition": f"{disp}; filename*=UTF-8''{urllib.parse.quote(name)}"}
                if kind == "pdf":
                    ctype = "application/pdf"
                if kind == "text":       # read in the site: at most TEXT_MAX, cut at a line with a note
                    body, more = read_head(rel, TEXT_MAX)
                    if more:
                        body = body[:TEXT_MAX - len(TEXT_CUT)]
                        body = body[:body.rfind(b"\n") + 1] or body
                        body += TEXT_CUT
                    return self.send_bytes(body, "text/plain; charset=utf-8", "private, max-age=3600", extra=extra)
                if disp == "inline" and kind == "video":
                    return self.send_ranged(unpacked(rel) if in_pack else disk, ctype, extra)
                if inner in (None, "") and os.path.isfile(disk):
                    return self.send_file(disk, ctype, extra)
                return self.send_bytes(read_bytes(rel), ctype, "private, max-age=3600", extra=extra)
            if u.path.startswith("/docs/"):     # Help: the guide's pages and pictures, read inside the site
                return self.docs(u.path[len("/docs/"):])
            return assets.serve(self, u.path, u.query)

        return self.guarded(go)

    def docs(self, rel):
        """A page (.md) or picture of the guide in docs/ (beside app/ in a checkout, or app/docs in an image)."""
        p = posixpath.normpath(urllib.parse.unquote(rel)).lstrip("/")
        app_dir = os.path.dirname(STATIC)
        for base in (os.path.join(app_dir, "docs"), os.path.join(app_dir, "..", "docs")):
            base = os.path.realpath(base)
            full = os.path.realpath(os.path.join(base, p))
            if full.startswith(base + os.sep) and os.path.isfile(full) and full.lower().endswith((".md", ".png", ".jpg", ".webp")):
                with open(full, "rb") as f:
                    body = f.read()
                ctype = "text/markdown; charset=utf-8" if full.endswith(".md") else mimetypes.guess_type(full)[0]
                return self.send_bytes(body, ctype, "no-cache")
        raise NotFound("/docs/" + p)


def main():
    mimetypes.add_type("image/webp", ".webp")
    mimetypes.add_type("application/manifest+json", ".webmanifest")

    threading.Thread(target=indexer, daemon=True).start()
    threading.Thread(target=filer_loop, daemon=True).start()
    threading.Thread(target=printer_watch, args=(q_change,), daemon=True).start()
    threading.Thread(target=finish_cam, args=(q_photo,), daemon=True).start()
    threading.Thread(target=backup.backup_loop, daemon=True).start()
    resume_sends()
    if os.environ.get("PRINTS_WARM", "1") == "1":
        threading.Thread(target=warmer, daemon=True).start()

    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.daemon_threads = True
    if not DEMO_READONLY:      # a wish is something saved, and the look-only demo saves nothing
        wishserver.start(wishserver.make_handler(Handler, _wish_limiter, send_thumb))

    def _shutdown(signum, _frame):
        log(f"received signal {signum}, shutting down")
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    if DEMO:
        log("demo mode is on (SPOOLDOG_DEMO): a made-up library from the cache; PRINTS_ROOT and PRINTS_DATA are not used")
    log(f"prints on :{PORT}, root {ROOT}, queue in {DATA}")
    try:
        srv.serve_forever()
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
