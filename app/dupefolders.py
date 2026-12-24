"""Reading the library's own layout: folders, packs, bundles, and one file that turns up everywhere.

dupes.py compares files with each other. This looks at where those files sit, so that a whole pack or a
whole folder can be dealt with at once instead of chasing its files one by one. fold(root, groups) takes
what dupes.py found and returns the same list with part of it folded into four new tiers:

    {"tier": "folder",      "sides": [...], "files": [...], "bytes": n}
    {"tier": "pack-folder", "sides": [...], "files": [...], "bytes": n, "beside": True}
    {"tier": "overlap",     "sides": [...], "files": [...], "bytes": n}
    {"tier": "filler",      "files": [...], "bytes": n, "count": n, "why": "Also in 4 other folders"}

folder      two or more folders holding the same set of models, each holding more than one model: two
            copies of one single model are a file group and stay one. Two packs holding the same models
            make a card too, since a model inside a pack can only be thrown away by throwing away its pack.
pack-folder a pack and an unpacked folder holding the same set of models: the download that was unzipped
            next to itself. "beside" is True when the pack sits in the folder that holds that folder, or
            in the folder itself, which is the case people usually want out of the way.
overlap     a pack whose models are all inside a bigger bundle (a folder or another pack holding more
            models than it). The pack is redundant, but nothing here says which side to keep.
filler      one model found in five or more folders whose other models differ: a filing habit rather than
            a pair of copies someone could pick one of.

A side is one folder or one pack. Only the models *directly* inside a folder count as its own: models one
level down belong to that deeper folder, which is a side of its own. A pack's models are its members,
however they are arranged inside it. Two sides hold "the same set of models" when their models match file
for file, so two folders in the first case may name their copies differently.

What a model is stays dupes.py's answer: files in one exact or mesh group are one model, and a side's
model set is those groups counted. A model dupes.py is only unsure about (moved, shape) is not part of
any side's set, and an unsure group is never folded.

A card forms only when it covers a group completely: if a model inside its sides also has a copy somewhere
the card does not include, no card is made and those file groups stay as they were. Otherwise the copy
outside would drop out of the list without anyone being told about it.

A pack inside a pack is never looked into; it is reported under "skipped" instead. Nothing here reads a
model, moves a file or deletes one.
"""
import os
import posixpath
import zipfile

from config import MODEL_EXT, ext_of, is_junk
from names import odd_name

CERTAIN = ("exact", "mesh")          # the dupes.py tiers that mean "this is one model"
PACK_EXT = ".zip"                    # the only packs dupes.py can read inside
FOLDER_MODELS = 2                    # a folder holding one model is a file group, not a folder card
FILLER_HOMES = 5                     # how many folders one model has to turn up in
NESTED_WHY = "This pack is inside another pack, which is not looked into."
OPEN_ERRORS = (OSError, zipfile.BadZipFile, zipfile.LargeZipFile)
TIER_ORDER = {"exact": 0, "mesh": 1, "folder": 2, "pack-folder": 3, "overlap": 4, "filler": 5,
              "moved": 6, "shape": 7}
PACK_LABEL = "Same models in two packs"

class _Same:
    """Which files dupes.py already knows are one model, so a folder can be described by its models."""

    def __init__(self):
        self.up = {}

    def top(self, x):
        while self.up.get(x, x) != x:
            self.up[x] = self.up.get(self.up[x], self.up[x])
            x = self.up[x]
        return x

    def join(self, a, b):
        a, b = self.top(a), self.top(b)
        if a != b:
            self.up[b] = a


def _pack_of(rel):
    """(pack path, member path inside it) for a library-relative path, or (None, None) for a loose file."""
    parts = rel.split("/")
    for i, part in enumerate(parts):
        if ext_of(part) == PACK_EXT:
            return "/".join(parts[:i + 1]), "/".join(parts[i + 1:])
    return None, None


