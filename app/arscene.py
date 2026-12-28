"""AR scene for iPhone Quick Look (USDZ) and Android Scene Viewer (GLB): one scene with the viewer's
models side by side (plus an optional size reference), quadric-decimated per filament, crease-angle
smooth normals, PBR finishes and a rainbow texture.
numpy only; pyfqmr (vendored in lib/) for decimation, meshio.simplify as a fallback.

build_usdz(items, ref=None, max_faces=400_000) -> bytes
build_glb(items, ref=None, max_faces=400_000) -> bytes
build_both(items, ref=None, max_faces=400_000) -> (usdz_bytes, glb_bytes)
"""
import json
import struct
import threading
import zlib

import numpy as np

UNIT = 100.0          # points are written in 0.01 mm; the root Xform scales them to metres
CREASE_DEG = 35.0
RAINBOW_MM = 12.0     # one red..violet cycle per 12 mm of printed height
DEFAULT = ("#B9BFC7", "plain")
_lock = threading.Lock()  # pyfqmr keeps its mesh in C++ globals


# ---------------------------------------------------------------- mesh helpers
def _weld(tris):
    """Triangle soup (n,3,3) -> (V float64 (m,3), F int64 (n,3)) merging vertices closer than ~1 µm."""
    flat = tris.reshape(-1, 3).astype(np.float64)
    lo = flat.min(0)
    ext = float((flat.max(0) - lo).max()) or 1.0
    res = min(1000.0, (2 ** 21 - 2) / ext)
    q = np.round((flat - lo) * res).astype(np.int64)
    key = (q[:, 0] << 42) | (q[:, 1] << 21) | q[:, 2]
    _, first, inv = np.unique(key, return_index=True, return_inverse=True)
    V = flat[first]
    F = inv.reshape(-1, 3).astype(np.int64)
    good = (F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])
    return V, F, good


def _compact(V, F):
    used, inv = np.unique(F.ravel(), return_inverse=True)
    return V[used], inv.reshape(-1, 3)


def _decimate_group(V, F, target, border=True):
    import pyfqmr
    s = pyfqmr.Simplify()
    s.setMesh(np.ascontiguousarray(V, dtype=np.float64), np.ascontiguousarray(F, dtype=np.int32))
    s.simplify_mesh(target_count=int(target), aggressiveness=7, update_rate=5, max_iterations=120,
                    preserve_border=border, verbose=False)
    v, f, _ = s.getMesh()
    return v, f.astype(np.int64)


def _decimate(tris, slots, budget):
    """Returns (V, F, S) welded. Each filament region is decimated on its own with its borders kept, so
    colour borders stay crisp and regions still meet without cracks."""
    V, F, good = _weld(tris)
    F, S = F[good], slots[good]
    n = len(F)
    if n <= budget:
        return V, F, S
    try:
        import pyfqmr  # noqa: F401
    except Exception:
        import meshio
        t, s = meshio.simplify(V[F].astype(np.float32), S, budget)
        V, F, good = _weld(t)
        return V, F[good], s[good]
    vals, counts = np.unique(S, return_counts=True)
    ratio = budget / n
    for attempt in range(2):
        parts_v, parts_f, parts_s, off = [], [], [], 0
        with _lock:
            for sl, c in zip(vals.tolist(), counts.tolist()):
                gv, gf = _compact(V, F[S == sl])
                tgt = int(c * ratio)
                if c > 64 and tgt < c:
                    gv, gf = _decimate_group(gv, gf, max(tgt, 16))
                parts_v.append(gv)
                parts_f.append(gf + off)
                parts_s.append(np.full(len(gf), sl, dtype=np.uint8))
                off += len(gv)
        tot = sum(len(f) for f in parts_f)
        if tot <= budget * 1.15 or attempt:
            break
        ratio *= budget / tot * 0.95  # region borders limited the collapse; aim lower once
    Vd = np.concatenate(parts_v)
    Fd = np.concatenate(parts_f)
    Sd = np.concatenate(parts_s)
    V2, F2, good = _weld(Vd[Fd])  # re-join the regions along their (kept) borders
    return V2, F2[good], Sd[good]


