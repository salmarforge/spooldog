"""Slice estimates via a self-hosted PancakeSlicer server (/api/v1/).

Optional alternative to the folder-drop slicer helper: Spooldog uploads the
model bytes (content-addressed by SHA-256), asks PancakeSlicer for a planar
batch slice, and caches the resulting grams and minutes in <CACHE>/estimates/.
Never sends anything to a printer and never starts a print.
"""
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import numpy as np

from config import log

PROFILES = ("standard", "minis", "minis02", "draft", "everyday", "strong", "fine")
HEALTH_TTL = 10.0
PROFILE_TTL = 60.0
ERROR_TTL = 86400.0
SLICE_TIMEOUT = 600.0
WAIT_SECONDS = 15
TERMINAL_STATES = frozenset({"done", "failed", "cancelled", "interrupted", "stale"})
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def stl_bytes(tris) -> bytes:
    """Binary STL bytes from a (n, 3, 3) float32 triangle array."""
    t = np.asarray(tris, dtype=np.float32).reshape(-1, 3, 3)
    rec = np.zeros(len(t), dtype=[("n", "<f4", (3,)), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["v"] = t
    return b"spooldog estimate".ljust(80, b"\0") + np.uint32(len(t)).tobytes() + rec.tobytes()


def _safe_filename(name: str, default_ext: str) -> str:
    base = os.path.basename(str(name or "").replace("\\", "/"))
    stem, ext = os.path.splitext(base)
    ext = ext.lower() if ext.lower() in (".stl", ".3mf", ".obj") else default_ext
    stem = _SAFE_NAME_RE.sub("_", stem).strip("._")[:120] or "model"
    return stem + ext


def _write_atomic(path: str, obj: dict):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def _error_text(body: bytes, fallback: str) -> str:
    try:
        d = json.loads(body.decode("utf-8", errors="replace"))
        if isinstance(d, dict):
            msg = d.get("detail") or d.get("error") or d.get("message")
            if msg:
                return str(msg)[:240]
    except ValueError:
        pass
    text = body.decode("utf-8", errors="replace").strip()
    return (text or fallback)[:240]


class PancakeSlicer:
    """Client for PancakeSlicer's /api/v1/ slicing endpoints (estimates only)."""

    def __init__(
        self,
        url: str,
        cache_dir: str,
        root_dir: str,
        token: str = "",
        printer: str = "",
        printer_hint: str = "",
        process: str = "",
        process_minis: str = "",
        filament: str = "",
        max_concurrent: int = 2,
    ):
        self.url = (url or "").strip().rstrip("/")
        self.cache_dir = os.path.join(cache_dir, "estimates")
        self.root_dir = os.path.realpath(root_dir)
        self.token = (token or "").strip()
        self.printer = (printer or "").strip()
        self.printer_hint = (printer_hint or "").strip()
        self.process = (process or "").strip()
        self.process_minis = (process_minis or "").strip()
        self.filament = (filament or "").strip()

        self._lock = threading.Lock()
        self._health = (0.0, False)
        self._printers_doc = (0.0, None)
        self._inflight = {}          # jid -> {"queued_ahead": int, "t0": float}
        self._sem = threading.Semaphore(max(1, int(max_concurrent)))

    def configured(self) -> bool:
        return bool(self.url)

    def supports_send(self) -> bool:
        return False

    def label(self) -> str:
        return "PancakeSlicer"

    def _headers(self, extra=None) -> dict:
        h = {"Accept": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        if extra:
            h.update(extra)
        return h

    def _req(self, method: str, path: str, body=None, headers=None, timeout: float = 15.0):
        """Perform an HTTP request and return (status, raw_bytes)."""
        data = None
        hdrs = self._headers(headers)
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, (bytes, bytearray)):
            data = bytes(body)
        req = urllib.request.Request(self.url + path, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            err_body = e.read()
            raise RuntimeError(_error_text(err_body, f"slicer returned HTTP {e.code}")) from e
        except urllib.error.URLError as e:
            raise RuntimeError(f"could not reach PancakeSlicer: {e.reason}") from e
        except TimeoutError as e:
            raise RuntimeError("PancakeSlicer did not answer in time") from e

    def available(self) -> bool:
        if not self.url:
            return False
        now = time.monotonic()
        with self._lock:
            ts, ok = self._health
            if now - ts < HEALTH_TTL:
                return ok
        ok = False
        try:
            st, _ = self._req("GET", "/healthz", timeout=3.0)
            ok = 200 <= st < 300
        except Exception:
            ok = False
        with self._lock:
            self._health = (time.monotonic(), ok)
        return ok

    def _cache_path(self, jid: str) -> str:
        return os.path.join(self.cache_dir, jid + ".json")

    def _read_cache(self, jid: str):
        p = self._cache_path(jid)
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return None
        if not isinstance(d, dict):
            return None
        if not d.get("ok"):
            failed_at = float(d.get("failed_at") or 0)
            if failed_at and time.time() - failed_at > ERROR_TTL:
                try:
                    os.remove(p)
                except OSError:
                    pass
                return None
        return d

    def job_id(self, key: str, scale_pct: float, profile: str, overrides: dict | None = None, nozzle: float = 0.4) -> str:
        ov = json.dumps(overrides, sort_keys=True, separators=(",", ":")) if overrides else ""
        sig = (
            f"ps|{key}|{float(scale_pct):.3f}|{profile}|{float(nozzle):.2f}|{ov}|"
            f"{self.printer}|{self.process}|{self.process_minis}|{self.filament}"
        )
        return "ps-" + hashlib.sha1(sig.encode("utf-8")).hexdigest()

    def _fetch_printers(self) -> dict:
        now = time.monotonic()
        with self._lock:
            ts, cached = self._printers_doc
            if cached is not None and now - ts < PROFILE_TTL:
                return cached
        _, raw = self._req("GET", "/api/v1/printers", timeout=10.0)
        doc = json.loads(raw.decode("utf-8"))
        if not isinstance(doc, dict):
            doc = {}
        with self._lock:
            self._printers_doc = (time.monotonic(), doc)
        return doc

    @staticmethod
    def _live_library_printers(doc: dict) -> list[tuple[str, str]]:
        """Return [(id, name), ...] of live (non-archived, non-deleted) library printers."""
        lib = doc.get("library")
        out = []
        if isinstance(lib, dict):
            for pid in sorted(lib):
                rec = lib[pid]
                if isinstance(rec, dict) and not rec.get("archived") and not rec.get("deleted"):
                    out.append((str(rec.get("id") or pid), str(rec.get("name") or "")))
        elif isinstance(lib, list):
            for rec in lib:
                if isinstance(rec, dict) and not rec.get("archived") and not rec.get("deleted"):
                    pid = str(rec.get("id") or rec.get("name") or "")
                    if pid:
                        out.append((pid, str(rec.get("name") or "")))
        return out

    @staticmethod
    def _catalog_model_match(doc: dict, want: str) -> str:
        """Match a printer model name (e.g. 'Snapmaker U1') against PancakeSlicer's bundled catalog."""
        if not want:
            return ""
        wl = want.strip().lower()
        cat = doc.get("catalog")
        if not isinstance(cat, list):
            return ""
        for entry in cat:
            if not isinstance(entry, dict):
                continue
            cid = str(entry.get("id") or "").strip()
            if cid and cid.lower() == wl:
                return cid
        return ""

    def _pick_printer(self, nozzle: float = 0.4):
        """Resolve a printer reference for /api/v1/slices (library ID, variant name, or {printer_model, nozzle_diameter})."""
        nozzle_str = f"{round(float(nozzle), 2):g}"
        doc = None
        try:
            doc = self._fetch_printers()
        except Exception:
            if self.printer:
                return self.printer
            raise

        live = self._live_library_printers(doc)
        if self.printer:
            wl = self.printer.lower()
            for pid, pname in live:
                if pid.lower() == wl or (pname and pname.lower() == wl):
                    return pid
            model = self._catalog_model_match(doc, self.printer)
            if model:
                return {"printer_model": model, "nozzle_diameter": nozzle_str}
            return self.printer

        if live:
            return live[0][0]
        if self.printer_hint:
            model = self._catalog_model_match(doc, self.printer_hint)
            if model:
                return {"printer_model": model, "nozzle_diameter": nozzle_str}
        raise RuntimeError(
            "No printer is set up in PancakeSlicer. Add a printer there or set PRINTS_SLICER_PRINTER."
        )

    def _build_spec(
        self,
        digest: str,
        filename: str,
        profile: str,
        overrides: dict | None = None,
        nozzle: float = 0.4,
    ) -> dict:
        printer = self._pick_printer(nozzle=nozzle)
        spec = {
            "files": [{"name": filename, "sha256": digest}],
            "printer": printer,
            "output": "gcode",
            "force_planar": True,
            "priority": "batch",
        }
        proc = self.process_minis if profile in ("minis", "minis02", "fine") and self.process_minis else self.process
        if proc:
            spec["process"] = proc
        if self.filament:
            spec["filaments"] = [self.filament]
        if overrides:
            spec["settings"] = {str(k): str(v) for k, v in overrides.items()}
        elif profile == "minis" and not self.process_minis:
            spec["settings"] = {
                "layer_height": "0.12",
                "enable_support": "1",
                "support_type": "tree(auto)",
            }
        elif profile == "minis02" and not self.process_minis:
            spec["settings"] = {
                "layer_height": "0.08",
                "enable_support": "1",
                "support_type": "tree(auto)",
            }
        return spec

    def _upload_blob(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        need_upload = True
        try:
            _, raw = self._req("POST", "/api/v1/files/missing", {"sha256": [digest]}, timeout=15.0)
            info = json.loads(raw.decode("utf-8"))
            if isinstance(info, dict) and digest not in (info.get("missing") or []):
                need_upload = False
        except Exception:
            need_upload = True
        if need_upload:
            self._req(
                "PUT",
                f"/api/v1/files/{digest}",
                data,
                headers={"Content-Type": "application/octet-stream"},
                timeout=120.0,
            )
        return digest

    def _parse_view(self, view: dict, profile: str, is_project: bool) -> dict:
        state = str(view.get("state") or view.get("lifecycle_state") or "").lower()
        if state != "done":
            err = view.get("error") or view.get("detail") or f"slicer ended with state {state or 'unknown'}"
            return {"ok": False, "error": str(err)[:240], "failed_at": time.time()}
        res = view.get("result") or {}
        time_s = float(res.get("time_s") or 0)
        filaments = res.get("filament") or []
        per_g = [float(f.get("g") or 0) for f in filaments if isinstance(f, dict)]
        total_mm = sum(float(f.get("mm") or 0) for f in filaments if isinstance(f, dict))
        grams = round(sum(per_g), 1)
        minutes = round(time_s / 60.0, 1)
        if grams <= 0 or minutes <= 0:
            return {"ok": False, "error": "no grams/time in slicer output", "failed_at": time.time()}
        out = {
            "ok": True,
            "grams": grams,
            "minutes": minutes,
            "filament_m": round(total_mm / 1000.0, 2),
            "profile": "project" if is_project else profile,
            "sliced_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        if is_project:
            out["per_g"] = [round(x, 1) for x in per_g]
            out["colours"] = sum(1 for x in per_g if x > 0)
        return out

    def _run_slice(
        self,
        jid: str,
        data: bytes,
        filename: str,
        profile: str,
        is_project: bool,
        overrides: dict | None = None,
        nozzle: float = 0.4,
    ):
        try:
            with self._sem:
                t0 = time.monotonic()
                digest = self._upload_blob(data)
                spec = self._build_spec(digest, filename, profile, overrides=overrides, nozzle=nozzle)
                # One key per attempt: a retry after a failure must start a new slice, not get the old failed one back
                idem = f"{jid}-{int(time.time() * 1000)}"
                _, raw = self._req(
                    "POST",
                    "/api/v1/slices",
                    spec,
                    headers={"Idempotency-Key": idem, "Prefer": f"wait={WAIT_SECONDS}"},
                    timeout=WAIT_SECONDS + 30.0,
                )
                view = json.loads(raw.decode("utf-8"))
                remote_id = str(view.get("id") or "")
                state = str(view.get("state") or view.get("lifecycle_state") or "").lower()
                while state not in TERMINAL_STATES:
                    if not remote_id:
                        raise RuntimeError("PancakeSlicer did not return a slice job id")
                    if time.monotonic() - t0 > SLICE_TIMEOUT:
                        raise RuntimeError(f"slicer timed out after {int(SLICE_TIMEOUT // 60)} min")
                    qpos = int(view.get("queue_position") or 0)
                    with self._lock:
                        if jid in self._inflight:
                            self._inflight[jid]["queued_ahead"] = max(0, qpos - 1)
                    _, raw = self._req(
                        "GET",
                        f"/api/v1/slices/{urllib.parse.quote(remote_id, safe='')}?request=0",
                        headers={"Prefer": f"wait={WAIT_SECONDS}"},
                        timeout=WAIT_SECONDS + 30.0,
                    )
                    view = json.loads(raw.decode("utf-8"))
                    state = str(view.get("state") or view.get("lifecycle_state") or "").lower()
                res = self._parse_view(view, profile, is_project)
                if res.get("ok"):
                    log(f"pancakeslicer {jid[:8]} {res['profile']} {res['grams']}g {res['minutes']}m")
                else:
                    log(f"pancakeslicer {jid[:8]} error: {res.get('error')}")
        except Exception as e:
            res = {"ok": False, "error": (str(e) or type(e).__name__)[:240], "failed_at": time.time()}
            log(f"pancakeslicer {jid[:8]} error: {res['error']}")
        try:
            _write_atomic(self._cache_path(jid), res)
        except OSError as e:
            log(f"pancakeslicer cache write failed: {e}")
        finally:
            with self._lock:
                self._inflight.pop(jid, None)

    def _enqueue(
        self,
        jid: str,
        data: bytes,
        filename: str,
        profile: str,
        is_project: bool,
        overrides: dict | None = None,
        nozzle: float = 0.4,
    ) -> str:
        if self._read_cache(jid) is not None:
            return jid
        with self._lock:
            if jid in self._inflight:
                return jid
            self._inflight[jid] = {"queued_ahead": len(self._inflight), "t0": time.monotonic()}
        threading.Thread(
            target=self._run_slice,
            args=(jid, data, filename, profile, is_project, overrides, nozzle),
            daemon=True,
        ).start()
        return jid

    def submit(
        self,
        key: str,
        tris,
        scale_pct: float,
        profile: str,
        name: str,
        overrides: dict | None = None,
        nozzle: float = 0.4,
    ) -> str:
        if not overrides and profile not in PROFILES:
            raise ValueError(f"unknown profile {profile!r}")
        jid = self.job_id(key, scale_pct, profile, overrides=overrides, nozzle=nozzle)
        if self._read_cache(jid) is not None:
            return jid
        with self._lock:
            if jid in self._inflight:
                return jid
        t = np.asarray(tris, dtype=np.float32) * np.float32(float(scale_pct) / 100.0)
        # The mesh always goes up as STL bytes, so the name must say .stl whatever the source file was (3MF, OBJ, ...)
        stem = os.path.splitext(os.path.basename(str(name or "").replace("\\", "/")))[0]
        return self._enqueue(
            jid,
            stl_bytes(t),
            _safe_filename(stem + ".stl", ".stl"),
            profile,
            is_project=False,
            overrides=overrides,
            nozzle=nozzle,
        )

    def submit_project(self, key: str, relpath: str, name: str) -> str:
        jid = self.job_id(key, 100.0, "project")
        if self._read_cache(jid) is not None:
            return jid
        with self._lock:
            if jid in self._inflight:
                return jid
        full = os.path.realpath(os.path.join(self.root_dir, str(relpath or "").strip("/")))
        if not full.startswith(self.root_dir + os.sep) or not os.path.isfile(full):
            raise FileNotFoundError(relpath)
        with open(full, "rb") as f:
            data = f.read()
        return self._enqueue(jid, data, _safe_filename(name, ".3mf"), "standard", is_project=True)

    def result(self, job_id: str):
        if not job_id or "/" in job_id or job_id.startswith("."):
            return None
        cached = self._read_cache(job_id)
        if cached is not None:
            return {k: v for k, v in cached.items() if k != "failed_at"}
        with self._lock:
            cur = self._inflight.get(job_id)
            if cur is not None:
                return {"pending": True, "queued_ahead": cur["queued_ahead"]}
        # Check cache once more in case the worker finished between the two lookups
        cached = self._read_cache(job_id)
        if cached is not None:
            return {k: v for k, v in cached.items() if k != "failed_at"}
        return None