def _is_model_group(g):
    return any(ext_of(p.rsplit("/", 1)[-1]) in MODEL_EXT for p in g["files"])


def _pack_contents(dirpath, name, rel):
    """One zip pack as (its models, its other files, the packs inside it), or None when it cannot be
    opened - dupes.py has already said so, and it is not worth saying twice."""
    try:
        with zipfile.ZipFile(os.path.join(dirpath, name)) as pack:
            infos = pack.infolist()
    except OPEN_ERRORS:
        return None
    models, other, nested = [], [], []
    for info in infos:
        member = info.filename.replace("\\", "/")
        if info.is_dir() or is_junk(member):
            continue
        ext = ext_of(member)
        if ext == PACK_EXT:
            nested.append(rel + "/" + member)
        elif ext in MODEL_EXT:
            models.append(rel + "/" + member)
        else:
            other.append(rel + "/" + member)
    return models, other, nested


def _layout(root, extra=()):
    """(folders, packs): every folder holding models of its own (its path, its models, its other files)
    and every pack holding models (its path, its models, its other files, the packs inside it)."""
    folders, packs = {}, {}
    _layout_tree(root, "", {name for name, _path in extra}, folders, packs)
    for name, path in extra:
        _layout_tree(path, name, (), folders, packs)
    return folders, packs


def _layout_tree(root, name, leave, folders, packs):
    """_layout for one folder, whose paths start with name; leave: folders right under it to pass by."""
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda err: None):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and not odd_name(d))
        here = os.path.relpath(dirpath, root).replace(os.sep, "/")
        if here == ".":
            here = name
            dirnames[:] = [d for d in dirnames if d not in leave]
        elif name:
            here = name + "/" + here
        models, other = [], []
        for fn in sorted(filenames):
            if is_junk(fn):
                continue
            rel = (here + "/" + fn).strip("/")
            if ext_of(fn) == PACK_EXT:
                got = _pack_contents(dirpath, fn, rel)
                if got is not None:
                    packs[rel] = got
            elif ext_of(fn) in MODEL_EXT:
                models.append(rel)
            else:
                other.append(rel)
        if models:
            folders[here] = (models, other)


def _units(kind, path, models):
    """The files this side stands for: a folder's own loose models, a pack as its one whole file."""
    return models if kind == "folder" else [path]


def _side(path, kind, models, other):
    units = _units(kind, path, models)
    return {"path": path, "kind": kind, "models": models, "other": other, "units": units,
            "count": len(models)}


def _bytes(root, side, extra=()):
    """What the files a side stands for take up: its loose models, or the pack file as a whole."""
    total = 0
    top, _, _rest = side["path"].partition("/")
    base = dict(extra).get(top)
    for rel in side["units"]:
        try:
            total += os.path.getsize(os.path.join(root, rel) if base is None
                                     else os.path.join(base, rel[len(top) + 1:]))
        except OSError:
            pass
    return total


def _own_names(paths):
    """Plain words for the files one side keeps to itself."""
    names = [p.rsplit("/", 1)[-1] for p in paths]
    if not names:
        return ""
    if len(names) == 1:
        return "its own " + names[0]
    if len(names) <= 3:
        return "its own " + ", ".join(names[:-1]) + " and " + names[-1]
    return f"its own {len(names)} files"


def _loses(models, other):
    """What throwing away one side of an overlap would lose, in plain words."""
    bits = []
    if models:
        bits.append(f"{models} {'models' if models > 1 else 'model'} the other copy does not have")
    own = _own_names(other)
    if own:
        bits.append(own)
    if not bits:
        return "nothing: every model in it is also in the other copy"
    return ", ".join(bits)


def _only_here(sides, side):
    """The files this side has that no other side has: its own readme, its own pictures. Models are not
    listed here - whether the models match is the whole point of the card."""
    elsewhere = set()
    for other in sides:
        if other is side:
            continue
        for name in (posixpath.basename(p).casefold() for p in other["models"] + other["other"]):
            elsewhere.add(name)
    out = []
    for rel in side["other"]:
        if posixpath.basename(rel).casefold() not in elsewhere:
            out.append(rel)
    return out