def _corner_normals(V, F, crease_deg=CREASE_DEG, chunk=2_000_000):
    """Per corner (3n,3) normals: angle-weighted average of the faces around the corner's vertex whose normal is
    within crease_deg of this corner's face. Soft edges come out smooth, hard edges stay sharp."""
    p = V[F]
    e1, e2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    fn = np.cross(e1, e2)
    ln = np.linalg.norm(fn, axis=1)
    un = fn / np.maximum(ln, 1e-30)[:, None]
    # corner angles
    a = p[:, [1, 2, 0]] - p
    b = p[:, [2, 0, 1]] - p
    la = np.linalg.norm(a, axis=2)
    lb = np.linalg.norm(b, axis=2)
    cosang = np.einsum("ijk,ijk->ij", a, b) / np.maximum(la * lb, 1e-30)
    ang = np.arccos(np.clip(cosang, -1, 1)).ravel()
    cv = F.ravel()
    C = len(cv)
    order = np.argsort(cv, kind="stable")
    counts = np.bincount(cv, minlength=len(V))
    starts = np.concatenate([[0], np.cumsum(counts)[:-1]])
    deg = counts[cv]
    cos_t = np.cos(np.radians(crease_deg))
    acc = np.zeros((C, 3))
    # pairs (corner a, every corner b on the same vertex), processed in chunks of corners
    cum = np.cumsum(deg)
    c0 = 0
    while c0 < C:
        base = cum[c0 - 1] if c0 else 0
        c1 = int(np.searchsorted(cum, base + chunk, side="right"))
        c1 = max(c1, c0 + 1)
        c1 = min(c1, C)
        d = deg[c0:c1]
        ai = np.repeat(np.arange(c0, c1), d)
        within = np.arange(len(ai)) - np.repeat(np.cumsum(d) - d, d)
        bi = order[np.repeat(starts[cv[c0:c1]], d) + within]
        fa, fb = ai // 3, bi // 3
        m = np.einsum("ij,ij->i", un[fa], un[fb]) >= cos_t
        ai, bi, fb = ai[m], bi[m], fb[m]
        w = un[fb] * ang[bi][:, None]
        for k in range(3):
            acc[c0:c1, k] += np.bincount(ai - c0, weights=w[:, k], minlength=c1 - c0)
        c0 = c1
    nl = np.linalg.norm(acc, axis=1)
    bad = nl < 1e-12
    acc[bad] = np.repeat(un, 3, axis=0)[bad]
    nl[bad] = 1.0
    return acc / nl[:, None]


# ---------------------------------------------------------------- reference primitives (mm, Z-up)
def _grid_tris(P):
    """P (rows, cols, 3) surface grid, cols wrap around. -> triangles, outward for CCW-from-outside rows."""
    a = P[:-1]
    b = np.roll(P, -1, axis=1)[:-1]
    c = P[1:]
    d = np.roll(P, -1, axis=1)[1:]
    t1 = np.stack([a, b, d], axis=2).reshape(-1, 3, 3)
    t2 = np.stack([a, d, c], axis=2).reshape(-1, 3, 3)
    return np.concatenate([t1, t2])


def _revolve(profile, segs=48):
    """profile: list of (r, z) from bottom to top. Surface of revolution about Z, caps where r=0 ends."""
    th = np.linspace(0, 2 * np.pi, segs, endpoint=False)
    pr = np.asarray(profile, dtype=np.float64)
    P = np.stack([pr[:, 0:1] * np.cos(th), pr[:, 0:1] * np.sin(th), np.repeat(pr[:, 1:2], segs, 1)], axis=2)
    t = _grid_tris(P)
    e = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)
    return t[e > 1e-9]


def _cyl(r0, r1, h, z0=0.0, segs=48):
    return _revolve([(0, z0), (r0, z0), (r1, z0 + h), (0, z0 + h)], segs)


