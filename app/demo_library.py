"""Builds a small, believable library of made-up models: the server's demo mode (SPOOLDOG_DEMO=1) and tests.

    python3 -s tests/make_fixture_library.py /tmp/some-folder     # writes <folder>/root and <folder>/data

Then start the server with PRINTS_ROOT=<folder>/root PRINTS_DATA=<folder>/data (see the project sheet).
Everything is made up and generated in plain Python (no packages), and the same every run.
"""
import base64
import io
import json
import math
import os
import struct
import sys
import time
import zipfile
import zlib

# Raise when what build() writes changes: a demo install rebuilds its library on the next start.
DEMO_VERSION = 13

# The model the welcome opens in the viewer: several colours, so it shows off colours from your spools.
SHOWCASE = "Toys & Games/Rainbow Stacker/source/stacker.3mf"

SIDES = 20  # segments around a turned shape: round enough, still small files


# ------------------------------------------------------------------ shapes: (vertices, triangles), millimetres, base at z=0
def box(wx, wy, wz, x=0.0, y=0.0, z=0.0):
    x0, x1, y0, y1 = x - wx / 2, x + wx / 2, y - wy / 2, y + wy / 2
    v = [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z), (x0, y0, z + wz), (x1, y0, z + wz), (x1, y1, z + wz), (x0, y1, z + wz)]
    t = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6), (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5)]
    return v, t


def turned(profile, n=SIDES, closed=False):
    """A shape turned around the z axis from a profile of (radius, height) points.
    Open profiles start and end on the axis; closed ones go anticlockwise (outer side upwards)."""
    v, t = [], []
    for r, z in profile:
        for k in range(n):
            a = 2 * math.pi * k / n
            v.append((r * math.cos(a), r * math.sin(a), z))
    segs = len(profile) if closed else len(profile) - 1
    for i in range(segs):
        i2 = (i + 1) % len(profile)
        for k in range(n):
            k2 = (k + 1) % n
            a, b, c, d = i * n + k, i * n + k2, i2 * n + k2, i2 * n + k
            for tri in ((a, b, c), (a, c, d)):
                if len({v[j] if abs(v[j][0]) + abs(v[j][1]) > 1e-9 else (0, 0, v[j][2]) for j in tri}) == 3:
                    t.append(tri)
    return v, t


def cylinder(r, h, n=SIDES):
    return turned([(0, 0), (r, 0), (r, h), (0, h)], n)


def cone(r, h, n=SIDES, top=0.0):
    return turned([(0, 0), (r, 0), (top, h)] + ([(0, h)] if top else []), n)


def pyramid(r, h, n=4):
    return cone(r, h, n)


def sphere(r, n=10, z=0.0):
    prof = [(0, z)] + [(r * math.sin(math.pi * i / 6), z + r - r * math.cos(math.pi * i / 6)) for i in range(1, 6)] + [(0, z + 2 * r)]
    return turned(prof, n)


def ring(outer, inner, h, n=SIDES):
    return turned([(inner, 0), (outer, 0), (outer, h), (inner, h)], n, closed=True)


def torus(big, small, n=SIDES, m=10):
    return turned([(big + small * math.cos(2 * math.pi * i / m), small + small * math.sin(2 * math.pi * i / m)) for i in range(m)], n, closed=True)


def stepped(widths, step_h, depth=None):
    """Boxes stacked from the widest to the narrowest (a ziggurat)."""
    parts = [box(w, depth or w, step_h, z=i * step_h) for i, w in enumerate(widths)]
    return merge(parts)


def star_prism(radii, h, spokes, rot=0.0):
    """A flat shape whose outline swings between the given radii (gear, star, flower, hexagon), extruded up."""
    m = spokes * len(radii)
    pts = [(radii[i % len(radii)] * math.cos(rot + 2 * math.pi * i / m), radii[i % len(radii)] * math.sin(rot + 2 * math.pi * i / m)) for i in range(m)]
    v = [(0, 0, 0), (0, 0, h)] + [(x, y, 0) for x, y in pts] + [(x, y, h) for x, y in pts]
    t = []
    for i in range(m):
        j = (i + 1) % m
        a, b, c, d = 2 + i, 2 + j, 2 + m + j, 2 + m + i
        t += [(0, b, a), (1, d, c), (a, b, c), (a, c, d)]
    return v, t


def move(mesh, dx=0.0, dy=0.0, dz=0.0):
    return [(x + dx, y + dy, z + dz) for x, y, z in mesh[0]], mesh[1]


def turn(mesh, deg):
    """The model turned deg degrees about the upright axis."""
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [(x * c - y * s, x * s + y * c, z) for x, y, z in mesh[0]], mesh[1]


def scale(mesh, f):
    return [(x * f, y * f, z * f) for x, y, z in mesh[0]], mesh[1]


def merge(parts):
    v, t = [], []
    for pv, pt in parts:
        o = len(v)
        v += pv
        t += [(a + o, b + o, c + o) for a, b, c in pt]
    return v, t


def figure(h=60, hat=True):
    """A low-poly person: legs, tapered body, arms, head and a pointed hat."""
    k = h / 60.0
    parts = [box(5 * k, 6 * k, 22 * k, x=-4 * k), box(5 * k, 6 * k, 22 * k, x=4 * k),
             move(turned([(0, 0), (11 * k, 0), (8 * k, 20 * k), (0, 20 * k)], 8), dz=22 * k),
             box(4 * k, 5 * k, 18 * k, x=-12 * k, z=24 * k), box(4 * k, 5 * k, 18 * k, x=12 * k, z=24 * k),
             move(sphere(6 * k, 8), dz=42 * k)]
    if hat:
        parts.append(move(cone(7.5 * k, 14 * k, 8), dz=52 * k))
    return merge(parts)


def on_base(mesh, d=25.0, h=3.0):
    """A tabletop mini standing on a round base of d millimetres."""
    return merge([cylinder(d / 2, h, 32), move(mesh, dz=h)])


def beast(h=50):
    """A low-poly four-legged creature with a head, tail and two wings."""
    k = h / 50.0
    legs = [box(5 * k, 5 * k, 14 * k, x=sx * 9 * k, y=sy * 8 * k) for sx in (-1, 1) for sy in (-1, 1)]
    body = box(26 * k, 40 * k, 16 * k, z=14 * k)
    neck = move(cone(6 * k, 22 * k, 6, top=3 * k), dy=22 * k, dz=22 * k)
    head = box(9 * k, 14 * k, 8 * k, y=30 * k, z=40 * k)
    tail = move(cone(4 * k, 24 * k, 6), dy=-28 * k, dz=18 * k)
    wings = [box(2 * k, 26 * k, 22 * k, x=sx * 15 * k, z=28 * k) for sx in (-1, 1)]
    return merge(legs + [body, neck, head, tail] + wings)


