"""Universal dynamic print profiles, rich OrcaSlicer tuning, and user/agent-saved presets.

Four universal starter profiles (Draft, Everyday, Strong, Fine detail) adapt
automatically to any printer, nozzle diameter, and layer height. High-level
controls cover Quality, Strength, Speed, Support, Adhesion/Thermal, and
arbitrary OrcaSlicer key/value overrides (`extra`) plus free-text `notes` so
both people and AI assistants (like Claude) can build and iterate presets over
time from print photos and notes.

Predictable math-driven technical settings (line widths, first-layer height,
support Z distances) are calculated automatically from nozzle diameter and
layer height unless explicitly overridden.
"""
import hashlib
import json
import math
import re

NOZZLES = (0.2, 0.4, 0.6, 0.8)
SUPPORTS = ("off", "tree", "normal")
SUPPORT_STYLES = ("default", "tree_organic", "tree_slim", "tree_strong", "tree_hybrid", "snug", "grid")
WALL_GENERATORS = ("classic", "arachne")
WALL_ORDERS = ("inner wall/outer wall", "outer wall/inner wall")
SEAM_POSITIONS = ("aligned", "nearest", "back", "random")
IRONING_TYPES = ("no ironing", "top", "topmost", "all solid")
INFILL_PATTERNS = ("gyroid", "grid", "cubic", "adaptivecubic", "crosshatch", "triangles", "rectilinear", "lightning")
BRIM_TYPES = ("auto_brim", "no_brim", "outer_only", "outer_and_inner")

# Four universal profiles that adapt across printers, nozzle sizes, and layer heights.
UNIVERSAL = (
    {
        "id": "draft",
        "name": "Draft",
        "description": "Fast test prints with thicker layers and light infill",
        "layer_ratio": 0.70,
        "infill": 10,
        "infill_pattern": "grid",
        "walls": 2,
        "top_layers": 3,
        "bottom_layers": 3,
        "supports": "off",
        "support_style": "default",
        "support_threshold": 30,
        "support_on_build_plate_only": False,
        "wall_generator": "classic",
        "wall_order": "inner wall/outer wall",
        "seam_position": "aligned",
        "ironing": "no ironing",
        "brim": "auto_brim",
    },
    {
        "id": "everyday",
        "name": "Everyday",
        "description": "Balanced speed and strength for daily prints",
        "layer_ratio": 0.50,
        "infill": 15,
        "infill_pattern": "gyroid",
        "walls": 2,
        "top_layers": 4,
        "bottom_layers": 3,
        "supports": "off",
        "support_style": "default",
        "support_threshold": 30,
        "support_on_build_plate_only": False,
        "wall_generator": "classic",
        "wall_order": "inner wall/outer wall",
        "seam_position": "aligned",
        "ironing": "no ironing",
        "brim": "auto_brim",
    },
    {
        "id": "strong",
        "name": "Strong",
        "description": "Four walls, 25% infill and thicker shells for functional parts",
        "layer_ratio": 0.50,
        "infill": 25,
        "infill_pattern": "gyroid",
        "walls": 4,
        "top_layers": 6,
        "bottom_layers": 5,
        "supports": "off",
        "support_style": "default",
        "support_threshold": 30,
        "support_on_build_plate_only": False,
        "wall_generator": "classic",
        "wall_order": "inner wall/outer wall",
        "seam_position": "aligned",
        "ironing": "no ironing",
        "brim": "auto_brim",
    },
    {
        "id": "fine",
        "name": "Fine detail",
        "description": "Thin layers, extra shells and organic tree supports for figures and detail",
        "layer_ratio": 0.30,
        "infill": 15,
        "infill_pattern": "gyroid",
        "walls": 3,
        "top_layers": 5,
        "bottom_layers": 4,
        "supports": "tree",
        "support_style": "tree_organic",
        "support_threshold": 30,
        "support_on_build_plate_only": False,
        "wall_generator": "arachne",
        "wall_order": "inner wall/outer wall",
        "seam_position": "back",
        "ironing": "no ironing",
        "brim": "no_brim",
    },
)

UNIVERSAL_BY_ID = {p["id"]: p for p in UNIVERSAL}

# Legacy profile IDs kept working for existing API callers, queue items, and auto-estimates.
LEGACY = {
    "standard": {"base": "everyday", "nozzle": 0.4, "layer_height": 0.20},
    "minis": {"base": "fine", "nozzle": 0.4, "layer_height": 0.12, "supports": "tree"},
    "minis02": {"base": "fine", "nozzle": 0.2, "layer_height": 0.08, "supports": "tree"},
}

