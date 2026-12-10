"""Universal dynamic print profiles and user-saved presets.

Four universal starter profiles adapt to any printer, nozzle diameter, and layer
height. Users tune high-level settings they care about (nozzle, layer height,
infill, perimeters/walls, supports) and can save named presets in settings.json.
Math-driven technical settings (line widths, first-layer height, support Z
distances) are calculated automatically from nozzle diameter and layer height so
both OrcaSlicer and PancakeSlicer receive predictable, valid values.
"""
import hashlib
import json
import math
import re

NOZZLES = (0.2, 0.4, 0.6, 0.8)
SUPPORTS = ("off", "tree", "normal")

# Four universal profiles that adapt across printers, nozzle sizes, and layer heights.
UNIVERSAL = (
    {
        "id": "draft",
        "name": "Draft",
        "description": "Fast test prints with thicker layers and light infill",
        "layer_ratio": 0.70,
        "infill": 10,
        "walls": 2,
        "top_layers": 3,
        "bottom_layers": 3,
        "supports": "off",
    },
    {
        "id": "everyday",
        "name": "Everyday",
        "description": "Balanced speed and strength for daily prints",
        "layer_ratio": 0.50,
        "infill": 15,
        "walls": 2,
        "top_layers": 4,
        "bottom_layers": 3,
        "supports": "off",
    },
    {
        "id": "strong",
        "name": "Strong",
        "description": "Four walls, 25% infill and thicker shells for functional parts",
        "layer_ratio": 0.50,
        "infill": 25,
        "walls": 4,
        "top_layers": 6,
        "bottom_layers": 5,
        "supports": "off",
    },
    {
        "id": "fine",
        "name": "Fine detail",
        "description": "Thin layers, extra shells and tree supports for figures and detail",
        "layer_ratio": 0.30,
        "infill": 15,
        "walls": 3,
        "top_layers": 5,
        "bottom_layers": 4,
        "supports": "tree",
    },
)

UNIVERSAL_BY_ID = {p["id"]: p for p in UNIVERSAL}

# Legacy profile IDs kept working for existing API callers, queue items, and auto-estimates.
LEGACY = {
    "standard": {"base": "everyday", "nozzle": 0.4, "layer_height": 0.20},
    "minis": {"base": "fine", "nozzle": 0.4, "layer_height": 0.12, "supports": "tree"},
    "minis02": {"base": "fine", "nozzle": 0.2, "layer_height": 0.08, "supports": "tree"},
}

_NAME_RE = re.compile(r'[\\/:*?"<>|]')


def _fmt(v: float) -> str:
    s = f"{round(float(v), 3):.3f}".rstrip("0").rstrip(".")
    return s or "0"


def clamp_nozzle(v, default: float = 0.4) -> float:
    try:
        x = float(v)
        if math.isfinite(x) and 0.15 <= x <= 2.0:
            return round(x, 2)
    except (TypeError, ValueError):
        pass
    return default


def layer_bounds(nozzle: float) -> tuple[float, float]:
    """Safe printable layer-height range for a nozzle: [max(0.04, 0.2*d), 0.75*d]."""
    lo = max(0.04, round(0.20 * nozzle, 2))
    hi = max(lo, round(0.75 * nozzle, 2))
    return lo, hi


def default_layer(nozzle: float, ratio: float) -> float:
    """Default layer height for a nozzle and profile ratio, snapped to 0.02 mm steps."""
    lo, hi = layer_bounds(nozzle)
    raw = nozzle * ratio
    snapped = round(raw / 0.02) * 0.02
    return round(max(lo, min(hi, snapped)), 2)


def clamp_layer(v, nozzle: float, fallback: float) -> float:
    lo, hi = layer_bounds(nozzle)
    try:
        x = float(v)
        if math.isfinite(x) and x > 0:
            return round(max(lo, min(hi, x)), 2)
    except (TypeError, ValueError):
        pass
    return round(max(lo, min(hi, fallback)), 2)


