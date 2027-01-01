"""The lettering a nameplate can use: the fonts that come with the app, and ones the user adds."""
import hashlib
import os
import re
import secrets
from functools import lru_cache

import nameplate
import platecff
from platettf import MAX_KERN_PAIRS, TTFont

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "plate")
DEFAULT = "atkinson"
MAX_UPLOAD = 2_000_000
_MAX_OWN = 20
_OWN_RE = re.compile(r"^own:([0-9a-f]{16})$")

# id: (name, kind, file); every file has its licence beside it
FONTS = {
    DEFAULT: ("Atkinson Hyperlegible", "Plain", None),
    "archivo": ("Archivo Black", "Plain", "ArchivoBlack-Regular.ttf"),
    "luckiest": ("Luckiest Guy", "Chunky", "LuckiestGuy-Regular.ttf"),
    "titan": ("Titan One", "Chunky", "TitanOne-Regular.ttf"),
    "bungee": ("Bungee", "Chunky", "Bungee-Regular.ttf"),
    "varela": ("Varela Round", "Rounded", "VarelaRound-Regular.ttf"),
    "sniglet": ("Sniglet", "Rounded", "Sniglet-ExtraBold.ttf"),
    "lobster": ("Lobster", "Script", "Lobster-Regular.ttf"),
    "pacifico": ("Pacifico", "Script", "Pacifico-Regular.ttf"),
    "alfa": ("Alfa Slab One", "Slab", "AlfaSlabOne-Regular.ttf"),
    "zilla": ("Zilla Slab", "Slab", "ZillaSlab-Bold.ttf"),
    "patrick": ("Patrick Hand", "Handwritten", "PatrickHand-Regular.ttf"),
    "marker": ("Permanent Marker", "Handwritten", "PermanentMarker-Regular.ttf"),
}
SCRIPTS = ("lobster", "pacifico")


class LetterError(ValueError):
    """A font that cannot give its letters, in words for the user."""


def _own_dir() -> str:
    return os.path.join(nameplate.draft_dir(), "fonts")


def known(font_id: str) -> bool:
    return font_id in FONTS or bool(_OWN_RE.match(font_id))


def name_of(font_id: str) -> str:
    return FONTS[font_id][0] if font_id in FONTS else "Your font"


def path_of(font_id: str, default_path: str) -> str:
    own = _OWN_RE.match(font_id)
    if own:
        for ext in (".ttf", ".otf"):
            p = os.path.join(_own_dir(), own.group(1) + ext)
            if os.path.isfile(p):
                return p
        raise LetterError("Your font is no longer on the server. Choose the file again.")
    name = FONTS[font_id][2]
    return os.path.join(_DIR, name) if name else default_path


@lru_cache(maxsize=8)
def load(path: str):
    with open(path, "rb") as f:
        head = f.read(4)
    cls = type("CffFont", (platecff.Outlines, TTFont), {}) if head == b"OTTO" else TTFont
    font = cls(path)
    if os.path.dirname(path) == _own_dir():
        font.glyph_polygons = _guarded(font.glyph_polygons)
    return font


def _guarded(read):
    """A user's font may be damaged in any letter, not only the ones tried on upload."""
    def glyph_polygons(*args, **kwargs):
        try:
            return read(*args, **kwargs)
        except Exception:
            raise LetterError("A letter in this font cannot be read. Pick another font or change the text.")
    return glyph_polygons


def api_fonts():
    return 200, {"fonts": [{"id": k, "name": n, "kind": kind, "script": k in SCRIPTS}
                           for k, (n, kind, _f) in FONTS.items()]}


_MAX_SHEET = 6_000_000      # numbers in one answer, some 30 MB of them; a real font of 2 MB stays well below
_LATIN = 0x250      # letters past this come in a second part, asked for when a text needs one


