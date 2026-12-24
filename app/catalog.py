"""Catalog: a readable name and up to three tags for every model or pack in a read-only library, so a big
collection can be browsed and filtered without moving a single file.

With nothing set up the tags come from the folders: the first folder is the group, the second the subgroup.
A definition in <data>/catalog.json refines that for one library's naming habits. Every part is optional:

  labels         {"group": "Theme", "subgroup": "Set", "type": "Kind", "subgroup_in": {"<group>": "<label>"}}
  skip_folders   ["_previews"]              top-level folders left out
  generic_labels ["free", "remix"]          words before a "_" in a file name that are not a title
  group     {"folders":    {"<top folder>": "<group>" or null},     null: a mixed folder, guess from the name
             "subfolders": {"<second folder>": "<group>"},
             "nested":     {"<top folder>": {"<its subfolder>": "<group>"}},   its subfolders are the groups
             "words":      [["<group>", "<regex>"], ...],            first match on the name wins
             "fallback":   {"<top folder>": "<group>"}, "unknown": "Unsorted",
             "last":       ["<group>", ...]}                         shown after the others in the filter
  subgroup  {"folders":      {"<top folder>": {"<its subfolder>": "<subgroup>"}},  only these are subgroups there
             "after_folder": "<folder>", "folder_names": {"<folder>": "<subgroup>"},
             "words": [["<subgroup>", "<regex>"], ...], "only_in": ["<group>", ...],
             "implies": {"from": ["<group>", ...], "group": "<group>"}}
  type      {"folders": [["<regex>", "<type>"], ...], "words": [["<type>", "<regex>"], ...],
             "order": ["<type>", ...], "none_in": ["<group>", ...], "keep_in_none": ["<type>", ...]}
  flag      {"label": "Presupported", "folders": ["<top folder>"], "match": "<regex>"}

Hand fixes go in <library>/_catalog-fixes.json or under "fixes" in the definition:
{"<path relative to the print library>": {"name": .., "group": .., "subgroup": .., "type": ..}}. The keys may also
be the labels in lower case. Any field given there wins over the guess.
"""
import json
import os
import re

from names import odd_name

FIXES = "_catalog-fixes.json"
ITEM_EXT = {".zip", ".7z", ".rar", ".tar", ".tgz", ".tar.gz", ".stl", ".3mf", ".obj", ".amf"}
GENERIC_LABELS = frozenset({"new", "free", "updated", "remix", "supported", "presupported", "the", "a", "my", "files", "stl", "stls"})
DEFAULT_FLAG = {"label": "Presupported", "folders": [], "match": "pre.?support|supported"}

_STAMP = re.compile(r"\s*\d{8}-\d+-[0-9a-z]+$", re.I)
_ALPHA3_RE = re.compile(r"[A-Za-z]{3}")
_BRACKET_RE = re.compile(r"\[([^\]]*)\]")
_BRACKET_STRIP_RE = re.compile(r"\s*\[[^\]]*\]\s*")
_PLUS_UNDER_RE = re.compile(r"[+_]+")
_HYPHEN_RE = re.compile(r"(?<=[a-z])-(?=[a-z])")
_WS_RE = re.compile(r"\s+")


def clean(s):
    s = _PLUS_UNDER_RE.sub(" ", s)
    s = _HYPHEN_RE.sub(" ", s)
    s = _STAMP.sub("", s)
    s = _WS_RE.sub(" ", s).strip(" -.,")
    letters = [c for c in s if c.isalpha()]
    if letters and (all(c.islower() for c in letters) or all(c.isupper() for c in letters)):
        s = " ".join(w[:1].upper() + w[1:].lower() if len(w) > 2 or not w.isupper() else w for w in s.split())
    return s


def split_name(stem, generic=GENERIC_LABELS):
    """'Fire Dragon_Ancient+Red+Wyrm' -> ('Fire Dragon', 'Ancient Red Wyrm')"""
    stem = _STAMP.sub("", stem)
    tags = _BRACKET_RE.findall(stem)              # [designer] tags go to the subtitle
    stem = _BRACKET_STRIP_RE.sub(" ", stem).strip()
    name, sculpt = _split(stem, generic)
    if tags:
        sculpt = ", ".join(x for x in [sculpt] + [clean(t) for t in tags] if x)
    return name, sculpt


def _split(stem, generic=GENERIC_LABELS):
    if "_" in stem:
        label = stem.split("_", 1)[0]
        if label.lower().strip(" +-") in generic or (len(label) <= 6 and " " not in label and "+" not in label and not label.isupper()):
            return clean(stem), ""
        label, rest = stem.split("_", 1)
        if _ALPHA3_RE.search(label) and 2 < len(label) <= 60 and " " in label.replace("+", " ") or (
                _ALPHA3_RE.search(label) and label[:1].isupper() and len(label) <= 40 and "+" not in label):
            return clean(label), clean(rest)
    return clean(stem), ""


def _match(table, text):
    for name, rx in table:
        if rx.search(text):
            return name
    return None


