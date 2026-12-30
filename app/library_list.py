"""What one folder or pack holds."""
import os

import catalogs
import credits
import settings
import sources
import scanner
import tags
from config import ARCH_EXT, CAD_EXT, FILAMENT_FILE, GCODE_EXT, IMAGE_EXT, MODEL_EXT, ext_of, is_junk, NotFound, ValidationError
from library_read import archive_tree, file_kind, file_version, gcode_facts, resolve, version_of
from library_index import get_index

# ------------------------------------------------------------------ Directory listing
_CREDIT_KEYS = ("folders", "archives", "models", "gcode")


def _mark(out, show_hidden):
    """Leave hidden items out of a listing (or keep them with hidden: true) and give every item its tags."""
    ov = tags.overlay(get_index())
    cov = credits.overlay(get_index())
    for key in ("folders", "archives", "models", "gcode", "pictures", "files"):
        keep = []
        for item in out[key]:
            p = item["path"]
            if ov.is_hidden(p):
                if not show_hidden:
                    continue
                item["hidden"] = True
            t = ov.effective(p)
            if t:
                item["tagged"] = t
            c = cov.of(p) if key in _CREDIT_KEYS else None
            if c:
                item["credit"] = c
            keep.append(item)
        out[key] = keep
    return catalogs.mark_listing(out, show_hidden)


def list_dir(rel, show_hidden=False):
    rel = (rel or "").strip("/")
    sources.assert_there(rel)
    disk, inner = resolve(rel)
    out = {
        "path": rel, "folders": [], "archives": [], "models": [], "gcode": [],
        "pictures": [], "files": [], "in_zip": inner is not None,
    }
    if inner is None:
        if not os.path.isdir(disk):
            raise NotFound(rel)
        with os.scandir(disk) as it:
            entries = sorted(it, key=lambda e: e.name.lower())
        fil_rel = FILAMENT_FILE.strip("/").lower()
        for e in entries:
            if e.name.startswith(".") or is_junk(e.name):
                continue
            p = f"{rel}/{e.name}".strip("/")
            if p.lower() == fil_rel:
                continue
            try:
                st = e.stat()
            except OSError:
                continue
            if e.is_dir():
                out["folders"].append({"name": e.name, "path": p, "v": int(st.st_mtime)})
                continue
            x = ext_of(e.name)
            item = {"name": e.name, "path": p, "size": st.st_size, "v": file_version(e.name, st)}
            if x in ARCH_EXT:
                item["kind"] = x[1:].upper()
                out["archives"].append(item)
            elif x in MODEL_EXT | CAD_EXT:
                out["models"].append(item)
            elif x in GCODE_EXT:
                item["facts"] = gcode_facts(p, item["v"])
                out["gcode"].append(item)
            elif x in IMAGE_EXT:
                out["pictures"].append(item)
            else:
                item["kind"] = file_kind(e.name)
                out["files"].append(item)
        if not rel:                     # each switched-on extra source is one top-level folder
            for src in sources.extras():
                try:
                    st = os.stat(src["path"])
                except OSError:
                    continue            # missing (a drive not mounted): its files are hidden until it is back
                out["folders"].append({"name": src["name"], "path": src["name"], "v": int(st.st_mtime), "source": src["id"]})
        _mark(out, show_hidden)
        # A project (Category/Project) whose only child is one folder (usually "source") opens straight
        # to that folder's files; back goes to the category.
        if (rel.count("/") == 1 and len(out["folders"]) == 1
                and not (out["archives"] or out["models"] or out["gcode"] or out["pictures"] or out["files"])):
            inner_list = list_dir(out["folders"][0]["path"], show_hidden)
            inner_list["up"] = rel.rpartition("/")[0]
            return inner_list
        # The same page asked for by its own address (a reload): back still goes to the category.
        if rel.count("/") == 2 and rel.lower().endswith("/source"):
            beside = [n for n in os.listdir(os.path.dirname(disk)) if not (n.startswith(".") or is_junk(n))]
            if len(beside) == 1:
                out["up"] = rel.rsplit("/", 2)[0]
        return out

    # Inside a pack; skip single-folder levels
    try:
        tree = archive_tree(disk)
    except Exception as e:
        raise ValidationError(scanner.pack_reason(disk, e), code="bad_archive")
    pack_rel = rel[:len(rel) - len(inner)].rstrip("/") if inner else rel
    while True:
        node = tree.get(inner)
        if node is None:
            raise NotFound(rel)
        if len(node["dirs"]) == 1 and not node["files"]:
            only = next(iter(node["dirs"]))
            inner = f"{inner}/{only}".strip("/")
            rel = f"{rel}/{only}"
            continue
        break
    out["path"] = rel

    up, p = None, inner
    while p:
        p = p.rpartition("/")[0]
        n = tree.get(p)
        if p and n is not None and len(n["dirs"]) == 1 and not n["files"]:
            continue
        if p:
            up = f"{pack_rel}/{p}"
        break
    out["up"] = up if up is not None else pack_rel.rpartition("/")[0]

    v = version_of(rel)
    for dname in sorted(node["dirs"], key=str.lower):
        out["folders"].append({"name": dname, "path": f"{rel}/{dname}", "v": v})
    for name, size, _full in sorted(node["files"], key=lambda t: t[0].lower()):
        x = ext_of(name)
        item = {"name": name, "path": f"{rel}/{name}", "size": size, "v": v}
        if x in MODEL_EXT | CAD_EXT:
            out["models"].append(item)
        elif x in GCODE_EXT:
            item["facts"] = gcode_facts(item["path"], v)
            out["gcode"].append(item)
        elif x in IMAGE_EXT:
            out["pictures"].append(item)
        else:
            item["kind"] = file_kind(name)      # a pack in the pack is "other": it stays a download
            out["files"].append(item)
    if inner == _pack_top(tree):
        readme = _pick_readme([n for n, _s, _f in node["files"]])
        if readme:
            out["readme"] = f"{rel}/{readme}"
    return _mark(out, show_hidden)


def _pack_top(tree):
    """The level a pack opens at: its root, past folders that hold nothing but one folder."""
    inner = ""
    while True:
        node = tree.get(inner)
        if node is None or len(node["dirs"]) != 1 or node["files"]:
            return inner
        inner = f"{inner}/{next(iter(node['dirs']))}".strip("/")


def _pick_readme(names):
    """The readme among a pack's top files: README*/readme* first, else a .md; only ones the site shows as text."""
    texts = sorted((n for n in names if file_kind(n) == "text"), key=str.lower)
    return next((n for n in texts if n.lower().startswith("readme")), None) or next((n for n in texts if ext_of(n) == ".md"), None)


def categories():
    return settings.category_names()