def robot(h=60):
    k = h / 60.0
    return merge([box(8 * k, 8 * k, 16 * k, x=-6 * k), box(8 * k, 8 * k, 16 * k, x=6 * k), box(26 * k, 14 * k, 22 * k, z=16 * k),
                  box(6 * k, 6 * k, 20 * k, x=-17 * k, z=18 * k), box(6 * k, 6 * k, 20 * k, x=17 * k, z=18 * k),
                  box(14 * k, 12 * k, 10 * k, z=38 * k), box(2 * k, 2 * k, 10 * k, z=48 * k)])


def vehicle(l=60):
    k = l / 60.0
    return merge([box(40 * k, l, 10 * k, z=6 * k), box(24 * k, 28 * k, 9 * k, y=-4 * k, z=16 * k),
                  move(turned([(0, 0), (2.4 * k, 0), (2.4 * k, 34 * k), (0, 34 * k)], 6), dy=22 * k, dz=21 * k),
                  box(6 * k, l, 6 * k, x=-22 * k), box(6 * k, l, 6 * k, x=22 * k)])


def arch(w=60, h=70):
    k = w / 60.0
    return merge([box(10 * k, 12 * k, h, x=-24 * k), box(10 * k, 12 * k, h * 0.7, x=24 * k), box(58 * k, 12 * k, 10 * k, z=h - 4)])


def tree(h=70):
    k = h / 70.0
    return merge([cylinder(4 * k, 20 * k, 8), move(cone(18 * k, 30 * k, 10), dz=14 * k), move(cone(14 * k, 28 * k, 10), dz=34 * k),
                  move(cone(9 * k, 22 * k, 10), dz=52 * k)])


def hook(h=45, reach=22):
    return merge([box(22, 6, h), box(10, reach, 6, y=reach / 2 - 3, z=h - 20), box(10, 6, 12, y=reach - 3, z=h - 20)])


def tray(w, d, h, cells):
    """A tray of open cells: a floor and a grid of walls."""
    parts = [box(w, d, 2)]
    for i in range(cells + 1):
        parts.append(box(1.6, d, h, x=-w / 2 + 0.8 + i * (w - 1.6) / cells))
    parts += [box(w, 1.6, h, y=-d / 2 + 0.8), box(w, 1.6, h, y=d / 2 - 0.8)]
    return merge(parts)


def comb(n=6, w=60):
    return merge([box(w, 18, 5)] + [box(4, 8, 14, x=-w / 2 + 6 + i * (w - 12) / (n - 1), y=-5, z=5) for i in range(n)])


def vase(r, h, wall=2.0):
    return turned([(0, 0), (r, 0), (r * 1.25, h * 0.45), (r * 0.9, h), (r * 0.9 - wall, h), (r * 1.25 - wall, h * 0.45), (r - wall, 2.5), (0, 2.5)])


def cup(r, h, wall=2.2):
    return turned([(0, 0), (r, 0), (r, h), (r - wall, h), (r - wall, 2.5), (0, 2.5)])


def pawn(h=40):
    k = h / 40.0
    return merge([turned([(0, 0), (9 * k, 0), (9 * k, 3 * k), (4 * k, 8 * k), (3 * k, 22 * k), (6 * k, 24 * k), (0, 24 * k)]), move(sphere(5.5 * k, 12), dz=22 * k)])


def rook(h=48):
    k = h / 48.0
    return merge([turned([(0, 0), (10 * k, 0), (10 * k, 4 * k), (6.5 * k, 8 * k), (6.5 * k, 34 * k), (9 * k, 36 * k), (9 * k, 40 * k), (0, 40 * k)]),
                  *[move(box(4 * k, 4 * k, 8 * k), dx=7 * k * math.cos(a), dy=7 * k * math.sin(a), dz=40 * k) for a in (0, math.pi / 2, math.pi, 3 * math.pi / 2)]])


def bishop(h=52):
    k = h / 52.0
    return merge([turned([(0, 0), (10 * k, 0), (10 * k, 4 * k), (4 * k, 10 * k), (3 * k, 28 * k), (7 * k, 31 * k), (0, 31 * k)]),
                  move(cone(6 * k, 20 * k, 12, top=0), dz=30 * k)])


def king(h=62):
    k = h / 62.0
    return merge([turned([(0, 0), (11 * k, 0), (11 * k, 4 * k), (4.5 * k, 12 * k), (4 * k, 36 * k), (9 * k, 40 * k), (7 * k, 46 * k), (0, 46 * k)]),
                  box(3 * k, 3 * k, 16 * k, z=46 * k), box(11 * k, 3 * k, 3 * k, z=54 * k)])


def top(r=22):
    return turned([(0, 0), (2, 0), (r, r * 0.8), (r, r * 0.95), (4, r * 1.1), (4, r * 2.2), (0, r * 2.2)])


def rocket(h=90):
    k = h / 90.0
    parts = [turned([(0, 0), (9 * k, 0), (10 * k, 45 * k), (6 * k, 65 * k), (0, 80 * k)])]
    for i in range(3):
        a = 2 * math.pi * i / 3
        v, t = box(2 * k, 12 * k, 22 * k, y=14 * k)
        parts.append(([(x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a), z) for x, y, z in v], t))
    return merge(parts)


def funnel(r=30, h=50):
    return turned([(4, 0), (6, 0), (6, 20), (r, h), (r - 1.8, h), (4, 20)], closed=True)


def egg_cup(r=22):
    return turned([(0, 0), (r, 0), (r * 0.9, 8), (r * 0.5, 14), (r * 0.9, 28), (r * 0.78, 28), (r * 0.4, 14), (0, 14)])


def bracket(w=40, h=50):
    return merge([box(w, 30, 5), box(w, 5, h, y=-12.5), box(5, 28, h * 0.6, x=-w / 2 + 2.5, y=2, z=5), box(5, 28, h * 0.6, x=w / 2 - 2.5, y=2, z=5)])


def stand(w=70, tilt=0.35):
    parts = [box(w, 60, 6), box(w, 6, 40, y=-10, z=6), box(w, 16, 4, y=-20 + 6, z=6)]
    return merge(parts)