class Definition:
    """One library's catalog rules, compiled once per index build."""

    def __init__(self, d=None):
        d = d if isinstance(d, dict) else {}
        part = lambda k: d.get(k) if isinstance(d.get(k), dict) else {}     # noqa: E731
        pairs = lambda rows: [(str(a), str(b)) for a, b in (rows or [])]    # noqa: E731
        g, s, t = part("group"), part("subgroup"), part("type")
        f = dict(DEFAULT_FLAG, **part("flag"))
        lab = part("labels")
        self.labels = {"group": lab.get("group") or "Group", "subgroup": lab.get("subgroup") or "Subgroup",
                       "type": lab.get("type") or "Type", "subgroup_in": lab.get("subgroup_in") or {}}
        self.skip = set(d.get("skip_folders") or [])
        self.generic = frozenset(x.lower() for x in d["generic_labels"]) if d.get("generic_labels") else GENERIC_LABELS
        self.folders = g.get("folders") or {}
        self.subfolders = g.get("subfolders") or {}
        self.nested = g.get("nested") or {}
        self.group_words = [(n, re.compile(rx)) for n, rx in pairs(g.get("words"))]
        self.fallback = g.get("fallback") or {}
        self.unknown = g.get("unknown") or "Unsorted"
        self.last = list(g.get("last") or [])
        self.has_sub = "subgroup" in d
        self.after_folder = s.get("after_folder") or ""
        self.sub_names = s.get("folder_names") or {}
        self.sub_folders = {k: v for k, v in (s.get("folders") or {}).items() if isinstance(v, dict)}
        self.sub_words = [(n, re.compile(rx)) for n, rx in pairs(s.get("words"))]
        self.sub_only = set(s.get("only_in") or [])
        imp = s.get("implies") if isinstance(s.get("implies"), dict) else {}
        self.imp_from, self.imp_group = set(imp.get("from") or []), imp.get("group")
        self.type_dirs = [(re.compile(rx), n) for rx, n in pairs(t.get("folders"))]
        self.type_words = [(n, re.compile(rx)) for n, rx in pairs(t.get("words"))]
        self.type_order = list(t.get("order") or [])
        self.type_none, self.type_keep = set(t.get("none_in") or []), set(t.get("keep_in_none") or [])
        self.flag_label = f.get("label") or DEFAULT_FLAG["label"]
        self.flag_dirs = set(f.get("folders") or [])
        self.flag_re = re.compile(f.get("match") or DEFAULT_FLAG["match"])
        self.fixes = d.get("fixes") if isinstance(d.get("fixes"), dict) else {}
        # a fix may name a field by its label ("theme") as well as by its role ("group")
        self.fix_keys = {"name": "name", "subtitle": "subtitle", "group": "group", "subgroup": "subgroup", "type": "type"}
        for role in ("group", "subgroup", "type"):
            self.fix_keys[self.labels[role].lower()] = role
        for v in self.labels["subgroup_in"].values():
            self.fix_keys.setdefault(str(v).lower(), "subgroup")

    def meta(self):
        """What the page needs to draw the filters."""
        return {"labels": self.labels, "last": self.last, "order": self.type_order, "flag": self.flag_label,
                "folders": {k: v for k, v in self.folders.items() if v}}


def load_definition(data_dir):
    try:
        with open(os.path.join(data_dir, "catalog.json"), encoding="utf-8") as f:
            return Definition(json.load(f))
    except FileNotFoundError:
        return Definition()
    except Exception as e:      # a broken definition must not take the catalog away
        print("catalog.json could not be read, using folder names:", e)
        return Definition()


def describe(rel_in_lib, d):
    parts = rel_in_lib.split("/")
    stem = parts[-1][:-7] if parts[-1].lower().endswith(".tar.gz") else os.path.splitext(parts[-1])[0]
    name, subtitle = split_name(stem, d.generic)
    text = " " + clean(" ".join(parts)).lower() + " "
    ntext = " " + clean(stem).lower() + " "
    top = parts[0]
    group = d.folders.get(top)
    guessed = []
    sub = None
    if top in d.nested and len(parts) > 2:
        key = parts[1].strip("_")
        group = (d.nested[top] or {}).get(key, key)
        if len(parts) > 3:
            sub = clean(parts[2])
    elif len(parts) > 2 and parts[1] in d.subfolders:
        group = d.subfolders[parts[1]]
    if group is None:
        if d.group_words:
            group = _match(d.group_words, ntext) or _match(d.group_words, text)
            if group:
                guessed.append("group")
        elif len(parts) > 1 and top not in d.folders:
            group = d.fallback.get(top) or clean(top.strip("_")) or d.unknown
        if group is None:
            group = d.fallback.get(top, d.unknown)
            guessed.append("group?")
    if d.after_folder and d.after_folder in parts:
        i = parts.index(d.after_folder)
        if i + 2 < len(parts):
            sub = d.sub_names.get(parts[i + 1], parts[i + 1])
    if sub is None and top in d.sub_folders and len(parts) > 2:
        sub = d.sub_folders[top].get(parts[1])
    if sub is None and not d.has_sub and len(parts) > 2 and top not in d.nested:
        sub = clean(parts[1].strip("_")) or None
    if sub is None and d.sub_words and (not d.sub_only or group in d.sub_only):
        sub = _match(d.sub_words, ntext)
        if sub:
            guessed.append("subgroup")
            if group in d.imp_from and d.imp_group:
                group = d.imp_group
    kind = None
    for p in parts[1:-1]:
        lp = p.lower().strip()
        for rx, u in d.type_dirs:
            if rx.search(lp):
                kind = u
        if kind:
            break
    if kind is None and d.type_words:
        kind = _match(d.type_words, ntext)
        if kind:
            guessed.append("type")
    if group in d.type_none and kind not in d.type_keep:
        kind = None
    flag = bool(top in d.flag_dirs or d.flag_re.search(text))
    return {"name": name or clean(stem), "subtitle": subtitle, "group": group, "subgroup": sub, "type": kind,
            "flag": flag, "guessed": guessed}