def _sphere(r, zc, rings=16, segs=32):
    a = np.linspace(-np.pi / 2, np.pi / 2, rings + 1)
    return _revolve([(r * np.cos(x), zc + r * np.sin(x)) for x in a], segs)


def _capsule(r, length, zc, rings=8, segs=32):
    lo = [(r * np.cos(x), zc - length / 2 + r * np.sin(x)) for x in np.linspace(-np.pi / 2, 0, rings + 1)]
    hi = [(r * np.cos(x), zc + length / 2 + r * np.sin(x)) for x in np.linspace(0, np.pi / 2, rings + 1)]
    return _revolve(lo + hi, segs)


def _box(sx, sy, sz, zc):
    c = np.array([[x, y, z] for z in (-1, 1) for y in (-1, 1) for x in (-1, 1)], dtype=np.float64)
    c *= np.array([sx, sy, sz]) / 2
    c[:, 2] += zc
    q = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    return np.array([[c[a], c[b], c[cc]] for a, b, cc, d in q] + [[c[a], c[cc], c[d]] for a, b, cc, d in q])


def _ref_parts(key):
    """[(tris mm Z-up centred on x=y=0, (hex, finish))]"""
    if key == "mini":
        return [(_cyl(16, 15, 3.5), ("#2b2f36", "plain")),
                (np.concatenate([_capsule(5.2, 16, 16.7), _sphere(4, 34)]), ("#9fb6cf", "plain"))]
    if key == "quarter":
        t = _cyl(12.13, 12.13, 1.75, -0.875, 64)
        t = t[..., [0, 2, 1]] * np.array([1, -1, 1])  # axis along Y (swap y/z keeps winding with the flip)
        t[..., 2] += 12.13
        return [(t, ("#c9ccd1", "metal"))]
    if key == "aa":
        return [(_cyl(7.25, 7.25, 47), ("#2a6bc9", "plain")), (_cyl(2.75, 2.75, 3.5, 47, 24), ("#c9ccd1", "metal"))]
    if key == "card":
        return [(_box(85.6, 0.76, 53.98, 26.99), ("#3f6fb5", "plain"))]
    if key == "can":
        return [(_cyl(33, 33, 122, 0, 64), ("#c0392b", "plain"))]
    if key == "person":
        return [(np.concatenate([_capsule(170, 1180, 760), _sphere(110, 1640)]), ("#9fb6cf", "plain"))]
    return []


# ---------------------------------------------------------------- materials
def _material(hexc, finish):
    """-> (rgb linear or None for rainbow, roughness, metallic, brightness)"""
    f = (finish or "plain").lower()
    if f == "metal":
        rough, metal, bright = 0.3, 1.0, 1.0
    elif "matte" in f:
        rough, metal, bright = 0.9, 0.0, 1.0
    elif "silk" in f:
        rough, metal, bright = 0.25, 0.35, 1.12
    else:
        rough, metal, bright = 0.55, 0.0, 1.0
    if str(hexc).lower() == "rainbow":
        return None, rough, metal, bright
    h = str(hexc).lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    try:
        rgb = [int(h[j:j + 2], 16) / 255 for j in (0, 2, 4)]
    except ValueError:
        rgb = [int(DEFAULT[0][j:j + 2], 16) / 255 for j in (1, 3, 5)]
    rgb = [min(1.0, (c ** 2.2) * bright) for c in rgb]
    return rgb, rough, metal, bright


def _rainbow_png(h=192, w=4):
    stops = np.array([[228, 3, 3], [255, 140, 0], [255, 237, 0], [0, 168, 60], [0, 77, 255], [117, 7, 135]], float)
    n = len(stops)
    t = (np.arange(h) + 0.5) / h * n
    i0 = np.floor(t).astype(int) % n
    fr = (t - np.floor(t))[:, None]
    col = stops[i0] * (1 - fr) + stops[(i0 + 1) % n] * fr
    rows = np.repeat(col[::-1, None, :], w, axis=1).astype(np.uint8)  # row 0 = top of the image = v 1
    raw = b"".join(b"\0" + r.tobytes() for r in rows)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- usda text
