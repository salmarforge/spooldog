"""Thread-safe, mtime-cached persistence layer for queue.json, collections.json, and Filaments.md."""
import copy
import errno
import json
import os
import re
import secrets
import shutil
import threading
import time

import costs
from config import CACHE, DATA, DEMO, FILAMENT_FILE, HEX_RE, ROOT, ValidationError, log

FIL_COLS = ("colour", "hex", "material", "finish", "brand", "spool", "status", "notes")
LEFT_COL = "left (g)"       # optional column: whole grams left on the spool; an empty cell means not known
LEFT_HEAD = "Left (g)"
EMPTY_COL = "empty (g)"     # optional column: what the spool weighs with nothing on it
EMPTY_HEAD = "Empty (g)"
FULL_COL = "full (g)"       # optional column: how much filament a new spool of this one holds
FULL_HEAD = "Full (g)"
TEMPS_COL = "temps"         # optional column: the maker's temperatures, "210 / 60" (nozzle / bed)
TEMPS_HEAD = "Temps"
WEIGHED_COL = "weighed"     # optional column: the day it was last put on the scale, and what that found
WEIGHED_HEAD = "Weighed"
OUT_COL = "out on"          # optional column: the day the spool ran out
OUT_HEAD = "Out on"
PRICE_COL = "price"         # optional column: what was paid, "24.99 / 1000 g"
PRICE_HEAD = "Price"
CODE_COL = "label code"    # optional column: what a printed label's QR code names the spool by
CODE_HEAD = "Label code"
LOW_G = 100                 # a spool with less than this many grams left is running low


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
                self._check(data)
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

    def _check(self, data):
        """ValueError when the file can be read but does not hold what this store keeps."""
        if not isinstance(data, dict):
            raise ValueError("JSON root must be an object")

    def save(self, data):
        """Atomically persist data to disk and update the in-memory cache."""
        with self.lock:
            text = json.dumps(data, indent=1, ensure_ascii=False)
            self._keep_damaged()
            atomic_write_text(self.path, text)
            self._cache = copy.deepcopy(data)
            self._sig = self._stat_sig()

    def _keep_damaged(self):
        """Before the file is replaced: one that could not be read (cut off, a typo from editing it by hand) still
        holds what was saved, so a copy of it stays beside the new one."""
        sig = self._stat_sig()
        if sig is None or sig == self._sig or not sig[1]:
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                self._check(json.load(f))
                return
        except ValueError:
            pass
        kept = f"{self.path}.damaged-{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(self.path, kept)
        log(f"store: {self.path} could not be read; kept as {kept}")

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