def _clamp_int(v, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except (TypeError, ValueError):
        return default


def clean_supports(v, default: str = "off") -> str:
    if isinstance(v, bool):
        return "tree" if v else "off"
    s = str(v or "").strip().lower()
    if s in SUPPORTS:
        return s
    if s in ("1", "true", "yes", "on"):
        return "tree"
    if s in ("0", "false", "no", "none"):
        return "off"
    return default


def computed_math(nozzle: float, layer_height: float) -> dict:
    """Predictable math-driven slicer parameters derived from nozzle diameter and layer height."""
    nozzle = clamp_nozzle(nozzle)
    layer_height = clamp_layer(layer_height, nozzle, default_layer(nozzle, 0.5))
    lo, hi = layer_bounds(nozzle)
    init_layer = round(max(layer_height, min(hi, max(lo, 0.50 * nozzle))), 2)
    return {
        "layer_height": _fmt(layer_height),
        "initial_layer_print_height": _fmt(init_layer),
        "line_width": _fmt(1.125 * nozzle),
        "outer_wall_line_width": _fmt(1.0 * nozzle),
        "inner_wall_line_width": _fmt(1.125 * nozzle),
        "sparse_infill_line_width": _fmt(1.125 * nozzle),
        "internal_solid_infill_line_width": _fmt(1.125 * nozzle),
        "top_surface_line_width": _fmt(1.0 * nozzle),
        "support_line_width": _fmt(1.0 * nozzle),
        "initial_layer_line_width": _fmt(1.25 * nozzle),
        "support_top_z_distance": _fmt(layer_height),
        "support_bottom_z_distance": _fmt(layer_height),
    }


def clean_preset(raw: dict, existing_id: str = "") -> dict | None:
    """Normalize a user-saved preset dict; returns None if name is missing."""
    if not isinstance(raw, dict):
        return None
    name = _NAME_RE.sub("", " ".join(str(raw.get("name") or "").split())).strip().lstrip(".")[:60]
    if not name:
        return None
    base_id = str(raw.get("base") or "everyday").strip().lower()
    if base_id not in UNIVERSAL_BY_ID:
        base_id = "everyday"
    base = UNIVERSAL_BY_ID[base_id]
    nozzle = clamp_nozzle(raw.get("nozzle"), 0.4)
    lh_default = default_layer(nozzle, base["layer_ratio"])
    lh = clamp_layer(raw.get("layer_height"), nozzle, lh_default)
    pid = str(existing_id or raw.get("id") or "").strip().lower()
    pid = re.sub(r"[^a-z0-9_-]+", "", pid)[:24]
    return {
        "id": pid,
        "name": name,
        "base": base_id,
        "nozzle": nozzle,
        "layer_height": lh,
        "infill": _clamp_int(raw.get("infill"), 0, 100, base["infill"]),
        "walls": _clamp_int(raw.get("walls"), 1, 12, base["walls"]),
        "top_layers": _clamp_int(raw.get("top_layers"), 1, 20, base["top_layers"]),
        "bottom_layers": _clamp_int(raw.get("bottom_layers"), 1, 20, base["bottom_layers"]),
        "supports": clean_supports(raw.get("supports"), base["supports"]),
    }


def catalog(saved_presets=None, default_nozzle: float = 0.4) -> dict:
    """Public profile catalog sent to the UI via /api/settings."""
    nozzle = clamp_nozzle(default_nozzle, 0.4)
    universal = []
    for p in UNIVERSAL:
        lh = default_layer(nozzle, p["layer_ratio"])
        universal.append({
            "id": p["id"],
            "name": p["name"],
            "description": p["description"],
            "layer_ratio": p["layer_ratio"],
            "nozzle": nozzle,
            "layer_height": lh,
            "infill": p["infill"],
            "walls": p["walls"],
            "top_layers": p["top_layers"],
            "bottom_layers": p["bottom_layers"],
            "supports": p["supports"],
        })
    presets = []
    for raw in (saved_presets or []):
        c = clean_preset(raw)
        if c and c["id"]:
            presets.append(c)
    return {
        "universal": universal,
        "presets": presets,
        "nozzles": list(NOZZLES),
        "supports": list(SUPPORTS),
    }


def resolve(profile_id=None, tune=None, saved_presets=None, default_nozzle: float = 0.4) -> dict:
    """Resolve a profile ID + optional user tunes into concrete settings for Orca and PancakeSlicer.

    profile_id may be a universal ID ('draft', 'everyday', 'strong', 'fine'),
    a saved user preset ID, or a legacy ID ('standard', 'minis', 'minis02').
    """
    pid = str(profile_id or "everyday").strip()
    saved_map = {}
    for raw in (saved_presets or []):
        c = clean_preset(raw)
        if c and c["id"]:
            saved_map[c["id"]] = c

    nozzle = clamp_nozzle(default_nozzle, 0.4)
    base_id = "everyday"
    name = "Everyday"
    explicit_layer = None
    infill = UNIVERSAL_BY_ID["everyday"]["infill"]
    walls = UNIVERSAL_BY_ID["everyday"]["walls"]
    top_layers = UNIVERSAL_BY_ID["everyday"]["top_layers"]
    bottom_layers = UNIVERSAL_BY_ID["everyday"]["bottom_layers"]
    supports = UNIVERSAL_BY_ID["everyday"]["supports"]
    resolved_id = "everyday"

    if pid in saved_map:
        pr = saved_map[pid]
        resolved_id = pr["id"]
        name = pr["name"]
        base_id = pr["base"]
        nozzle = pr["nozzle"]
        explicit_layer = pr["layer_height"]
        infill = pr["infill"]
        walls = pr["walls"]
        top_layers = pr["top_layers"]
        bottom_layers = pr["bottom_layers"]
        supports = pr["supports"]
    elif pid in UNIVERSAL_BY_ID:
        p = UNIVERSAL_BY_ID[pid]
        resolved_id = p["id"]
        name = p["name"]
        base_id = p["id"]
        infill = p["infill"]
        walls = p["walls"]
        top_layers = p["top_layers"]
        bottom_layers = p["bottom_layers"]
        supports = p["supports"]
    elif pid in LEGACY:
        lg = LEGACY[pid]
        p = UNIVERSAL_BY_ID[lg["base"]]
        resolved_id = pid
        name = p["name"]
        base_id = lg["base"]
        nozzle = lg["nozzle"]
        explicit_layer = lg["layer_height"]
        infill = p["infill"]
        walls = p["walls"]
        top_layers = p["top_layers"]
        bottom_layers = p["bottom_layers"]
        supports = lg.get("supports", p["supports"])

    base = UNIVERSAL_BY_ID[base_id]
    tuned = False
    if isinstance(tune, dict) and tune:
        if tune.get("nozzle") is not None:
            new_n = clamp_nozzle(tune.get("nozzle"), nozzle)
            if abs(new_n - nozzle) > 1e-6:
                nozzle = new_n
                explicit_layer = None  # recompute layer height for new nozzle unless also explicitly given
                tuned = True
        if tune.get("layer_height") is not None:
            explicit_layer = clamp_layer(tune.get("layer_height"), nozzle, default_layer(nozzle, base["layer_ratio"]))
            tuned = True
        if tune.get("infill") is not None:
            infill = _clamp_int(tune.get("infill"), 0, 100, infill)
            tuned = True
        if tune.get("walls") is not None:
            walls = _clamp_int(tune.get("walls"), 1, 12, walls)
            tuned = True
        if tune.get("top_layers") is not None:
            top_layers = _clamp_int(tune.get("top_layers"), 1, 20, top_layers)
            tuned = True
        if tune.get("bottom_layers") is not None:
            bottom_layers = _clamp_int(tune.get("bottom_layers"), 1, 20, bottom_layers)
            tuned = True
        if tune.get("supports") is not None:
            supports = clean_supports(tune.get("supports"), supports)
            tuned = True

    lh = explicit_layer if explicit_layer is not None else default_layer(nozzle, base["layer_ratio"])
    lh = clamp_layer(lh, nozzle, default_layer(nozzle, base["layer_ratio"]))

    # Orca/PancakeSlicer settings map: math-driven technical settings + high-level user settings
    s = computed_math(nozzle, lh)
    s["wall_loops"] = str(walls)
    s["sparse_infill_density"] = f"{infill}%"
    s["top_shell_layers"] = str(top_layers)
    s["bottom_shell_layers"] = str(bottom_layers)
    if supports == "off":
        s["enable_support"] = "0"
    elif supports == "normal":
        s["enable_support"] = "1"
        s["support_type"] = "normal(auto)"
    else:
        s["enable_support"] = "1"
        s["support_type"] = "tree(auto)"

    # Closest legacy Orca base preset for orca/prints-estimate.py (keeps older watchers compatible!)
    if nozzle <= 0.25:
        orca_profile = "minis02"
    elif base_id == "fine" or supports != "off" or lh <= 0.14:
        orca_profile = "minis"
    else:
        orca_profile = "standard"

    sig_payload = json.dumps(
        {"nozzle": nozzle, "orca": orca_profile, "settings": s},
        sort_keys=True,
        separators=(",", ":"),
    )
    sig = hashlib.sha1(sig_payload.encode("utf-8")).hexdigest()[:12]

    return {
        "id": resolved_id,
        "name": name,
        "base": base_id,
        "nozzle": nozzle,
        "layer_height": lh,
        "infill": infill,
        "walls": walls,
        "top_layers": top_layers,
        "bottom_layers": bottom_layers,
        "supports": supports,
        "tuned": tuned,
        "orca_profile": orca_profile,
        "settings": s,
        "sig": sig,
    }