def build(root, lib, d=None):
    """Walk the library on disk; returns {path relative to root: entry}."""
    d = d or Definition()
    base = os.path.join(root, lib)
    out = {}
    if not os.path.isdir(base):
        return out
    fixes = dict(d.fixes)
    try:
        with open(os.path.join(base, FIXES), encoding="utf-8") as f:
            fixes.update(json.load(f))
    except Exception:
        pass
    for dirpath, dirnames, filenames in os.walk(base):
        rel_dir = os.path.relpath(dirpath, base).replace(os.sep, "/")
        if rel_dir == ".":
            dirnames[:] = sorted(x for x in dirnames if x not in d.skip and not x.startswith(".") and not odd_name(x))
            continue
        dirnames[:] = sorted(x for x in dirnames if not x.startswith(".") and not odd_name(x))
        for fn in sorted(filenames):
            if fn.startswith(".") or odd_name(fn) or (".tar.gz" if fn.lower().endswith(".tar.gz") else os.path.splitext(fn)[1].lower()) not in ITEM_EXT:
                continue
            rel = f"{rel_dir}/{fn}"
            e = describe(rel, d)
            path = f"{lib}/{rel}" if lib else rel      # lib "": the whole library
            for k, v in (fixes.get(path) or {}).items():
                role = d.fix_keys.get(str(k).lower())
                if role:
                    e[role] = v
                    e["guessed"] = [g for g in e["guessed"] if not g.startswith(role)]
            try:
                e["size"] = os.path.getsize(os.path.join(dirpath, fn))
            except OSError:
                e["size"] = 0
            out[path] = e
    return out


# folders a first catalog leaves out: hidden ones, the trash, the archive, what NAS and OS tools leave behind
_JUNK_DIR_RE = re.compile(r"^(\.|@|#|\$|_*macosx$|archive$|trash$|recycle|system volume information$|lost\+found$|_?previews?$|_?thumbs?$)", re.I)
MAX_GROUPS, MAX_SUBGROUPS = 40, 20


def _subdirs(path):
    try:
        return sorted(e.name for e in os.scandir(path) if e.is_dir() and not _JUNK_DIR_RE.match(e.name))
    except OSError:
        return []


def suggest(base, tops=None):
    """A first definition from the folder names alone: each first-level folder (or each of `tops`) is a group,
    its own folders are the subgroups. -> (definition, groups, subgroups). Reads names only, never a file."""
    names = _subdirs(base)
    tops = [t for t in (tops if tops is not None else names) if t in names][:MAX_GROUPS]
    folders, subs, n_sub = {}, {}, 0
    for t in tops:
        folders[t] = clean(t.strip("_")) or t
        inner = _subdirs(os.path.join(base, t))[:MAX_SUBGROUPS]
        if inner:
            subs[t] = {x: clean(x.strip("_")) or x for x in inner}
            n_sub += len(inner)
    try:        # junk folders at the top are left out of the catalog (hidden ones always are)
        skip = sorted(e.name for e in os.scandir(base) if e.is_dir() and not e.name.startswith(".") and e.name not in names)
    except OSError:
        skip = []
    d = {"labels": {"group": "Group", "subgroup": "Subgroup"}, "skip_folders": skip,
         "group": {"folders": folders}, "subgroup": {"folders": subs}}
    return d, len(folders), n_sub


if __name__ == "__main__":  # quick report: python3 catalog.py <root> <library folder> [<data folder>]
    import collections
    import sys
    defn = load_definition(sys.argv[3]) if len(sys.argv) > 3 else Definition()
    cat = build(sys.argv[1], sys.argv[2], defn)
    print(len(cat), "items")
    for key in ("group", "subgroup", "type"):
        c = collections.Counter(e[key] for e in cat.values())
        print(key, c.most_common(30))
    print("group unknown:", sum("group?" in e["guessed"] for e in cat.values()))