def _fmt_vecs(a, nd=None):
    a = np.round(a, nd) if nd is not None else np.round(a).astype(np.int64)
    s = list(map(str, a.ravel().tolist()))
    if a.shape[1] == 3:
        return ",".join("(" + x + "," + y + "," + z + ")" for x, y, z in zip(s[0::3], s[1::3], s[2::3]))
    return ",".join("(" + x + "," + y + ")" for x, y in zip(s[0::2], s[1::2]))


def _zip(files):
    """Stored zip with every file's data 64-byte aligned (USDZ)."""
    out = bytearray()
    cd = bytearray()
    for name, body in files:
        nm = name.encode()
        pad = (-(len(out) + 30 + len(nm) + 4)) % 64
        extra = struct.pack("<HH", 0x1986, pad) + b"\0" * pad
        crc = zlib.crc32(body) & 0xFFFFFFFF
        off = len(out)
        out += struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 0, crc, len(body), len(body), len(nm),
                           len(extra)) + nm + extra
        assert len(out) % 64 == 0
        out += body
        cd += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 0, 0, 0, crc, len(body), len(body),
                          len(nm), 0, 0, 0, 0, 0, off) + nm
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(files), len(files), len(cd), len(out), 0)
    return bytes(out + cd + end)


# ---------------------------------------------------------------- main
def _prepare(V, F, S, keymap, place):
    """Welded mesh in mm (Z-up, model space) -> list of (mat_key, P (k,3) mm world, N (k,3), idx (m,3))."""
    p = V[F]
    good = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) > 1e-12
    F, S = F[good], S[good]
    Vw = place(V)
    cn = _corner_normals(Vw, F)
    out = []
    keys = [keymap(s) for s in range(256)]
    uniq = list(dict.fromkeys(keys))
    kid = np.array([uniq.index(k) for k in keys])[S]
    for j in np.unique(kid).tolist():
        key = uniq[j]
        m = np.flatnonzero(kid == j)
        cv = F[m].ravel()
        nq = np.round((cn.reshape(-1, 3, 3)[m].reshape(-1, 3) + 1) * 100).astype(np.int64)
        k = (cv << 33) | (nq[:, 0] << 22) | (nq[:, 1] << 11) | nq[:, 2]
        _, first, inv = np.unique(k, return_index=True, return_inverse=True)
        out.append((key, Vw[cv[first]], cn.reshape(-1, 3, 3)[m].reshape(-1, 3)[first], inv.reshape(-1, 3)))
    return out


