"""The small steps every 3MF reader here shares: bounded unpacking, and finding tags and their attributes in a model
file by regular expression, as a model can be hundreds of megabytes."""
import re

MAX_META_BYTES = 16 * 1024 * 1024
MAX_MODEL_BYTES = 400 * 1024 * 1024

COMPONENT = re.compile(rb"<(?:\w+:)?component\b([^>]*?)/?>")
ITEM = re.compile(rb"<(?:\w+:)?item\b([^>]*?)/?>")
ATTR = re.compile(rb'([\w:.-]+)\s*=\s*"([^"]*)"')
_OBJECT_OPEN = re.compile(rb"<((?:\w+:)?object)\b([^>]*)>")

# byte -> value of a hex digit, -1 for anything else
HEX_LUT = [-1] * 256
for _i, _ch in enumerate(b"0123456789ABCDEF"):
    HEX_LUT[_ch] = _i
for _i, _ch in enumerate(b"abcdef", 10):
    HEX_LUT[_ch] = _i


def read_bounded(z, name: str, limit: int, error, message: str = "") -> bytes:
    """One file of an archive; raises `error` when it unpacks to more than `limit` bytes."""
    message = message or f"{name} is too large to read safely."
    info = z.getinfo(name)
    if info.file_size > limit:
        raise error(message)
    with z.open(info) as f:
        buf = f.read(limit + 1)
    if len(buf) > limit:
        raise error(message)
    return buf


def root_model(models: list) -> str:
    """The model file that holds the build plate, of an archive's .model files."""
    return next((n for n in models if n.lower() == "3d/3dmodel.model"), models[0])


def read_attrs(raw: bytes, errors: str = "replace") -> dict[str, str]:
    """A tag's attributes without their namespace; errors="strict" refuses scrambled text."""
    return {k.decode("utf-8", errors).split(":")[-1]: v.decode("utf-8", errors) for k, v in ATTR.findall(raw)}


def iter_objects(raw: bytes):
    """(attributes, body) per <object>, using find() for the end tag (a lazy regex is slow on 100 MB)."""
    pos = 0
    while True:
        m = _OBJECT_OPEN.search(raw, pos)
        if not m:
            return
        if m.group(2).rstrip().endswith(b"/"):
            yield m.group(2), b""
            pos = m.end()
            continue
        end = raw.find(b"</" + m.group(1) + b">", m.end())
        if end < 0:
            end = len(raw)
        yield m.group(2), raw[m.end():end]
        pos = end