def stl_bytes(mesh, name=b"spooldog demo"):
    v, t = mesh
    out = io.BytesIO()
    out.write(name.ljust(80, b"\0") + struct.pack("<I", len(t)))
    for a, b, c in t:
        p, q, r = v[a], v[b], v[c]
        u = (q[0] - p[0], q[1] - p[1], q[2] - p[2])
        w = (r[0] - p[0], r[1] - p[1], r[2] - p[2])
        n = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
        ln = math.sqrt(sum(x * x for x in n)) or 1.0
        out.write(struct.pack("<3f", *(x / ln for x in n)))
        for pt in (p, q, r):
            out.write(struct.pack("<3f", *pt))
        out.write(struct.pack("<H", 0))
    return out.getvalue()


def obj_bytes(mesh, name="spooldog demo"):
    """The same model as a Wavefront OBJ. Here a model lies flat on Z; an OBJ stands it up on Y, so its Y is
    this model's -Z and its Z is this model's Y - the same model, as another program would write it."""
    v, t = mesh
    lines = ["o " + name] + ["v %.3f %.3f %.3f" % (x, z, -y) for x, y, z in v] \
        + ["f %d %d %d" % (a + 1, b + 1, c + 1) for a, b, c in t]
    return ("\n".join(lines) + "\n").encode()


def _zip(entries):
    """A zip with fixed dates, so the same input gives the same bytes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            zi = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, data)
    return buf.getvalue()


def threemf_bytes(parts, colours, meta=None):
    """parts: [(mesh, filament number)]; colours: the filament colours, as the 3MF reader in meshio.py reads them;
    meta: {"Designer": .., "License": ..} as a slicer project carries them (read by credits.py)."""
    objs, items, cfg = [], [], []
    for i, (mesh, fil) in enumerate(parts, 1):
        v, t = mesh
        verts = "".join(f'<vertex x="{x:.3f}" y="{y:.3f}" z="{z:.3f}"/>' for x, y, z in v)
        tris = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in t)
        objs.append(f'<object id="{i}" type="model"><mesh><vertices>{verts}</vertices><triangles>{tris}</triangles></mesh></object>')
        items.append(f'<item objectid="{i}"/>')
        cfg.append(f'<object id="{i}"><metadata key="name" value="Part {i}"/><metadata key="extruder" value="{fil}"/></object>')
    model = ('<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             + "".join(f'<metadata name="{k}">{v}</metadata>' for k, v in (meta or {}).items())
             + f'<resources>{"".join(objs)}</resources><build>{"".join(items)}</build></model>')
    return _zip([
        ("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
         '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
         '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>'),
        ("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'),
        ("3D/3dmodel.model", model),
        ("Metadata/project_settings.config", json.dumps({"filament_colour": colours})),
        ("Metadata/model_settings.config", f'<?xml version="1.0"?><config>{"".join(cfg)}</config>'),
    ])


def png_bytes(w, h, pixel):
    """A small PNG from pixel(x, y) -> (r, g, b); plain Python."""
    raw = b"".join(b"\0" + b"".join(bytes(pixel(x, y)) for x in range(w)) for y in range(h))

    def chunk(kind, data):
        c = kind + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def pdf_bytes(title, lines):
    """A one-page PDF with a title and a few lines of text; plain Python."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    text = f"BT /F1 22 Tf 60 770 Td ({esc(title)}) Tj ET\n" + "".join(
        f"BT /F1 12 Tf 60 {730 - 20 * i} Td ({esc(s)}) Tj ET\n" for i, s in enumerate(lines))
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(text)} >>\nstream\n{text}endstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


def toadstool_gcode():
    """A small sliced print in two filaments, as OrcaSlicer writes one: a stem, a wider cap, supports under the cap."""
    cx, cy, lh, width = 90.0, 90.0, 0.2, 0.42
    stem_layers, layers = 60, 85
    out, at = [], [None, None]

    def poly(r, sides=28):
        return [(cx + r * math.cos(2 * math.pi * i / sides), cy + r * math.sin(2 * math.pi * i / sides)) for i in range(sides + 1)]

    def path(points):
        x, y = points[0]
        out.append("G1 X%.3f Y%.3f F9000" % (x, y))
        for nx, ny in points[1:]:
            out.append("G1 X%.3f Y%.3f E%.4f F1800" % (nx, ny, math.hypot(nx - x, ny - y) * width * lh / 2.405))
            x, y = nx, ny

    def lines(r, gap, turned, inside=0.0):
        """Straight lines across a disc of radius r, leaving a hole of radius `inside`."""
        off = -r + gap / 2
        while off < r:
            half = math.sqrt(r * r - off * off)
            hole = math.sqrt(inside * inside - off * off) if abs(off) < inside else 0.0
            for a, b in ([(-half, -hole), (hole, half)] if hole else [(-half, half)]):
                if b - a > 0.6:
                    path([(cx + off, cy + a), (cx + off, cy + b)] if turned else [(cx + a, cy + off), (cx + b, cy + off)])
            off += gap

    def feature(name):
        out.append(";TYPE:" + name)

    for n in range(layers):
        z = (n + 1) * lh
        cap = n >= stem_layers
        r = 16.0 - max(0, n - stem_layers - 14) * 0.7 if cap else 6.0
        out.extend([";LAYER_CHANGE", ";Z:%.2f" % z, ";HEIGHT:%.2f" % lh, "T%d" % cap, "G1 Z%.2f F600" % z])
        if n == 0:
            feature("Brim")
            for k in range(1, 8):
                path(poly(6.0 + k * width))
        solid = n < 3 or (cap and (n < stem_layers + 3 or n >= layers - 3))
        feature("Inner wall")
        path(poly(r - width))
        feature("Outer wall")
        path(poly(r))
        if solid:
            feature("Bottom surface" if n < 3 or n < stem_layers + 3 else "Top surface")
            lines(r - 2 * width, 0.45 if n != 0 else 0.5, n % 2)
        else:
            feature("Sparse infill")
            lines(r - 2 * width, 2.8, n % 2)
        if not cap:
            top = n >= stem_layers - 3
            feature("Support interface" if top else "Support")
            if top:
                lines(15.5, 0.8, False, 6.8)
            else:
                path(poly(14.0))
                lines(14.0, 2.6, False, 7.0)
    head = ["; HEADER_BLOCK_START", "; generated by OrcaSlicer 2.3.0 (demo file)", "; total layer number: %d" % layers,
            "; HEADER_BLOCK_END", "", "; thumbnail begin 200x200 0"]
    mini = png_bytes(200, 200, lambda x, y: (232, 163, 61) if (x - 100) ** 2 / 4900 + (y - 80) ** 2 / 2500 < 1 and y < 92
                     else (236, 235, 228) if abs(x - 100) < 24 and 92 <= y < 160 else (29, 33, 42))
    coded = base64.b64encode(mini).decode()
    head.extend("; " + coded[i:i + 76] for i in range(0, len(coded), 76))
    head.extend(["; thumbnail end", "", "M83", "G90", "G28", ";TYPE:Custom", "G1 X5 Y5 Z0.3 F6000", "G1 X120 E9 F1200"])
    took, tool = [0.0, 0.0], 0            # millimetres of filament each tool extruded, counted off the lines above
    for ln in head + out:
        if ln.startswith("T") and ln[1:].isdigit():
            tool = int(ln[1:])
        elif ln.startswith("G1 ") and " E" in ln:
            took[tool] += float(ln.split(" E", 1)[1].split(" ", 1)[0])
    g_per_mm = math.pi * (1.75 / 2) ** 2 * 1.24 / 1000     # grams of PLA per millimetre of 1.75 mm filament
    grams = [m * g_per_mm for m in took]
    tail = ["; filament used [mm] = %.2f, %.2f" % tuple(took), "; filament used [g] = %.2f, %.2f" % tuple(grams),
            "; total filament used [g] = %.2f" % sum(grams),
            "; estimated printing time (normal mode) = 48m 10s", "; CONFIG_BLOCK_START", "; filament_colour = #ECEBE4;#E8A33D",
            "; filament_type = PLA;PLA", "; layer_height = 0.2", "; line_width = 0.42", "; nozzle_diameter = 0.4",
            "; printer_model = Demo Printer 220", "; CONFIG_BLOCK_END", ""]
    return "\n".join(head + out + tail).encode()