def _build_parts(items, ref=None, max_faces=400_000):
    """Prepare all models and optional reference object into (parts, shift_mm)."""
    parts = []  # (mat_key, P mm world, N, idx)
    ref_parts = _ref_parts(ref.get("key")) if ref else []
    ref_faces = sum(len(t) for t, _ in ref_parts)
    total = sum(len(it["tris"]) for it in items) or 1
    budget_all = max(1000, max_faces - ref_faces)

    for it in items:
        tris = np.asarray(it["tris"], dtype=np.float32)
        if not len(tris):
            continue
        n = len(tris)
        slots = it.get("slots")
        slots = np.zeros(n, dtype=np.uint8) if slots is None else np.asarray(slots, dtype=np.uint8)
        k = float(it.get("scale") or 100) / 100.0
        flat = tris.reshape(-1, 3)
        lo, hi = flat.min(0).astype(np.float64), flat.max(0).astype(np.float64)
        cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
        x0 = float(it.get("x") or 0)
        colours = {int(a): b for a, b in (it.get("colours") or {}).items()}
        dflt = tuple(it.get("default") or DEFAULT)

        def keymap(s, colours=colours, dflt=dflt):
            hexc, fin = colours.get(s) or dflt
            return (str(hexc).lower(), (fin or "plain").lower())

        def place(V, k=k, cx=cx, cy=cy, x0=x0):  # z from the decimated mesh so it rests exactly on the floor
            return np.stack([(V[:, 0] - cx) * k + x0, (V[:, 1] - cy) * k, (V[:, 2] - V[:, 2].min()) * k], axis=1)

        budget = max(500, int(budget_all * n / total))
        if n > 2 * budget:      # a huge mesh does not fit the helper's memory at full size: thin it first
            import meshio
            tris, slots = meshio.simplify(tris, slots, 2 * budget)
        V, F, S = _decimate(tris, slots, budget)
        parts += _prepare(V, F, S, keymap, place)

    if ref_parts:
        rx = float(ref.get("x") or 0)
        for t, (hexc, fin) in ref_parts:
            V, F, good = _weld(t)
            parts += _prepare(V, F[good], np.zeros(int(good.sum()), np.uint8), lambda s, h=hexc, f=fin: (h, f),
                              lambda V, rx=rx: V + np.array([rx, 0, 0]))

    if not parts:
        import meshio
        raise meshio.MeshError("This model has no surface to show in AR: all its triangles are flat. "
                               "Export it again from the program it was made in.")
    xs = np.concatenate([[P[:, 0].min(), P[:, 0].max()] for _, P, _, _ in parts])
    shift = (xs.min() + xs.max()) / 2
    return parts, shift


def _encode_usdz(parts, shift) -> bytes:
    # materials
    mats = {}
    for key, *_ in parts:
        if key not in mats:
            mats[key] = "mat%d" % len(mats)
    rainbow = any(key[0] == "rainbow" for key in mats)

    L = ['#usda 1.0', '(', '    defaultPrim = "Root"', '    metersPerUnit = 1', '    upAxis = "Y"', ')', '',
         'def Xform "Root" (', '    kind = "component"', ')', '{',
         '    float3 xformOp:scale = (%g, %g, %g)' % ((1e-3 / UNIT,) * 3),
         '    uniform token[] xformOpOrder = ["xformOp:scale"]', '']
    for i, (key, P, N, idx) in enumerate(parts):
        Q = np.stack([P[:, 0] - shift, P[:, 2], -P[:, 1]], axis=1) * UNIT   # mm Z-up -> 0.01 mm Y-up
        Q = np.round(Q)
        Nn = np.stack([N[:, 0], N[:, 2], -N[:, 1]], axis=1)
        lo, hi = Q.min(0), Q.max(0)
        L += ['    def Mesh "part%d" (' % i, '        prepend apiSchemas = ["MaterialBindingAPI"]', '    )', '    {',
              '        float3[] extent = [(%d, %d, %d), (%d, %d, %d)]' % (*lo, *hi),
              '        int[] faceVertexCounts = [' + "3," * (len(idx) - 1) + '3]',
              '        int[] faceVertexIndices = [' + ",".join(map(str, idx.ravel().tolist())) + ']',
              '        point3f[] points = [' + _fmt_vecs(Q) + ']',
              '        normal3f[] normals = [' + _fmt_vecs(Nn, 2) + '] (', '            interpolation = "vertex"',
              '        )']
        if key[0] == "rainbow":
            st = np.round(P[:, 2] / RAINBOW_MM, 3).tolist()
            L += ['        texCoord2f[] primvars:st = [' + ','.join('(0,%r)' % v for v in st) + '] (',
                  '            interpolation = "vertex"', '        )']
        L += ['        uniform token subdivisionScheme = "none"', '        uniform bool doubleSided = 1',
              '        rel material:binding = </Root/Materials/%s>' % mats[key], '    }', '']
    L += ['    def Scope "Materials"', '    {']
    for (hexc, fin), name in mats.items():
        rgb, rough, metal, bright = _material(hexc, fin)
        base = '/Root/Materials/' + name
        L += ['        def Material "%s"' % name, '        {']
        if rgb is None:
            L += ['            token inputs:frame:stPrimvarName = "st"']
        L += ['            token outputs:surface.connect = <%s/PBR.outputs:surface>' % base,
              '            def Shader "PBR"', '            {', '                uniform token info:id = "UsdPreviewSurface"']
        if rgb is None:
            L += ['                color3f inputs:diffuseColor.connect = <%s/Tex.outputs:rgb>' % base]
        else:
            L += ['                color3f inputs:diffuseColor = (%.4f, %.4f, %.4f)' % tuple(rgb)]
        L += ['                float inputs:roughness = %g' % rough, '                float inputs:metallic = %g' % metal,
              '                token outputs:surface', '            }']
        if rgb is None:
            L += ['            def Shader "Tex"', '            {', '                uniform token info:id = "UsdUVTexture"',
                  '                asset inputs:file = @rainbow.png@',
                  '                float2 inputs:st.connect = <%s/ST.outputs:result>' % base,
                  '                token inputs:wrapS = "repeat"', '                token inputs:wrapT = "repeat"',
                  '                token inputs:sourceColorSpace = "sRGB"',
                  '                float4 inputs:scale = (%g, %g, %g, 1)' % ((bright,) * 3),
                  '                float3 outputs:rgb', '            }',
                  '            def Shader "ST"', '            {',
                  '                uniform token info:id = "UsdPrimvarReader_float2"',
                  '                string inputs:varname.connect = <%s.inputs:frame:stPrimvarName>' % base,
                  '                float2 outputs:result', '            }']
        L += ['        }']
    L += ['    }', '}', '']
    files = [("model.usda", "\n".join(L).encode())]
    if rainbow:
        files.append(("rainbow.png", _rainbow_png()))
    return _zip(files)


