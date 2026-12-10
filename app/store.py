"""Thread-safe, mtime-cached persistence layer for queue.json, collections.json, and Filaments.md."""
import copy
import json
import os
import re
import shutil
import threading

from config import CACHE, DATA, DEMO, FILAMENT_FILE, HEX_RE, ROOT, ValidationError, log

FIL_COLS = ("colour", "hex", "material", "finish", "brand", "spool", "status", "notes")


def atomic_write_text(path, text):
    """Write text atomically using a PID+thread-unique temp file and clean up on failure."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


class JsonStore:
    """Thread-safe JSON file store with mtime-validated in-memory cache and atomic saves."""

    def __init__(self, path, default_factory):
        self.path = path
        self._default_factory = default_factory
        self.lock = threading.RLock()
        self._sig = None
        self._cache = None

    def _stat_sig(self):
        try:
            st = os.stat(self.path)
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return None

    def load(self):
        """Return a deep copy of the stored JSON object, using the cache if unchanged on disk."""
        with self.lock:
            sig = self._stat_sig()
            if sig is None:
                self._sig = None
                self._cache = None
                return self._default_factory()
            if self._cache is not None and sig == self._sig:
                return copy.deepcopy(self._cache)
            try:
                with open(self.path, encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError("JSON root must be an object")
            except FileNotFoundError:
                self._sig = None
                self._cache = None
                return self._default_factory()
            except (OSError, ValueError) as e:
                log(f"store read error ({self.path}): {e}")
                if self._cache is not None:
                    return copy.deepcopy(self._cache)
                return self._default_factory()
            self._sig = sig
            self._cache = data
            return copy.deepcopy(data)

    def save(self, data):
        """Atomically persist data to disk and update the in-memory cache."""
        with self.lock:
            text = json.dumps(data, indent=1, ensure_ascii=False)
            atomic_write_text(self.path, text)
            self._cache = copy.deepcopy(data)
            self._sig = self._stat_sig()

    def mutate(self, fn):
        """Run fn(data) atomically under the store lock; saves and returns fn's return value."""
        with self.lock:
            data = self.load()
            result = fn(data)
            self.save(data)
            return result

    def mtime_ms(self):
        try:
            return int(os.stat(self.path).st_mtime * 1000)
        except OSError:
            return None



def split_hex(cell):
    """A Hex cell -> (hex, second hex or None). "rainbow" stays as it is; "#AAAAAA/#BBBBBB" is a dual-colour
    spool (its first colour is what everything that needs one colour uses). (None, None) when it is not a colour."""
    t = (cell or "").strip()
    if t.lower() == "rainbow":
        return "rainbow", None
    parts = [("#" + x.strip().lstrip("#")).upper() for x in re.split(r"[/+]", t) if x.strip()]
    if not parts or len(parts) > 2 or not all(HEX_RE.match(x) for x in parts):
        return None, None
    return parts[0], (parts[1] if len(parts) == 2 else None)