def _beside(pack, others):
    """Whether the pack sits next to the folder it repeats, rather than somewhere else in the library."""
    home = posixpath.dirname(pack)
    for side in others:
        if side["kind"] != "folder":
            continue
        if side["path"] == home or posixpath.dirname(side["path"]) == home:
            return True
    return False


def _sig(same, models):
    """A side's set of models, counted: how many of each model it holds, whatever they are called."""
    counts = {}
    for rel in models:
        key = same.top(rel)
        counts[key] = counts.get(key, 0) + 1
    return tuple(sorted(counts.items()))


def fold(root, groups, skipped=None, extra=()):
    """(groups, skipped) - the same groups dupes.py found, with the ones that are really a whole folder or
    a whole pack folded into cards, and any pack found inside a pack added to skipped.

    groups is what dupes.py's find_duplicates returned: a list of {"tier", "files", "bytes"} dicts, in
    which "files" are library-relative paths. Only exact and mesh groups of models are folded; everything
    else is passed through as it was. extra is the (name, folder) list find_duplicates was given. The list is returned sorted by tier, then by size."""
    root = os.path.abspath(root)
    skipped = list(skipped if skipped is not None else [])
    folders, packs = _layout(root, extra)

    same = _Same()
    models = []                       # (position in groups, group) for the groups that hold models
    for i, g in enumerate(groups):
        if g["tier"] in CERTAIN and _is_model_group(g):
            models.append((i, g))
            for rel in g["files"][1:]:
                same.join(g["files"][0], rel)
    of_group = {}
    for i, g in models:
        for rel in g["files"]:
            of_group.setdefault(rel, []).append(i)
    known = {rel for _, g in models for rel in g["files"]}

    sides = []
    seen = set()
    for path, (_models, _other, nested) in sorted(packs.items()):
        for inner in nested:
            if inner not in seen:
                seen.add(inner)
                skipped.append({"file": inner, "reason": NESTED_WHY})
    for path, (own, other) in sorted(folders.items()):
        if path and any(rel in known for rel in own):
            sides.append(_side(path, "folder", own, other))
    for path, (own, other, _nested) in sorted(packs.items()):
        if any(rel in known for rel in own):
            sides.append(_side(path, "pack", own, other))
    for side in sides:
        side["sig"] = _sig(same, side["models"])
        side["bytes"] = _bytes(root, side, extra)

    folded = set()                    # side paths already part of a card
    taken = set()                     # groups already folded into a card

    def covers(paths):
        """Whether a card made of exactly these files would account for every copy of every model in it."""
        pool = set(paths)
        hits = {i for rel in pool for i in of_group.get(rel, ())}
        if hits & taken:
            return False
        return all(pool.issuperset(groups[i]["files"]) for i in hits)

    def take(paths):
        for rel in paths:
            for i in of_group.get(rel, ()):
                taken.add(i)

    def card(tier, group, beside=None, label=None):
        for side in group:
            folded.add(side["path"])
        take([rel for side in group for rel in side["models"]])
        order = {"pack": 0, "folder": 1}
        group = sorted(group, key=lambda s: (order[s["kind"]], s["path"]))
        out = {"tier": tier, "bytes": sum(side["bytes"] for side in group),
               "files": [rel for side in group for rel in side["units"]],
               "sides": [{"path": s["path"], "kind": s["kind"], "models": list(s["models"]),
                          "units": list(s["units"]), "only_here": _only_here(group, s)} for s in group]}
        if beside is not None:
            out["beside"] = beside
        if label:
            out["label"] = label
        return out

    equal = {}
    for side in sides:
        if side["sig"]:
            equal.setdefault(side["sig"], []).append(side)

    def same_models(tier, allowed):
        """Cards from sides holding exactly the same set of models. allowed is the mix of folders and packs
        this tier is about, as sorted kind names."""
        out = []
        for group in equal.values():
            if len(group) < 2 or any(s["path"] in folded for s in group):
                continue
            kinds = tuple(sorted({s["kind"] for s in group}))
            if kinds not in allowed:
                continue
            if kinds == ("folder",) and max(s["count"] for s in group) < FOLDER_MODELS:
                continue            # one model copied into two folders is a file group, not a card
            if not covers([rel for s in group for rel in s["models"]]):
                continue
            if tier == "pack-folder":
                in_pack = [s for s in group if s["kind"] == "pack"]
                out.append(card(tier, group, beside=any(_beside(s["path"], group) for s in in_pack)))
            else:
                out.append(card(tier, group, label=PACK_LABEL if kinds == ("pack",) else None))
        return out

    cards = same_models("pack-folder", (("folder", "pack"),))
    cards += same_models("folder", (("folder",), ("pack",)))
    cards += _overlaps(sides, folded, covers, card)
    fillers, filled = _fillers([(i, g) for i, g in models if i not in taken])
    cards += fillers

    rest = [g for i, g in enumerate(groups) if i not in taken and i not in filled]
    return sorted(rest + cards, key=_order), skipped