def _encode_glb(parts, shift) -> bytes:
    """Encode prepared parts (mm, Z-up) as binary glTF 2.0 (metres, Y-up, resting on floor Y=0)."""
    mats = {}
    for key, *_ in parts:
        if key not in mats:
            mats[key] = len(mats)
    rainbow = any(key[0] == "rainbow" for key in mats)
    min_z = min(float(P[:, 2].min()) for _, P, _, _ in parts)

    buf = bytearray()
    buffer_views = []
    accessors = []

    def add_view(raw, target=None):
        off = len(buf)
        buf.extend(raw)
        pad = (-len(buf)) % 4
        if pad:
            buf.extend(b"\x00" * pad)
        bv = {"buffer": 0, "byteOffset": off, "byteLength": len(raw)}
        if target is not None:
            bv["target"] = target
        buffer_views.append(bv)
        return len(buffer_views) - 1

    images, samplers, textures = [], [], []
    if rainbow:
        img_bv = add_view(_rainbow_png(256, 4))
        images.append({"bufferView": img_bv, "mimeType": "image/png"})
        samplers.append({"magFilter": 9729, "minFilter": 9729, "wrapS": 10497, "wrapT": 10497})
        textures.append({"sampler": 0, "source": 0})

    materials = []
    for (hexc, fin), mat_idx in mats.items():
        rgb, rough, metal, _bright = _material(hexc, fin)
        pbr = {"roughnessFactor": float(rough), "metallicFactor": float(metal)}
        if rgb is None:
            pbr["baseColorTexture"] = {"index": 0}
        else:
            pbr["baseColorFactor"] = [round(float(rgb[0]), 6), round(float(rgb[1]), 6), round(float(rgb[2]), 6), 1.0]
        materials.append({"name": "mat%d" % mat_idx, "pbrMetallicRoughness": pbr, "doubleSided": True})

    primitives = []
    for key, P, N, idx in parts:
        if not len(idx):
            continue
        # mm Z-up -> metres Y-up, centered in X, resting on floor Y = 0
        Q = (np.stack([P[:, 0] - shift, P[:, 2] - min_z, -P[:, 1]], axis=1) * 1e-3).astype("<f4")
        Q[Q == 0] = 0.0
        Nn = np.stack([N[:, 0], N[:, 2], -N[:, 1]], axis=1).astype(np.float64)
        ln = np.linalg.norm(Nn, axis=1, keepdims=True)
        bad = ln[:, 0] < 1e-6
        if np.any(bad):
            Nn[bad] = (0.0, 1.0, 0.0)
            ln[bad] = 1.0
        Nn = (Nn / ln).astype("<f4")

        pos_bv = add_view(Q.tobytes(), 34962)
        pos_acc = len(accessors)
        accessors.append({
            "bufferView": pos_bv,
            "componentType": 5126,
            "count": int(len(Q)),
            "type": "VEC3",
            "min": [float(x) for x in Q.min(axis=0)],
            "max": [float(x) for x in Q.max(axis=0)],
        })

        nrm_bv = add_view(Nn.tobytes(), 34962)
        nrm_acc = len(accessors)
        accessors.append({
            "bufferView": nrm_bv,
            "componentType": 5126,
            "count": int(len(Nn)),
            "type": "VEC3",
        })

        attrs = {"POSITION": pos_acc, "NORMAL": nrm_acc}
        if key[0] == "rainbow":
            uv = np.empty((len(P), 2), dtype="<f4")
            uv[:, 0] = 0.5
            uv[:, 1] = (1.0 - (P[:, 2] - min_z) / RAINBOW_MM).astype("<f4")
            uv_bv = add_view(uv.tobytes(), 34962)
            uv_acc = len(accessors)
            accessors.append({
                "bufferView": uv_bv,
                "componentType": 5126,
                "count": int(len(uv)),
                "type": "VEC2",
            })
            attrs["TEXCOORD_0"] = uv_acc

        flat_idx = idx.ravel()
        if int(flat_idx.max()) >= 65535:
            ib = flat_idx.astype("<u4")
            icomp = 5125
        else:
            ib = flat_idx.astype("<u2")
            icomp = 5123
        idx_bv = add_view(ib.tobytes(), 34963)
        idx_acc = len(accessors)
        accessors.append({
            "bufferView": idx_bv,
            "componentType": icomp,
            "count": int(len(ib)),
            "type": "SCALAR",
        })

        primitives.append({
            "attributes": attrs,
            "indices": idx_acc,
            "material": mats[key],
            "mode": 4,
        })

    gltf = {
        "asset": {"version": "2.0", "generator": "Spooldog"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": primitives}],
        "materials": materials,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(buf)}],
    }
    if rainbow:
        gltf["images"] = images
        gltf["samplers"] = samplers
        gltf["textures"] = textures

    js = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    js_pad = (-len(js)) % 4
    if js_pad:
        js += b" " * js_pad
    total_len = 12 + 8 + len(js) + 8 + len(buf)
    return (
        struct.pack("<III", 0x46546C67, 2, total_len)
        + struct.pack("<II", len(js), 0x4E4F534A) + js
        + struct.pack("<II", len(buf), 0x004E4942) + bytes(buf)
    )


def build_usdz(items, ref=None, max_faces=400_000) -> bytes:
    """items: [{"tris", "slots", "colours": {slot: (hex|"rainbow", finish)}, "default", "scale" %, "x" mm}].
    ref: None or {"key": mini|quarter|aa|card|can|person, "x": mm}. Returns USDZ bytes (metres, Y-up)."""
    parts, shift = _build_parts(items, ref=ref, max_faces=max_faces)
    return _encode_usdz(parts, shift)


def build_glb(items, ref=None, max_faces=400_000) -> bytes:
    """items: same as build_usdz. Returns binary glTF 2.0 (GLB) bytes (metres, Y-up, floor at Y=0)."""
    parts, shift = _build_parts(items, ref=ref, max_faces=max_faces)
    return _encode_glb(parts, shift)


def build_both(items, ref=None, max_faces=400_000):
    """Build USDZ and GLB from one shared scene preparation. Returns (usdz_bytes, glb_bytes)."""
    parts, shift = _build_parts(items, ref=ref, max_faces=max_faces)
    return _encode_usdz(parts, shift), _encode_glb(parts, shift)