class FilamentStore:
    """mtime-cached parser and locked row editor for 3D Printing/Filaments.md."""

    def __init__(self, root_dir=ROOT, rel_file=FILAMENT_FILE):
        self.path = os.path.join(root_dir, rel_file)
        self.rel_file = rel_file
        self.lock = threading.Lock()
        self._sig = None
        self._rows = None
        self._mtime = None

    def parse(self):
        """Return (rows_copy, mtime_sec) for Filaments.md, cached by (mtime_ns, size)."""
        with self.lock:
            try:
                st = os.stat(self.path)
                sig = (st.st_mtime_ns, st.st_size)
            except OSError:
                self._sig = None
                self._rows = None
                self._mtime = None
                return [], None
            if self._rows is not None and sig == self._sig:
                return [dict(r) for r in self._rows], self._mtime
            try:
                with open(self.path, encoding="utf-8") as f:
                    text = f.read()
            except OSError:
                return [], None
            rows, header = [], None
            for ln, line in enumerate(text.splitlines()):
                line = line.strip()
                if not (line.startswith("|") and line.endswith("|")):
                    continue
                cells = [c.strip() for c in line[1:-1].split("|")]
                if all(set(c) <= set("-: ") for c in cells):
                    continue
                if header is None:
                    header = [c.lower().split(" /")[0].strip() for c in cells]
                    continue
                row = dict(zip(header, cells))
                row["hex"], hx2 = split_hex(row.get("hex", ""))
                if row["hex"] is None:
                    continue
                if hx2:
                    row["hex2"] = hx2
                row["line"] = ln
                row["out"] = bool(
                    re.match(r"^(out|empty|used up|gone)", (row.get("status") or row.get("left") or "").lower())
                )
                rows.append(row)
            self._sig = sig
            self._rows = rows
            self._mtime = int(st.st_mtime)
            return [dict(r) for r in rows], self._mtime

    def edit(self, body):
        """Add, change, or remove one row in Filaments.md in place (keeps the same file, so a sync client sees an edit, not a new file)."""
        op = body.get("op")
        with self.lock:
            # Force a fresh read under lock for optimistic concurrency validation
            self._sig = None
            try:
                with open(self.path, encoding="utf-8") as f:
                    raw = f.read()
            except OSError:
                raise ValidationError("Could not read Filaments.md.")
            lines = raw.split("\n")
            rows = self._parse_lines(lines)
            cur = None
            if op in ("save", "delete"):
                was = body.get("was") or {}
                cur = next((r for r in rows if r["line"] == body.get("line")), None)
                if cur is None or cur.get("colour") != was.get("colour") or cur.get("hex") != was.get("hex"):
                    raise ValidationError("The filament list changed in the meantime. Reload and try again.")
            if op in ("add", "save"):
                r = body.get("row") or {}
                if not isinstance(r, dict):
                    raise ValidationError("Invalid spool details.")
                cell = lambda k: re.sub(r"[|\r\n]+", " ", str(r.get(k, ""))).strip()[:120]  # noqa: E731
                hx, _ = split_hex(cell("hex"))
                if hx is None:
                    raise ValidationError("Pick a colour for this spool.")
                if hx != "rainbow" and cell("hex2"):
                    hx2, _ = split_hex(cell("hex2"))
                    if hx2 in (None, "rainbow"):
                        raise ValidationError("Pick the second colour for this spool.")
                    hx = hx + "/" + hx2
                if not cell("colour"):
                    raise ValidationError("Give this spool a colour name.")
                vals = {k: cell(k) for k in FIL_COLS}
                vals["hex"] = hx
                vals["material"] = vals["material"] or "PLA"
                vals["finish"] = vals["finish"] or "plain"
                vals["status"] = vals["status"] if vals["status"] in ("have", "unopened", "out") else "have"
                text = "| " + " | ".join(vals[k] for k in FIL_COLS) + " |"
                if op == "save":
                    lines[cur["line"]] = text
                else:
                    if not rows:
                        raise ValidationError("Filaments.md has no table to add to.")
                    lines.insert(max(x["line"] for x in rows) + 1, text)
            elif op == "delete":
                del lines[cur["line"]]
            else:
                raise ValidationError("Unknown filament change.")
            with open(self.path, "w", encoding="utf-8") as f:  # in place: same inode for sync clients
                f.write("\n".join(lines))
            self._sig = None
        return self.parse()

    @staticmethod
    def _parse_lines(lines):
        rows, header = [], None
        for ln, line in enumerate(lines):
            s = line.strip()
            if not (s.startswith("|") and s.endswith("|")):
                continue
            cells = [c.strip() for c in s[1:-1].split("|")]
            if all(set(c) <= set("-: ") for c in cells):
                continue
            if header is None:
                header = [c.lower().split(" /")[0].strip() for c in cells]
                continue
            row = dict(zip(header, cells))
            row["hex"], hx2 = split_hex(row.get("hex", ""))
            if row["hex"] is None:
                continue
            if hx2:
                row["hex2"] = hx2
            row["line"] = ln
            rows.append(row)
        return rows


# Singletons + legacy queue migration
QUEUE_FILE = os.path.join(DATA, "queue.json")
_OLD_QUEUE = os.path.join(CACHE, "data", "queue.json")
if not DEMO and DATA != os.path.dirname(_OLD_QUEUE) and os.path.exists(_OLD_QUEUE) and not os.path.exists(QUEUE_FILE):
    try:
        shutil.move(_OLD_QUEUE, QUEUE_FILE)
    except OSError:
        pass

COLL_FILE = os.path.join(DATA, "collections.json")

DEFAULT_LIST = "main"


def queue_v2(data):
    """Version 2 of queue.json: named lists, every item in one. An old single queue becomes the default list."""
    lists = data.get("lists")
    if not isinstance(lists, list) or not lists:
        data["lists"] = lists = [{"id": DEFAULT_LIST, "name": "Queue", "due": None}]
    ids = {lst.get("id") for lst in lists}
    for it in data.setdefault("items", []):
        if it.get("list") not in ids:
            it["list"] = lists[0]["id"]
        it.setdefault("copies_done", 0)
    data["version"] = 2
    return data


class QueueStore(JsonStore):
    """queue.json, always read as version 2. An older file is copied beside it once, then rewritten in place."""

    def load(self):
        with self.lock:
            data = super().load()
            if data.get("version", 1) < 2 and self._sig is not None:
                old = self.path[:-len(".json")] + ".v1.json"
                if not os.path.exists(old):
                    try:
                        shutil.copy2(self.path, old)
                    except OSError:
                        pass
                data = queue_v2(data)
                self.save(data)
                return data
            return queue_v2(data)


QUEUE_STORE = QueueStore(QUEUE_FILE, lambda: {"version": 2, "items": []})
COLL_STORE = JsonStore(
    COLL_FILE,
    lambda: {"version": 1, "collections": [{"id": "fav", "name": "Favourites", "items": []}]},
)
FILAMENT_STORE = FilamentStore()