def _difference(a, b):
    """How many models side a holds that side b does not, counting a twice against a once."""
    have = dict(b)
    return sum(max(0, count - have.get(key, 0)) for key, count in a)


def _inside(a, b):
    """Whether every model of side a is inside side b, and side b holds a model of its own that a does not.
    Copies of the same models are not a bigger bundle: that is a group of copies, and dupes.py already says
    so."""
    have = dict(b)
    if any(have.get(key, 0) < count for key, count in a):
        return False
    return len(b) > len(a)


def _overlaps(sides, folded, covers, card):
    """Cards for a pack whose models are all inside a bigger bundle. Which side to keep is not for us to
    say: a bundle is usually the one a person filed on purpose, but it is also the one holding more."""
    out = []
    ordered = sorted((s for s in sides if s["kind"] == "pack"), key=lambda s: (-s["count"], s["path"]))
    for pack in ordered:
        if pack["path"] in folded or not pack["sig"]:
            continue
        best = None
        for bundle in sides:
            if bundle is pack or bundle["path"] in folded:
                continue
            if not _inside(pack["sig"], bundle["sig"]):
                continue
            if not covers(pack["models"] + bundle["models"]):
                continue
            tightest = (len(bundle["sig"]) - len(pack["sig"]), len(bundle["path"]), bundle["path"])
            if best is None or tightest < best[0]:
                best = (tightest, bundle)
        if best is None:
            continue
        bundle = best[1]
        made = card("overlap", [pack, bundle])
        for side, other in ((pack, bundle), (bundle, pack)):
            for lean in made["sides"]:
                if lean["path"] == side["path"]:
                    lean["loses"] = _loses(_difference(side["sig"], other["sig"]), lean["only_here"])
        out.append(made)
    return out


def _fillers(items):
    """(cards, positions) for the groups of one model sitting in five or more folders that otherwise hold
    different things. There is no pair here to pick one of, so it is reported as a habit of filing rather
    than a mistake, and no copy is recommended away."""
    out, filled = [], set()
    for i, g in items:
        homes = sorted({posixpath.dirname(rel) for rel in g["files"] if posixpath.dirname(rel)})
        if len(homes) < FILLER_HOMES:
            continue
        filled.add(i)
        out.append({"tier": "filler", "bytes": g["bytes"], "files": list(g["files"]),
                    "count": len(g["files"]), "why": f"Also in {len(homes) - 1} other folders"})
    return out, filled


def _order(g):
    named = [s["path"] for s in (g.get("sides") or [])] or g["files"]
    return (TIER_ORDER.get(g["tier"], 99), -g["bytes"], min(named))