def cookie_photo(points, dough):
    """A made-up photo for a pack: a cookie with `points` points (0: round) on a plate, on a wooden table."""
    def px(x, y):
        dx, dy = x - 80, y - 60
        r = math.hypot(dx, dy)
        edge = 30 + (8 * math.cos(points * math.atan2(dy, dx)) if points else 0)
        if r < edge:
            return dough
        if r < 52:
            return (238, 238, 232)
        return (150 + (x * 7 % 23), 104 + (y % 9), 64)
    return png_bytes(160, 120, px)


def photo(kind):
    """A made-up 'reference photo': a pot on a table in front of a wall, seen from the front or from above."""
    def px(x, y):
        if kind == "front":
            if y > 100:
                return (150 - (y - 100), 112 - (y - 100) // 2, 76)
            if 56 < y <= 100 and abs(x - 100) < 38 + (y - 56) // 4:
                return (176 - x // 8, 94, 72)
            return (212 - y // 3, 206 - y // 3, 196 - y // 4)
        d = math.hypot(x - 100, y - 72)
        return (92, 160 - int(d), 88) if d < 52 else (178 - y // 4, 168 - y // 4, 150)
    return png_bytes(200, 144, px)


# ------------------------------------------------------------------ the library
# folder -> [(file, mesh function)]; "source/" is added for the model files of a project
def _projects():
    S = "source/"
    return {
        "Home & Office": {
            "Cable Comb": [(S + "cable_comb.stl", lambda: comb())],
            "Wall Hook": [(S + "hook.stl", lambda: hook()), (S + "hook_long.stl", lambda: hook(80, 30))],
            "Pen Cup": [(S + "pen_cup.stl", lambda: cup(32, 95)), (S + "pen_cup_small.stl", lambda: cup(26, 70))],
            "Phone Stand": [(S + "phone_stand.stl", lambda: stand()), (S + "tablet_stand.stl", lambda: stand(120))],
            "Shelf Bracket": [(S + "bracket.stl", lambda: bracket()), (S + "bracket_small.stl", lambda: bracket(28, 36))],
            "Headphone Hanger": [(S + "hanger.stl", lambda: merge([box(40, 40, 4), box(8, 8, 60, z=4), box(8, 50, 8, y=21, z=56)]))],
            "Coaster Set": "pack",
        },
        "Garden": {
            "Seed Marker": [(S + "marker.stl", lambda: merge([box(4, 1.6, 120), box(26, 1.6, 24, z=96)])), (S + "marker_arrow.stl", lambda: merge([box(4, 1.6, 100), move(pyramid(9, 24, 3), dz=100)]))],
            "Plant Pot Saucer": [(S + "saucer.stl", lambda: turned([(0, 0), (40, 0), (46, 10), (43, 10), (38, 2.5), (0, 2.5)]))],
            "Herb Planter": [(S + "planter.stl", lambda: vase(38, 90)), (S + "planter_drip_tray.stl", lambda: turned([(0, 0), (48, 0), (50, 9), (47, 9), (45, 2.5), (0, 2.5)]))],
            "Watering Spike": [(S + "spike.stl", lambda: merge([cone(8, 110), move(cylinder(14, 6), dz=0)]))],
            "Bird Feeder": [(S + "feeder_roof.stl", lambda: cone(60, 34, 12)), (S + "feeder_dish.stl", lambda: turned([(0, 0), (50, 0), (50, 12), (47, 12), (47, 3), (0, 3)])), (S + "feeder_perch.stl", lambda: box(8, 70, 8))],
            "Garden Border Edging": [(S + "edge_straight.stl", lambda: stepped([120, 100], 14, 14)), (S + "edge_corner.stl", lambda: merge([box(60, 14, 28), box(14, 60, 28, x=-23, y=23)]))],
            "Garden Gnome": [(S + "gnome.stl", lambda: figure(90))],
        },
        "Toys & Games": {
            "Maple Dragon": [(S + "dragon.stl", lambda: beast(70))],
            "Chess Set": [(S + "pawn.stl", lambda: pawn()), (S + "rook.stl", lambda: rook()), (S + "bishop.stl", lambda: bishop()), (S + "king.stl", lambda: king())],
            "Spinning Top": [(S + "top.stl", lambda: top()), (S + "top_big.stl", lambda: top(30))],
            "Stacking Rings": [(S + "ring_%d.stl" % i, (lambda i=i: torus(30 - i * 5, 5 + (3 - i), 20, 8))) for i in range(4)] + [(S + "stacking_post.stl", lambda: merge([cylinder(25, 5), cylinder(4, 55)]))],
            "Toy Rocket": [(S + "rocket.stl", lambda: rocket())],
            "Little Explorer": [(S + "explorer.stl", lambda: figure(80, hat=False)), (S + "explorer_with_hat.stl", lambda: figure(80))],
            "Rainbow Stacker": [(S + "stacker.3mf", "3mf-stacker")],
        },
        "Workshop": {
            "Drill Bit Holder": [(S + "drill_holder.stl", lambda: merge([box(80, 30, 8), *[move(cylinder(5.5, 24), dx=-30 + i * 10, dz=8) for i in range(7)]]))],
            "Screw Sorter": [(S + "sorter_tray.stl", lambda: tray(90, 60, 22, 4))],
            "Storage Bins": [(S + "bin_small.stl", lambda: tray(40, 40, 30, 1)), (S + "bin_large.stl", lambda: tray(80, 60, 40, 2))],
            "Spool Holder": [(S + "spool_holder.stl", lambda: merge([ring(45, 16, 8), cylinder(14, 70)]))],
            "Funnel": [(S + "funnel.stl", lambda: funnel())],
            "Tool Wall Clips": [(S + "clip.stl", lambda: merge([box(30, 6, 40), ring(10, 6, 20)]))],
        },
        "Kitchen": {
            "Spice Rack": [(S + "rack.stl", lambda: stepped([140, 120, 100], 28, 40)), (S + "rack_end.stl", lambda: box(40, 40, 90))],
            "Bag Clip": [(S + "bag_clip.stl", lambda: merge([box(60, 10, 5), box(60, 10, 5, z=14), box(10, 10, 19)]))],
            "Egg Cup": [(S + "egg_cup.stl", lambda: egg_cup())],
            "Napkin Rings": [(S + "napkin_ring.stl", lambda: ring(26, 22, 30)), (S + "napkin_ring_star.stl", lambda: merge([ring(24, 21, 30), star_prism([8, 4], 3, 6)]))],
            "Cookie Cutters": "pack",
            "Mug Tree": [(S + "mug_tree.stl", lambda: merge([cylinder(40, 6), cylinder(6, 220, 12)])), (S + "mug_arm.stl", lambda: box(8, 50, 8))],
        },
    }


def build(folder, final=None):
    """final: where folder will be moved once built (the demo's sources.json names the second folder by it)."""
    root, data = os.path.join(folder, "root"), os.path.join(folder, "data")
    os.makedirs(data, exist_ok=True)
    stats = {"models": 0}

    def put(rel, content):
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(content)

    stacker_cols = ["#C0392B", "#E8A33D", "#2F6B3A", "#2C5FA8"]
    for cat, projs in _projects().items():
        for proj, files in projs.items():
            base = f"{cat}/{proj}/"
            if files == "pack":
                if proj == "Coaster Set":
                    members = [("coaster_round.stl", cylinder(45, 4)), ("coaster_hex.stl", star_prism([45], 4, 6)),
                               ("coaster_star.stl", star_prism([46, 34], 4, 5)), ("coaster_gear.stl", star_prism([46, 46, 40, 40], 4, 8)),
                               ("coaster_holder.stl", stepped([60, 50], 6))]
                else:
                    members = [("cutter_star.stl", star_prism([36, 18], 14, 5)), ("cutter_round.stl", ring(34, 33, 14)),
                               ("cutter_gear.stl", star_prism([38, 38, 33, 33], 14, 8)), ("cutter_flower.stl", star_prism([36, 26], 14, 7)),
                               ("cutter_heart_base.stl", box(70, 70, 3))]
                extra = []
                if proj == "Cookie Cutters":    # a pack with a readme, a guide, a text file and pictures beside its models
                    extra = [
                        ("README.md", b"# Cookie Cutters\n\nFive cutters for soft dough. Print them in PLA with 2 walls and **no** infill: "
                         b"the thin edge cuts cleanly.\n\n## Printing\n\n- Layer height 0.2 mm, no supports.\n- The heart base is a flat "
                         b"plate to press the dough on.\n- Wash by hand in warm water; a dishwasher bends them.\n\n## In this pack\n\n"
                         b"- Four cutters: star, round, gear and flower\n- A heart base plate\n"
                         b"- `Baking guide.pdf`: dough, thickness and baking times\n- Three photos of baked cookies\n"),
                        ("Baking guide.pdf", pdf_bytes("Baking guide", [
                            "1. Roll the dough 5 mm thick on a floured table.", "2. Press the cutter straight down, then lift it.",
                            "3. Bake at 180 C for 9 to 11 minutes.", "4. Let the cookies cool on the tray for 5 minutes."])),
                        ("star_cookies.png", cookie_photo(5, (214, 160, 92))),
                        ("gear_cookies.png", cookie_photo(8, (196, 132, 70))),
                        ("round_cookies.png", cookie_photo(0, (226, 178, 110))),
                        ("care.txt", b"Wash by hand in warm water.\nKeep them away from the oven: PLA softens at 60 C.\n"),
                    ]
                put(base + proj + ".zip", _zip([(n, stl_bytes(m)) for n, m in members] + extra))
                put(base + "source/readme.txt", b"The files in this project are in the pack zip next to this folder.\n")
                stats["models"] += 1
                continue
            for fn, make in files:
                if make == "3mf-stacker":
                    parts = [(move(cylinder(34 - 7 * i, 12, 16), dz=i * 12), i + 1) for i in range(4)] + [(move(cylinder(4, 30, 8), dz=48), 1)]
                    put(base + fn, threemf_bytes(parts, stacker_cols))
                else:
                    put(base + fn, stl_bytes(make()))
                stats["models"] += 1
    # a 3MF with a colour for every part, in the first project of Home & Office
    put("Home & Office/Desk Tidy/source/tidy_base.3mf", threemf_bytes(
        [(box(90, 60, 10), 1), (move(cup(18, 70), dx=-24, dy=-8, dz=10), 2), (move(cup(14, 55), dx=18, dy=-14, dz=10), 3), (box(40, 26, 24, x=18, y=14, z=10), 2)],
        ["#1F2124", "#C0392B", "#E8A33D"], {"Title": "Desk Tidy", "Designer": "Fernhill Prints", "License": "CC BY-NC-SA"}))
    put("Home & Office/Desk Tidy/source/tidy_lid.stl", stl_bytes(box(90, 60, 4)))
    stats["models"] += 2

    # one project with reference photos and a notes file
    put("Garden/Herb Planter/references/planter_front.png", photo("front"))
    put("Garden/Herb Planter/references/planter_from_above.png", photo("above"))
    put("Garden/Herb Planter/notes.md", (
        "# Herb Planter\n\nPrinted in green PETG with a 0.4 mm nozzle, 15% gyroid infill and 3 walls.\n\n"
        "- The drip tray is a separate part: print it flat, no supports.\n"
        "- The first try leaked at the seam; a 4th wall fixed it.\n- Basil likes it, mint takes over.\n").encode())

    # the tabletop library: a read-only library whose catalog groups its folders
    L = "Tabletop Minis/Warband Library/"
    for rel, mesh in [
        ("Fantasy/Heroes/knight_captain.stl", on_base(figure(32, hat=False))), ("Fantasy/Heroes/hedge_wizard.stl", on_base(figure(30))),
        ("Fantasy/Heroes/elf_ranger.stl", on_base(figure(33))), ("Fantasy/Monsters/dragon_whelp.stl", beast(52)),
        ("Fantasy/Monsters/bog_troll.stl", figure(95, hat=False)), ("Fantasy/Monsters/goblin_scout.stl", figure(48)),
        ("SciFi/Heroes/robot_commander.stl", robot(70)), ("SciFi/Monsters/hive_beast.stl", beast(60)),
        ("SciFi/Vehicles/walker_mk2.stl", merge([robot(80), box(40, 30, 6, z=-0.01)])), ("SciFi/Vehicles/scout_tank.stl", vehicle(70)),
        ("SciFi/Vehicles/hover_bike.stl", vehicle(48)), ("Scenery/Ruins/ruined_arch.stl", arch()), ("Scenery/Ruins/broken_tower.stl", stepped([46, 40, 32, 22], 14)),
        ("Scenery/Trees/pine_tree.stl", tree()), ("Scenery/Trees/pine_tree_tall.stl", tree(100)),
    ]:
        put(L + rel, stl_bytes(mesh))
        stats["models"] += 1
    put(L + "Fantasy/Bits/Weapons and Shields (presupported).zip", _zip([
        ("sword.stl", stl_bytes(merge([box(3, 1.5, 38), box(12, 2.5, 3, z=10)]))), ("shield_round.stl", stl_bytes(cylinder(12, 2.5))),
        ("shield_kite.stl", stl_bytes(pyramid(11, 4, 3))), ("spear.stl", stl_bytes(merge([box(2, 2, 60), move(cone(3, 9, 6), dz=60)])))]))
    put(L + "_Mixed downloads/dwarf_warrior_final_v2.stl", stl_bytes(figure(55, hat=False)))
    put("Tabletop Minis/Orc Pack/Orc Warband.zip", _zip([("orc_archer.stl", stl_bytes(figure(60, hat=False))), ("orc_chief/orc_chief.stl", stl_bytes(figure(78, hat=False))),
                                                     ("orc_shaman.stl", stl_bytes(figure(64))),
                                                     ("LICENSE.txt", b'"Orc Warband" by Greenhide Minis is licensed under the Creative Commons - Attribution - Non-Commercial license.\n')]))
    stats["models"] += 3

    put(".spooldog/Filaments.md", (
        "# Filaments\n\n"
        "| Colour | Hex | Material | Finish | Brand | Spool | Status | Notes | Left (g) | Empty (g) | Weighed | Out on | Price |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|\n"
        "| Black | #1f2124 | PLA | plain | Acme | 1 kg | have | Daily | 640 | 250 | 2026-12-06 (-12 g) |  | 19.99 / 1000 g |\n"
        "| Chalk white | #ecebe4 | PLA | plain | Acme | 1 kg | have | | 820 | | | | 19.99 / 1000 g |\n"
        "| Forest | #2f6b3a | PETG | plain | Acme | 1 kg | have | Planters | 150 | | | | 24.00 / 1000 g |\n"
        "| Signal red | #c0392b | PLA | silk | Brightline | 1 kg | out | Ran out on the egg cups | 0 | 240 | 2026-12-12 | 2026-12-12 | 26.50 / 1000 g |\n"
        "| Sunny | #e8a33d | PLA | plain | Brightline | 1 kg | have | | 410 | 240 | 2026-12-09 | | 22.00 / 1000 g |\n"
        "| Harbour blue | #2c5fa8 | PETG | plain | Brightline | 1 kg | have | | 1000 | | | |  |\n"
        "| Slate | #6b7280 | PLA | matte | Acme | 0.5 kg | out | Minis | 0 | 190 | 2026-12-15 (-20 g) | 2026-12-15 | 12.00 / 500 g |\n"
        "| Copper | #b36b3c | PLA | silk | Brightline | 1 kg | want | | | | | |  |\n").encode())

    with open(os.path.join(data, "settings.json"), "w") as f:
        json.dump({
            "categories": [{"name": "Tabletop Minis", "short": "Minis", "minis": True}, {"name": "Home & Office"}, {"name": "Garden"},
                           {"name": "Toys & Games", "short": "Toys"}, {"name": "Workshop"}, {"name": "Kitchen"}],
            "protected": [{"path": "Tabletop Minis/Warband Library", "label": "Warband Library", "inbox": "_Mixed downloads",
                           "projects": "Tabletop Minis", "catalog": True}],
            "currency": "$", "powerPerHour": 0.04,
        }, f, indent=1)
    with open(os.path.join(data, "catalog.json"), "w") as f:
        json.dump({
            "labels": {"group": "Theme", "subgroup": "Set", "type": "Kind"},
            "group": {"folders": {"Fantasy": "Fantasy", "SciFi": "Sci-fi", "Scenery": "Terrain", "_Mixed downloads": None},
                      "words": [["Fantasy", "dragon|knight|wizard|goblin|dwarf|elf\\b|troll"], ["Sci-fi", "robot|mech|walker|tank"]],
                      "unknown": "Unsorted", "last": ["Terrain", "Unsorted"]},
            "type": {"folders": [["^heroes$", "Hero"], ["monsters?", "Monster"], ["vehicles?", "Vehicle"]],
                     "words": [["Bits & parts", "weapons?|shields?"], ["Hero", "captain|wizard|ranger|commander"]],
                     "order": ["Hero", "Monster", "Vehicle", "Bits & parts"]},
            "flag": {"label": "Presupported", "match": "pre.?support"},
        }, f, indent=1)

    # creator and licence: one folder (everything in it follows), a pack, and a few single files, as credits.py writes them
    with open(os.path.join(data, "credits.json"), "w") as f:
        json.dump({"version": 1, "catalogs": {}, "orphaned": [], "paths": {
            "Toys & Games/Chess Set": {"creator": "Maple Workshop", "licence": "cc-by", "source": "https://example.com/models/chess-set"},
            "Kitchen/Cookie Cutters/Cookie Cutters.zip": {"creator": "Oven Mitt Models", "licence": "commercial"},
            "Garden/Herb Planter/source/planter.stl": {"creator": "Fern & Co", "licence": "cc0"},
            "Garden/Herb Planter/source/planter_drip_tray.stl": {"creator": "Fern & Co", "licence": "cc0"},
            "Workshop/Storage Bins/source/bin_small.stl": {"creator": "Maple Workshop", "licence": "personal"},
            "Toys & Games/Maple Dragon/source/dragon.stl": {"creator": "Maple Workshop", "licence": "cc-by-nc", "sell": "yes"},
        }}, f, indent=1)

    # print log (finished prints), one waiting in the queue, and two collections, as store.py writes them
    def item(i, path, title, added, hist, note=None, cols=(), copies=1, status="printed"):
        it = {"id": "d3e0%04x" % i, "path": path, "title": title, "scale": 100.0, "copies": copies,
              "colours": [{"slot": s, "hex": h, "colour": c, "finish": "", "brand": "", "material": m} for s, h, c, m in cols],
              "note": "", "info": "", "status": status, "added": added, "by": "site",
              "history": [{"t": t, "status": s} for t, s in hist]}
        if note:
            it["log"] = [{"t": (hist[-1][0] if hist else added), "note": note}]
        return it
    P = "Home & Office/"
    items = [
        item(1, P + "Wall Hook/source/hook.stl", "Wall Hook", "2026-11-02 18:10", [("2026-11-02 18:40", "sliced"), ("2026-11-03 07:55", "printed")], "Two copies, tight fit on the screws.", [(1, "#1F2124", "Black", "PLA")], 2),
        item(2, "Garden/Herb Planter/source/planter.stl", "Herb Planter", "2026-11-09 10:05", [("2026-11-09 10:30", "sliced"), ("2026-11-10 06:20", "printed")], "Leaked at the seam the first time; a 4th wall fixed it.", [(1, "#2F6B3A", "Forest", "PETG")]),
        item(3, "Toys & Games/Chess Set/source/rook.stl", "Chess rook", "2026-11-14 20:00", [("2026-11-14 20:20", "sliced"), ("2026-11-15 01:30", "printed")], None, [(1, "#ECEBE4", "Chalk white", "PLA")], 2),
        item(4, "Kitchen/Egg Cup/source/egg_cup.stl", "Egg Cup", "2026-11-21 08:15", [("2026-11-21 08:40", "sliced"), ("2026-11-21 11:50", "printed")], "Nice with a bit of silk filament.", [(1, "#C0392B", "Signal red", "PLA")], 4),
        item(5, "Tabletop Minis/Warband Library/Fantasy/Monsters/dragon_whelp.stl", "Dragon whelp", "2026-11-27 19:30", [("2026-11-27 19:50", "sliced"), ("2026-11-28 02:10", "printed")], "Wings needed supports.", [(1, "#6B7280", "Slate", "PLA")]),
        item(6, "Workshop/Drill Bit Holder/source/drill_holder.stl", "Drill Bit Holder", "2026-12-04 17:45", [("2026-12-04 18:05", "sliced"), ("2026-12-05 00:40", "printed")], None, [(1, "#E8A33D", "Sunny", "PLA")]),
        item(7, "Garden/Bird Feeder/source/feeder_roof.stl", "Bird Feeder roof", "2026-12-08 12:00", [], "Waiting for a free evening.", [(1, "#2F6B3A", "Forest", "PETG")], 1, "queued"),
    ]
    for i, grams, minutes in ((0, 22, 65), (1, 140, 420), (2, 14, 55), (5, 41, 150)):
        items[i]["estimate"] = {"grams": grams, "minutes": minutes}
    items[1]["log"].insert(0, {"t": "2026-11-09 15:40", "note": "Came loose from the bed.", "outcome": "failed",
                               "minutes": 130, "used_g": 46})
    items[3]["estimate"] = {"grams": 34, "minutes": 26}      # four egg cups: what the red spool ran out on
    items[4]["estimate"] = {"grams": 18, "minutes": 44}      # the last job the small slate spool did
    items[-1]["estimate"] = {"grams": 62, "minutes": 185}     # the spool list has 150 g of it: enough for 2, not for 3
    with open(os.path.join(data, "queue.json"), "w") as f:
        json.dump({"version": 1, "items": items}, f, indent=1)
    with open(os.path.join(data, "collections.json"), "w") as f:
        json.dump({"version": 1, "collections": [
            {"id": "fav", "name": "Favourites", "items": ["Toys & Games/Maple Dragon/source/dragon.stl", "Garden/Herb Planter/source/planter.stl", "Kitchen/Egg Cup/source/egg_cup.stl"]},
            {"id": "d3m00001", "name": "Gift ideas", "items": ["Home & Office/Pen Cup/source/pen_cup.stl", "Toys & Games/Spinning Top/source/top.stl", "Kitchen/Napkin Rings/source/napkin_ring.stl"]},
        ]}, f, indent=1)
    # catalogs: one that follows a folder and one made by hand (the packs are catalogs by themselves), as catalogs.py writes them
    with open(os.path.join(data, "catalogs.json"), "w") as f:
        json.dump({"version": 1, "catalogs": [
            {"id": "d3c00001", "kind": "folder", "folder": "Toys & Games/Chess Set/source", "exclude": [], "made": "2026-11-14 19:40",
             "notes": "Print each piece twice per colour, pawns eight times. 0.16 mm layers look best on the king."},
            {"id": "d3c00002", "kind": "hand", "name": "Desk set", "subtitle": "", "custom": True, "made": "2026-11-20 09:15", "notes": "",
             "files": ["Home & Office/Pen Cup/source/pen_cup.stl", "Home & Office/Phone Stand/source/phone_stand.stl",
                       "Home & Office/Cable Comb/source/cable_comb.stl"]},
        ], "packs": {}, "fixes": {}, "dismissed": {}}, f, indent=1)
    # filed twice on purpose, so the duplicate finder has every case it tells apart to show: the same model in
    # two projects, a copy inside a pack, a copy of a model waiting in the print queue, a copy of a model from
    # the read-only library, one re-exported as OBJ, and a similar model that is not a copy
    def same(rel):
        with open(os.path.join(root, rel), "rb") as f:
            return f.read()
    bin_small = same("Workshop/Storage Bins/source/bin_small.stl")
    put("Workshop/Spare Parts/source/spare_bin.stl", bin_small)
    put("Workshop/Spare Parts/Spare Parts.zip", _zip([("bin_small.stl", bin_small),
                                                      ("spare_clip.stl", same("Kitchen/Bag Clip/source/bag_clip.stl"))]))
    put("Garden/Feeder Spare/source/feeder_roof.stl", same("Garden/Bird Feeder/source/feeder_roof.stl"))
    put("Toys & Games/Tabletop Terrain/source/pine_tree.stl", same("Tabletop Minis/Warband Library/Scenery/Trees/pine_tree.stl"))
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "demo_stand.step"), "rb") as f:
        put("Workshop/Pin Stand/source/pin_stand.step", f.read())     # two parts, two colours: opens in the 3D view
    put("Home & Office/Cable Comb/source/cable_comb.obj", obj_bytes(comb()))
    put("Home & Office/Cable Comb/source/cable_comb_wide.stl", stl_bytes(comb(6, 62)))
    # and the likely copies, never deleted by Keep recommended: a model turned a quarter, one printed at
    # twice the size, and a slicer project that moved its model to the middle of the bed
    put("Home & Office/Wall Hook/source/hook_turned.stl", stl_bytes(turn(hook(), 90)))
    put("Home & Office/Phone Stand/source/phone_stand_x2.stl", stl_bytes(scale(stand(), 2)))
    holder = merge([box(80, 30, 8), *[move(cylinder(5.5, 24), dx=-30 + i * 10, dz=8) for i in range(7)]])
    put("Workshop/Drill Bit Holder/source/drill_holder_plate.3mf", threemf_bytes([(move(holder, 128, 128), 1)], ["#E8A33D"]))
    # the filing cases: two projects holding the same two models, a pack beside its own unpacked folder, a
    # pack holding only part of the project folder next to it, one small model kept in five projects, and a
    # pack left inside another pack
    jig_plate = merge([box(90, 46, 5), move(box(20, 20, 18), dx=12, dz=5)])
    jig_arm = merge([box(14, 14, 70), move(box(34, 14, 12), dz=58)])
    for home in ("Door Jig", "Door Jig Spare"):
        put(f"Workshop/{home}/source/jig_plate.stl", stl_bytes(jig_plate))
        put(f"Workshop/{home}/source/jig_arm.stl", stl_bytes(jig_arm))
    low_bracket, high_bracket = stl_bytes(bracket(38, 46)), stl_bytes(bracket(52, 60))
    put("Workshop/Shelf Bracket Spares/spare brackets.zip", _zip([
        ("bracket_low.stl", low_bracket), ("bracket_high.stl", high_bracket),
        ("notes.txt", b"Print both lying flat. The tall one needs a brim.\n")]))
    put("Workshop/Shelf Bracket Spares/source/bracket_low.stl", low_bracket)
    put("Workshop/Shelf Bracket Spares/source/bracket_high.stl", high_bracket)
    tin_round, tin_square, tin_deep = stl_bytes(ring(21, 19, 14)), stl_bytes(star_prism([27, 15], 14, 4)), stl_bytes(cone(17, 29, 7))
    put("Kitchen/Tin Sizes/tin sizes.zip", _zip([("tin_round.stl", tin_round), ("tin_square.stl", tin_square)]))
    for rel, blob in (("tin_round.stl", tin_round), ("tin_square.stl", tin_square), ("tin_deep.stl", tin_deep)):
        put("Kitchen/Tin Sizes/source/" + rel, blob)
    shim = stl_bytes(ring(9, 7, 3))
    for home in ("Home & Office/Cable Comb", "Garden/Herb Planter", "Kitchen/Mug Tree",
                 "Toys & Games/Spinning Top", "Workshop/Screw Sorter"):
        put(home + "/source/shim.stl", shim)
    put("Workshop/Old Jigs/old jigs.zip", _zip([("jigs 2024.zip", _zip([("old_jig.stl", stl_bytes(box(64, 30, 6)))]))]))
    stats["models"] += 21
    put("Toys & Games/Toadstool/source/toadstool.gcode", toadstool_gcode())

    _timelapse(data)
    _second_drive(folder, final or folder)
    return root, data


def _timelapse(data):
    """One made-up time-lapse, of the drill bit holder in the print log: it grows on the bed, picture by picture."""
    from PIL import Image, ImageDraw
    d = os.path.join(data, "timelapses", "d3a00001")
    os.makedirs(d, exist_ok=True)
    start = int(time.mktime((2026, 12, 4, 18, 5, 0, 0, 0, -1)))
    n, times = 140, []
    for i in range(n):
        im = Image.new("RGB", (640, 480), (24, 27, 33))
        g = ImageDraw.Draw(im)
        g.polygon([(70, 420), (570, 420), (500, 250), (140, 250)], fill=(58, 62, 70))
        top = 360 - int(110 * (i + 1) / n)
        g.rectangle([190, top, 450, 360], fill=(214, 148, 52))
        g.polygon([(190, top), (450, top), (420, top - 34), (220, top - 34)], fill=(240, 176, 84))
        for k in range(7):
            x = 232 + k * 29
            g.ellipse([x, top - 24, x + 18, top - 12], fill=(120, 84, 36))
        x = 190 + (i * 47) % 240
        g.rectangle([60, top - 92, 580, top - 82], fill=(96, 102, 112))
        g.polygon([(x, top - 96), (x + 40, top - 96), (x + 40, top - 60), (x + 20, top - 38), (x, top - 60)], fill=(150, 156, 166))
        times.append(start + i * 170)
        im.save(os.path.join(d, f"{times[-1]}.jpg"), "JPEG", quality=70)
    with open(os.path.join(d, "info.json"), "w") as f:
        json.dump({"id": "d3a00001", "file": "drill_holder.gcode", "title": "Drill Bit Holder", "queue_id": "d3e00006",
                   "start": start, "end": times[-1], "seen": times[-1], "every": 120, "frames": times, "keep": True}, f)


def _second_drive(folder, final):
    """A second made-up folder beside the library, listed as the extra source "Second drive" (read only)."""
    second = os.path.join(folder, "second")

    def put(rel, content):
        p = os.path.join(second, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(content)
    S = "source/"
    put("Garden/Plant Label/" + S + "plant_label.stl", stl_bytes(merge([box(20, 3, 60), move(box(50, 3, 25), dz=60)])))
    put("Garden/Seed Tray/" + S + "seed_tray.stl", stl_bytes(tray(120, 80, 30, 6)))
    put("Garden/Hose Hook/" + S + "hose_hook.stl", stl_bytes(hook(60, 30)))
    put("Workshop/Drill Stand/" + S + "drill_stand.stl", stl_bytes(stand(80)))
    put("Workshop/Bits Box.zip", _zip([("bits_box.stl", stl_bytes(tray(90, 50, 20, 8))),
                                       ("bits_lid.stl", stl_bytes(box(90, 50, 3)))]))
    put("Workshop/Old Pack.zip", b"PK this pack was cut off while copying")      # listed under Scan issues
    with open(os.path.join(folder, "data", "sources.json"), "w") as f:
        json.dump({"sources": [{"id": "s1", "name": "Second drive", "path": os.path.join(final, "second"), "on": True}]},
                  f, indent=1)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    print("root=%s\ndata=%s" % build(sys.argv[1]))