# Optional numeric fields: (preset_key, orca_key, lo, hi, decimals, suffix)
OPTIONAL_NUMBERS = (
    ("first_layer_height", "initial_layer_print_height", 0.04, 1.2, 2, ""),
    ("elefant_foot", "elefant_foot_compensation", 0.0, 1.0, 2, ""),
    ("infill_overlap", "infill_wall_overlap", 0.0, 80.0, 0, "%"),
    ("outer_wall_speed", "outer_wall_speed", 5.0, 600.0, 0, ""),
    ("inner_wall_speed", "inner_wall_speed", 5.0, 600.0, 0, ""),
    ("infill_speed", "sparse_infill_speed", 5.0, 800.0, 0, ""),
    ("first_layer_speed", "initial_layer_speed", 5.0, 200.0, 0, ""),
    ("travel_speed", "travel_speed", 20.0, 1200.0, 0, ""),
    ("support_top_z", "support_top_z_distance", 0.0, 1.0, 2, ""),
    ("support_bottom_z", "support_bottom_z_distance", 0.0, 1.0, 2, ""),
    ("brim_width", "brim_width", 0.0, 30.0, 1, ""),
    ("flow_ratio", "filament_flow_ratio", 0.5, 1.5, 3, ""),
    ("nozzle_temp", "nozzle_temperature", 150.0, 350.0, 0, ""),
    ("bed_temp", "hot_plate_temp", 0.0, 130.0, 0, ""),
)

_NAME_RE = re.compile(r'[\\/:*?"<>|]')
_ORCA_KEY_RE = re.compile(r"^[a-z0-9_]{1,64}$")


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
    except (TypeError, ValueError, OverflowError):
        return default


def _opt_float(v, lo: float, hi: float, decimals: int):
    if v in (None, ""):
        return None
    try:
        x = float(str(v).rstrip("%").strip())
        if not math.isfinite(x):
            return None
        x = max(lo, min(hi, x))
        return int(round(x)) if decimals == 0 else round(x, decimals)
    except (TypeError, ValueError):
        return None


def _pick_choice(v, choices: tuple, default: str) -> str:
    s = str(v or "").strip().lower()
    for c in choices:
        if c.lower() == s:
            return c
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