def read_list_text(path):
    """The filament list as text, however an editor saved it: UTF-8 with or without a mark, UTF-16, or Windows'
    own encoding."""
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16", "replace")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            # one bad byte in a UTF-8 list must not turn every other letter into Windows encoding
            utf8 = not raw.decode("utf-8-sig", "ignore").isascii()
            text = raw.decode("utf-8-sig" if utf8 else "cp1252", "replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def write_in_place(path, data):
    """Write over a file without emptying it first (same inode for sync clients); when that fails, as on a full
    disk, what it held is put back."""
    with open(path, "r+b" if os.path.exists(path) else "w+b", buffering=0) as f:
        old = f.read()

        def put(b):
            f.seek(0)
            view = memoryview(b)
            while view:
                view = view[f.write(view):]
            f.truncate()
            os.fsync(f.fileno())
        try:
            put(data)
        except OSError:
            put(old)
            raise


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


def left_grams(v):
    """A Left (g) cell or an API value -> whole grams (0 or more), or None when it is empty or not a number."""
    if v is None or isinstance(v, bool):
        return None
    t = re.sub(r"\s*g$", "", str(v).strip().lower()).replace(",", ".")
    try:
        return max(0, int(round(float(t)))) if t else None
    except (ValueError, OverflowError):
        return None


def size_grams(v):
    """A Spool size cell ("1 kg", "250 g x 4") -> the grams it holds, or None when it doesn't say."""
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(k?g)(?:\s*x\s*(\d+))?", str(v or "").strip().lower())
    if not m:
        return None
    return round(float(m[1].replace(",", ".")) * (1000 if m[2] == "kg" else 1) * int(m[3] or 1)) or None


def check_left(g, spool, full):
    """Refuses more grams left than the spool can hold. A new roll often weighs a little over its label: 10 % over is
    let through, and with no size written down only what no spool holds is refused."""
    holds = max(size_grams(spool) or 0, full or 0)
    if g > (holds * 1.1 if holds else 50000):
        what = f"this spool holds ({holds} g)" if holds else "any spool holds"
        raise ValidationError(f"{g} g left is more than {what}. Correct the grams left or the spool size.")


def temps_pair(v):
    """A Temps cell -> (nozzle °C, bed °C), each a whole number or None. "210 / 60" gives both; one number on its
    own is the nozzle; a part with no number in it is not known."""
    parts = [left_grams(x) for x in str(v or "").split("/")]
    while len(parts) < 2:
        parts.append(None)
    return parts[0], parts[1]


def temps_cell(nozzle, bed):
    """The Temps cell for those two temperatures ("" when neither is known)."""
    if nozzle is None and bed is None:
        return ""
    if nozzle is None:
        return f"? / {bed}"
    if bed is None:
        return str(nozzle)
    return f"{nozzle} / {bed}"


def day_text(v):
    """The day in an Out on or Weighed cell ('YYYY-MM-DD'), or None when it holds none."""
    m = re.search(r"\d{4}-\d{2}-\d{2}", str(v or ""))
    return m.group(0) if m else None


def weighed_value(v):
    """A Weighed cell -> {"on": "2026-12-21", "drift_g": -28} or None. The drift is what the weighing found
    against the amount the list held before it; a cell with only a day says nothing about it."""
    t = str(v or "").strip()
    on = day_text(t)
    if on is None:
        return None
    m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*g", t[t.find(on) + len(on):])
    return {"on": on, "drift_g": int(round(float(m.group(1)))) if m else None}


def weighed_cell(on, drift):
    """The Weighed cell for a weighing done on the day `on`, `drift` grams away from the amount listed (None: the
    list had no amount to compare with)."""
    return on if drift is None else f"{on} ({drift:+d} g)"


def _maker(row):
    return str(row.get("brand") or "").strip().lower()


def empty_weight(rows, row):
    """What an empty spool of this one's kind weighs, for a weighing: its own Empty (g), else the same maker's
    most recently weighed one. (grams, "spool" | "maker"), or (None, "") when neither has a number."""
    own = left_grams(row.get(EMPTY_COL))
    if own is not None:
        return own, "spool"
    maker = _maker(row)
    if not maker:
        return None, ""
    best = None
    for r in rows:
        if r is row or _maker(r) != maker or left_grams(r.get(EMPTY_COL)) is None:
            continue
        key = (str(day_text(r.get(WEIGHED_COL)) or ""), r.get("line") or 0)
        if best is None or key > best[0]:
            best = (key, left_grams(r.get(EMPTY_COL)))
    return (best[1], "maker") if best else (None, "")


def _cells(line):
    s = line.strip()
    return [c.strip() for c in s[1:-1].split("|")]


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
                text = read_list_text(self.path)
            except OSError:
                return [], None
            rows = self._parse_lines(text.splitlines())
            for row in rows:
                row["out"] = bool(
                    re.match(r"^(out|empty|used up|gone)", (row.get("status") or row.get("left") or "").lower())
                )
                row["left_g"] = left_grams(row.get(LEFT_COL))
                row["empty_g"] = left_grams(row.get(EMPTY_COL))
                row["full_g"] = left_grams(row.get(FULL_COL))
                row["nozzle_c"], row["bed_c"] = temps_pair(row.get(TEMPS_COL))
                row["weighed"] = weighed_value(row.get(WEIGHED_COL))
                row["out_on"] = day_text(row.get(OUT_COL))
                row["price"], row["price_g"] = costs.price_cell(row.get(PRICE_COL), row.get("spool"))
                row["per_g"] = costs.per_gram(row["price"], row["price_g"])
                row["low"] = row["left_g"] is not None and row["left_g"] < LOW_G
            for row in rows:      # the empty weight a weighing of this one can borrow
                g, src = empty_weight(rows, row)
                row["empty_hint"] = None if g is None else {"g": g, "from": src}
            self._sig = sig
            self._rows = rows
            self._mtime = int(st.st_mtime)
            return [dict(r) for r in rows], self._mtime

    def edit(self, body):
        """Add, change, weigh or remove one row in Filaments.md in place (keeps the same file, so a sync client
        sees an edit, not a new file). Returns (rows, mtime, what a weighing found or None)."""
        op = body.get("op")
        info = None
        with self.lock:
            # Force a fresh read under lock for optimistic concurrency validation
            self._sig = None
            if op == "add" and not os.path.exists(self.path):
                lines = []      # a new library has no list yet: the first spool starts it
            else:
                lines = self._read_lines()
            if op == "add" and self._header(lines)[0] is None:
                lines += self._new_table(lines)
            if op == "add" and not {"colour", "hex"} <= set(self._header(lines)[1]):
                raise ValidationError("Filaments.md has no table to add to.")    # the first table is something else
            rows = self._parse_lines(lines)
            cur = None
            if op in ("save", "delete", "weigh", "code"):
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
                if "left_g" in r:       # not sent (an older form): the amount stays as it is
                    g = left_grams(r["left_g"])
                    if g is None and r["left_g"] not in (None, ""):
                        raise ValidationError("Grams left is a whole number, or empty when not known.")
                    vals[LEFT_COL] = "" if g is None else str(g)
                    if g is not None:
                        self._add_column(lines, LEFT_COL, LEFT_HEAD)
                if "empty_g" in r:      # the same: not sent leaves the cell as it is, empty clears it
                    g = left_grams(r["empty_g"])
                    if g is None and r["empty_g"] not in (None, ""):
                        raise ValidationError("An empty spool's weight is a whole number of grams, or empty.")
                    vals[EMPTY_COL] = "" if g is None else str(g)
                    if g is not None:
                        self._add_column(lines, EMPTY_COL, EMPTY_HEAD)
                if "price" in r:        # not sent leaves the cell as it is, empty clears it
                    paid, grams = costs.money(r["price"]), left_grams(r.get("price_g"))
                    if paid is None and r["price"] not in (None, ""):
                        raise ValidationError("The price is a number, like 24.99, or empty.")
                    if paid is not None and not grams:
                        raise ValidationError("How many grams of filament did that price buy?")
                    vals[PRICE_COL] = "" if paid is None else f"{paid:.2f} / {grams} g"
                    if paid is not None:
                        self._add_column(lines, PRICE_COL, PRICE_HEAD)
                if "full_g" in r:       # what a new spool of this one holds; a new one starts with that much on it
                    g = left_grams(r["full_g"])
                    if g is None and r["full_g"] not in (None, ""):
                        raise ValidationError("A new spool's weight is a whole number of grams, or empty.")
                    vals[FULL_COL] = "" if g is None else str(g)
                    if g is not None:
                        self._add_column(lines, FULL_COL, FULL_HEAD)
                    if op == "add" and r.get("left_g") in (None, ""):
                        vals[LEFT_COL] = vals[FULL_COL]
                        if g is not None:
                            self._add_column(lines, LEFT_COL, LEFT_HEAD)
                if "left_g" in r or LEFT_COL in vals:
                    g = left_grams(vals.get(LEFT_COL))
                    if g is not None:
                        full = vals[FULL_COL] if FULL_COL in vals else cur and cur.get(FULL_COL)
                        check_left(g, vals["spool"], left_grams(full))
                if "nozzle_c" in r or "bed_c" in r:     # the maker's temperatures, sent as two numbers
                    temps = {k: left_grams(r.get(k)) for k in ("nozzle_c", "bed_c")}
                    for k in temps:
                        if r.get(k) not in (None, "") and temps[k] is None:
                            raise ValidationError("A temperature is a whole number of degrees, or empty.")
                    vals[TEMPS_COL] = temps_cell(temps["nozzle_c"], temps["bed_c"])
                    if temps["nozzle_c"] is not None or temps["bed_c"] is not None:
                        self._add_column(lines, TEMPS_COL, TEMPS_HEAD)
                if vals["status"] == "out":     # a spool saved as used up carries the day it ran out
                    self._add_column(lines, OUT_COL, OUT_HEAD)
                    vals[OUT_COL] = (day_text(cur.get(OUT_COL)) if cur else None) or time.strftime("%Y-%m-%d")
                elif cur is not None and day_text(cur.get(OUT_COL)):     # back in stock again: no longer ran out
                    vals[OUT_COL] = ""
                if op == "save":
                    lines[cur["line"]] = self._row_text(lines, rows, vals, _cells(lines[cur["line"]]))
                else:
                    end = self._header(lines)[0]
                    while end < len(lines) and lines[end].strip().startswith("|") and lines[end].strip().endswith("|"):
                        end += 1
                    end = max([end] + [x["line"] + 1 for x in rows])
                    lines.insert(end, self._row_text(lines, rows, vals, []))
            elif op == "weigh":
                gross = body.get("gross")
                g = left_grams(gross)
                if g is None or gross in (None, ""):
                    raise ValidationError("Put the weight off the scale in grams.")
                given = body.get("empty")
                empty = left_grams(given)
                if given not in (None, "") and empty is None:
                    raise ValidationError("An empty spool's weight is a whole number of grams.")
                if empty is None:
                    empty, _ = empty_weight(rows, cur)      # its own cell, else the same maker's
                if empty is None:
                    raise ValidationError("How much does the empty spool weigh?")
                if g < empty:
                    raise ValidationError("That is lighter than the empty spool, so nothing is left on it.")
                left, was_g = g - empty, left_grams(cur.get(LEFT_COL))
                info = {"left_g": left, "was_g": was_g, "drift_g": None if was_g is None else left - was_g}
                self._add_column(lines, LEFT_COL, LEFT_HEAD)
                self._add_column(lines, EMPTY_COL, EMPTY_HEAD)
                self._add_column(lines, WEIGHED_COL, WEIGHED_HEAD)
                vals = {LEFT_COL: str(left), EMPTY_COL: str(empty),
                        WEIGHED_COL: weighed_cell(time.strftime("%Y-%m-%d"), info["drift_g"])}
                lines[cur["line"]] = self._row_text(lines, rows, vals, _cells(lines[cur["line"]]))
            elif op == "code":      # the first label of a spool gives its row a code, which it keeps
                if not re.fullmatch(r"[0-9a-f]{6}", cur.get(CODE_COL) or ""):
                    taken = {r.get(CODE_COL) for r in rows}
                    code = secrets.token_hex(3)
                    while code in taken:
                        code = secrets.token_hex(3)
                    self._add_column(lines, CODE_COL, CODE_HEAD)
                    lines[cur["line"]] = self._row_text(lines, rows, {CODE_COL: code}, _cells(lines[cur["line"]]))
            elif op == "delete":
                del lines[cur["line"]]
            else:
                raise ValidationError("Unknown filament change.")
            self._write_lines(lines)
        return self.parse() + (info,)

    def take(self, pick, grams):
        """Take grams off one spool's Left (g), never below 0. pick(rows) chooses the spool from the parsed rows
        (each with left_g and out) or returns None. Returns (row, grams taken, left after) or None."""
        with self.lock:
            self._sig = None
            try:
                lines = self._read_lines()
            except ValidationError:
                return None
            rows = self._parse_lines(lines)
            for row in rows:
                row["left_g"] = left_grams(row.get(LEFT_COL))
                row["out"] = bool(re.match(r"^(out|empty|used up|gone)", (row.get("status") or row.get("left") or "").lower()))
                row["out_on"] = day_text(row.get(OUT_COL))       # the day it ran out, when the table keeps one
            row = pick(rows)
            if row is None or row.get("left_g") is None:
                return None
            left = max(0, row["left_g"] - int(round(grams)))
            took = row["left_g"] - left
            lines[row["line"]] = self._row_text(lines, rows, {LEFT_COL: str(left)}, _cells(lines[row["line"]]))
            self._write_lines(lines)
            self._sig = None
            return row, took, left

    def _read_lines(self):
        try:
            return read_list_text(self.path).split("\n")
        except OSError:
            raise ValidationError("Could not read Filaments.md.")

    def _write_lines(self, lines):
        try:
            write_in_place(self.path, "\n".join(lines).encode("utf-8"))
        except OSError as e:
            if e.errno in (errno.ENOSPC, errno.EDQUOT):
                raise ValidationError("The disk is full, so the filament list was not changed.")
            raise ValidationError("The filament list can't be changed here: this site can only read the library.")
        self._sig = None

    @staticmethod
    def _new_table(lines):
        """The lines that give a list without a table one, after whatever a person wrote in it."""
        top = [""] if any(x.strip() for x in lines) else ["# Filaments", ""]
        heads = [c.capitalize() for c in FIL_COLS]
        return top + ["| " + " | ".join(heads) + " |", "|" + "---|" * len(heads)]

    @staticmethod
    def _header(lines):
        """(index of the table's header line, its column keys), or (None, [])."""
        for ln, line in enumerate(lines):
            s = line.strip()
            if not (s.startswith("|") and s.endswith("|")):
                continue
            cells = _cells(s)
            if all(set(c) <= set("-: ") for c in cells):
                continue
            return ln, [c.lower().split(" /")[0].strip() for c in cells]
        return None, []

    @classmethod
    def _row_text(cls, lines, rows, vals, old):
        """One table row in the file's own column order: the values given, and what the row had in the columns a
        person added (an added row leaves them empty)."""
        _, header = cls._header(lines)
        out = [vals[h] if h in vals else (old[i] if i < len(old) else "") for i, h in enumerate(header)]
        return "| " + " | ".join(out) + " |"

    @classmethod
    def _add_column(cls, lines, key, head):
        """Give the table one of its optional columns (header, separator and an empty cell on every other line of
        it) the first time a value for it is saved. Nothing changes when the table has one already."""
        hl, header = cls._header(lines)
        if hl is None or key in header:
            return
        ln = hl
        while ln < len(lines) and lines[ln].strip().startswith("|") and lines[ln].strip().endswith("|"):
            s = lines[ln].rstrip()
            cells = _cells(s)
            if ln == hl:
                s += f" {head} |"
            elif all(set(c) <= set("-: ") for c in cells):
                s += "---|"
            elif len(cells) < len(header):     # a short row: its missing cells first, so the new one lines up
                s = "| " + " | ".join(cells + [""] * (len(header) - len(cells) + 1)) + " |"
            else:
                s += "  |"
            lines[ln] = s
            ln += 1

    @classmethod
    def _parse_lines(cls, lines):
        rows, header = [], None
        for ln, line in enumerate(lines):
            s = line.strip()
            if not (s.startswith("|") and s.endswith("|")):
                continue
            cells = _cells(s)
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

    def _check(self, data):
        super()._check(data)
        for key in ("items", "lists"):
            rows = data.get(key, [])
            # "lists" may be anything that is not a list: queue_v2 makes a new one
            if key == "lists" and not isinstance(rows, list):
                continue
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise ValueError(f'"{key}" must be a list of entries')
        if not isinstance(data.get("version", 1), int):
            raise ValueError('"version" must be a number')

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