def api_glyphs(font_id: str, more: bool, default_path: str):
    """A font's letters as outlines in font units, for the page to build with:
    {name, cap, space, script, glyphs: {letter: [advance, [x, y, ...], ...]}, kern: {two letters: units}}."""
    if not known(font_id):
        raise LetterError("Unknown font.")
    font = load(path_of(font_id, default_path))
    glyphs, seen, size = {}, {}, 0
    for code in sorted(font._cmap):
        if code < 33 or 0xD800 <= code < 0xE000 or (code >= _LATIN and not 0x2010 <= code <= 0x20BF) != more:
            continue
        gid = font.glyph_id(chr(code))
        if gid not in seen:
            try:
                seen[gid] = [font.advance(gid)] + [[round(v) for p in c for v in p] for c in font.glyph_polygons(gid, 1.0, 1.0)]
            except (LetterError, ValueError):       # damaged in the user's own font: the page says it has no such letter
                seen[gid] = None
        if seen[gid]:
            glyphs[chr(code)] = seen[gid]
            size += sum(map(len, seen[gid][1:]))
            if size > _MAX_SHEET:
                raise LetterError("This font has too many letters to use here. Pick another font.")
    letters = {}
    for ch in glyphs:
        letters.setdefault(font.glyph_id(ch), []).append(ch)
    kern = {}
    for (l, r), v in font._kern.items():
        if v and len(kern) < MAX_KERN_PAIRS:       # one glyph may stand for thousands of letters
            kern.update({a + b: v for a in letters.get(l, ())[:99] for b in letters.get(r, ())[:99]})
    space = font.glyph_id(" ")
    return 200, {"name": name_of(font_id), "cap": font.cap_height, "script": font_id in SCRIPTS,
                 "space": font.advance(space) if space else round(font.units_per_em * 0.28), "glyphs": glyphs, "kern": kern}


def font_bytes(font_id: str, default_path: str) -> bytes:
    """The font file itself, for the form to show each font in its own letters."""
    if not known(font_id):
        raise LetterError("Unknown font.")
    with open(path_of(font_id, default_path), "rb") as f:
        return f.read()


def _check(path: str) -> None:
    """Raises, one way or another, for a font whose letters cannot be used."""
    font = load.__wrapped__(path)
    if not 0.2 <= font.cap_height / font.units_per_em <= 1.5:
        raise ValueError("letters of absurd size")
    if not any(font.glyph_polygons(font.glyph_id(c), 10.0 / font.cap_height) for c in "ABCabc123" if font.glyph_id(c)):
        raise ValueError("no letters")


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _prune(folder: str) -> None:
    kept = []
    for name in os.listdir(folder):
        if name.endswith((".ttf", ".otf")):
            try:
                kept.append((os.path.getmtime(os.path.join(folder, name)), name))
            except OSError:         # another upload tidied it away first
                pass
    for _when, name in sorted(kept, reverse=True)[_MAX_OWN:]:
        _remove(os.path.join(folder, name))


def api_upload(data: bytes):
    """Check a TTF or OTF the user chose and keep it; the reply's id goes in the spec."""
    if not data or len(data) > MAX_UPLOAD:
        return 400, {"error": "Choose a TTF or OTF font file of at most 2 MB."}
    if data[:4] not in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
        return 400, {"error": "This is not a TTF or OTF font file."}
    key = hashlib.sha256(data).hexdigest()[:16]
    folder = _own_dir()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, key + (".otf" if data[:4] == b"OTTO" else ".ttf"))
    tmp = f"{path}.{secrets.token_hex(4)}.tmp"       # its own: two people may choose the same font at once
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        _check(tmp)
        os.replace(tmp, path)
    except OSError:         # the disk, not the font: the site says which
        raise
    except Exception:       # a damaged file fails in many ways; all of them mean the same to the user
        return 400, {"error": "This font file cannot be read. Try another TTF or OTF file."}
    finally:
        _remove(tmp)
    _prune(folder)
    return 200, {"id": "own:" + key}