def clean_extra(raw) -> dict:
    """Validate arbitrary OrcaSlicer key->value overrides (up to 250 safe keys)."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in list(raw.items())[:250]:
        ks = str(k or "").strip()
        if not _ORCA_KEY_RE.match(ks) or v in (None, ""):
            continue
        if isinstance(v, bool):
            sv = "1" if v else "0"
        else:
            sv = str(v).replace("\r", " ").replace("\n", " ").strip()[:200]
        if sv != "":
            out[ks] = sv
    return out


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
    """Normalize a user/agent-saved preset dict; returns None if name is missing."""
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
    out = {
        "id": pid,
        "name": name,
        "base": base_id,
        "nozzle": nozzle,
        "layer_height": lh,
        "infill": _clamp_int(raw.get("infill"), 0, 100, base["infill"]),
        "infill_pattern": _pick_choice(raw.get("infill_pattern"), INFILL_PATTERNS, base["infill_pattern"]),
        "walls": _clamp_int(raw.get("walls"), 1, 12, base["walls"]),
        "top_layers": _clamp_int(raw.get("top_layers"), 1, 20, base["top_layers"]),
        "bottom_layers": _clamp_int(raw.get("bottom_layers"), 1, 20, base["bottom_layers"]),
        "supports": clean_supports(raw.get("supports"), base["supports"]),
        "support_style": _pick_choice(raw.get("support_style"), SUPPORT_STYLES, base["support_style"]),
        "support_threshold": _clamp_int(raw.get("support_threshold"), 1, 80, base["support_threshold"]),
        "support_on_build_plate_only": bool(raw.get("support_on_build_plate_only", base["support_on_build_plate_only"])),
        "wall_generator": _pick_choice(raw.get("wall_generator"), WALL_GENERATORS, base["wall_generator"]),
        "wall_order": _pick_choice(raw.get("wall_order"), WALL_ORDERS, base["wall_order"]),
        "seam_position": _pick_choice(raw.get("seam_position"), SEAM_POSITIONS, base["seam_position"]),
        "ironing": _pick_choice(raw.get("ironing"), IRONING_TYPES, base["ironing"]),
        "brim": _pick_choice(raw.get("brim"), BRIM_TYPES, base["brim"]),
    }
    for pkey, _okey, lo, hi, dec, _suf in OPTIONAL_NUMBERS:
        val = _opt_float(raw.get(pkey), lo, hi, dec)
        if val is not None:
            out[pkey] = val
    extra = clean_extra(raw.get("extra"))
    if extra:
        out["extra"] = extra
    notes = str(raw.get("notes") or "").strip()[:2000]
    if notes:
        out["notes"] = notes
    return out


def catalog(saved_presets=None, default_nozzle: float = 0.4) -> dict:
    """Public profile catalog sent to the UI via /api/settings and /api/presets."""
    nozzle = clamp_nozzle(default_nozzle, 0.4)
    universal = []
    for p in UNIVERSAL:
        lh = default_layer(nozzle, p["layer_ratio"])
        universal.append(dict(p, nozzle=nozzle, layer_height=lh))
    presets = []
    for raw in (saved_presets or []):
        c = clean_preset(raw)
        if c and c["id"]:
            presets.append(c)
    return {
        "universal": universal,
        "presets": presets,
        "choices": {
            "nozzles": list(NOZZLES),
            "supports": list(SUPPORTS),
            "support_styles": list(SUPPORT_STYLES),
            "wall_generators": list(WALL_GENERATORS),
            "wall_orders": list(WALL_ORDERS),
            "seam_positions": list(SEAM_POSITIONS),
            "ironing_types": list(IRONING_TYPES),
            "infill_patterns": list(INFILL_PATTERNS),
            "brim_types": list(BRIM_TYPES),
        },
    }


def resolve(profile_id=None, tune=None, saved_presets=None, default_nozzle: float = 0.4) -> dict:
    """Resolve a profile ID + optional user/agent tunes into concrete OrcaSlicer settings.

    profile_id may be a universal ID ('draft', 'everyday', 'strong', 'fine'),
    a saved preset ID, or a legacy ID ('standard', 'minis', 'minis02').
    """
    pid = str(profile_id or "everyday").strip()
    saved_map = {}
    for raw in (saved_presets or []):
        c = clean_preset(raw)
        if c and c["id"]:
            saved_map[c["id"]] = c

    base_id = "everyday"
    nozzle = clamp_nozzle(default_nozzle, 0.4)
    explicit_layer = None
    cur = dict(UNIVERSAL_BY_ID["everyday"])
    resolved_id = "everyday"
    name = cur["name"]
    opt_vals = {}
    extra = {}

    if pid in saved_map:
        pr = saved_map[pid]
        resolved_id = pr["id"]
        name = pr["name"]
        base_id = pr["base"]
        nozzle = pr["nozzle"]
        explicit_layer = pr["layer_height"]
        cur.update(pr)
        for pkey, *_ in OPTIONAL_NUMBERS:
            if pkey in pr:
                opt_vals[pkey] = pr[pkey]
        extra = dict(pr.get("extra") or {})
    elif pid in UNIVERSAL_BY_ID:
        p = UNIVERSAL_BY_ID[pid]
        resolved_id = p["id"]
        name = p["name"]
        base_id = p["id"]
        cur = dict(p)
    elif pid in LEGACY:
        lg = LEGACY[pid]
        p = UNIVERSAL_BY_ID[lg["base"]]
        resolved_id = pid
        name = p["name"]
        base_id = lg["base"]
        nozzle = lg["nozzle"]
        explicit_layer = lg["layer_height"]
        cur = dict(p)
        if "supports" in lg:
            cur["supports"] = lg["supports"]

    base = UNIVERSAL_BY_ID[base_id]
    tuned = False
    if isinstance(tune, dict) and tune:
        if tune.get("nozzle") is not None:
            new_n = clamp_nozzle(tune.get("nozzle"), nozzle)
            if abs(new_n - nozzle) > 1e-6:
                nozzle = new_n
                explicit_layer = None
                tuned = True
        if tune.get("layer_height") is not None:
            explicit_layer = clamp_layer(tune.get("layer_height"), nozzle, default_layer(nozzle, base["layer_ratio"]))
            tuned = True
        for k, lo, hi in (("infill", 0, 100), ("walls", 1, 12), ("top_layers", 1, 20),
                          ("bottom_layers", 1, 20), ("support_threshold", 1, 80)):
            if tune.get(k) is not None:
                cur[k] = _clamp_int(tune.get(k), lo, hi, cur[k])
                tuned = True
        if tune.get("supports") is not None:
            cur["supports"] = clean_supports(tune.get("supports"), cur["supports"])
            tuned = True
        if tune.get("support_on_build_plate_only") is not None:
            cur["support_on_build_plate_only"] = bool(tune.get("support_on_build_plate_only"))
            tuned = True
        for k, choices in (
            ("infill_pattern", INFILL_PATTERNS),
            ("support_style", SUPPORT_STYLES),
            ("wall_generator", WALL_GENERATORS),
            ("wall_order", WALL_ORDERS),
            ("seam_position", SEAM_POSITIONS),
            ("ironing", IRONING_TYPES),
            ("brim", BRIM_TYPES),
        ):
            if tune.get(k) is not None:
                cur[k] = _pick_choice(tune.get(k), choices, cur[k])
                tuned = True
        for pkey, _okey, lo, hi, dec, _suf in OPTIONAL_NUMBERS:
            if pkey in tune:
                val = _opt_float(tune.get(pkey), lo, hi, dec)
                if val is None:
                    opt_vals.pop(pkey, None)
                else:
                    opt_vals[pkey] = val
                tuned = True
        if isinstance(tune.get("extra"), dict):
            extra.update(clean_extra(tune.get("extra")))
            tuned = True

    lh = explicit_layer if explicit_layer is not None else default_layer(nozzle, base["layer_ratio"])
    lh = clamp_layer(lh, nozzle, default_layer(nozzle, base["layer_ratio"]))

    # Start with automatic math-driven settings, then apply structured fields, optional numbers, and extra Orca keys
    s = computed_math(nozzle, lh)
    s["wall_loops"] = str(cur["walls"])
    s["sparse_infill_density"] = f"{cur['infill']}%"
    s["sparse_infill_pattern"] = cur["infill_pattern"]
    s["top_shell_layers"] = str(cur["top_layers"])
    s["bottom_shell_layers"] = str(cur["bottom_layers"])
    s["wall_generator"] = cur["wall_generator"]
    s["wall_sequence"] = cur["wall_order"]
    s["seam_position"] = cur["seam_position"]
    s["ironing_type"] = cur["ironing"]
    s["brim_type"] = cur["brim"]
    if cur["supports"] == "off":
        s["enable_support"] = "0"
    else:
        s["enable_support"] = "1"
        s["support_type"] = "normal(auto)" if cur["supports"] == "normal" else "tree(auto)"
        s["support_style"] = cur["support_style"]
        s["support_threshold_angle"] = str(cur["support_threshold"])
        s["support_on_build_plate_only"] = "1" if cur["support_on_build_plate_only"] else "0"

    for pkey, okey, _lo, _hi, _dec, suf in OPTIONAL_NUMBERS:
        if pkey in opt_vals:
            s[okey] = _fmt(opt_vals[pkey]) + suf
    if extra:
        s.update(extra)

    # Closest legacy Orca base preset for orca/prints-estimate.py (keeps older watchers compatible)
    if nozzle <= 0.25:
        orca_profile = "minis02"
    elif base_id == "fine" or cur["supports"] != "off" or lh <= 0.14:
        orca_profile = "minis"
    else:
        orca_profile = "standard"

    sig_payload = json.dumps(
        {"nozzle": nozzle, "orca": orca_profile, "settings": s},
        sort_keys=True,
        separators=(",", ":"),
    )
    sig = hashlib.sha1(sig_payload.encode("utf-8")).hexdigest()[:12]

    out = {
        "id": resolved_id,
        "name": name,
        "base": base_id,
        "nozzle": nozzle,
        "layer_height": lh,
        "infill": cur["infill"],
        "infill_pattern": cur["infill_pattern"],
        "walls": cur["walls"],
        "top_layers": cur["top_layers"],
        "bottom_layers": cur["bottom_layers"],
        "supports": cur["supports"],
        "support_style": cur["support_style"],
        "support_threshold": cur["support_threshold"],
        "support_on_build_plate_only": cur["support_on_build_plate_only"],
        "wall_generator": cur["wall_generator"],
        "wall_order": cur["wall_order"],
        "seam_position": cur["seam_position"],
        "ironing": cur["ironing"],
        "brim": cur["brim"],
        "tuned": tuned,
        "orca_profile": orca_profile,
        "settings": s,
        "sig": sig,
    }
    out.update(opt_vals)
    if extra:
        out["extra"] = extra
    return out
