"""Reference photos: the pictures kept beside a model or project."""
import io
import os
import re
import threading
import zipfile

from PIL import Image, ImageOps

import settings
import sources
from config import (
    ARCH_EXT, IMAGE_EXT, MAX_PHOTO_BYTES, ROOT, ext_of, ForbiddenError, log, PayloadTooLarge, stem_of,
    ValidationError,
)
from names import clip_name, odd_name
from store import QUEUE_STORE
from library_read import assert_writable, fs_lock, read_bytes, resolve, version_of


# ------------------------------------------------------------------ Reference photos
def ref_dir(path):
    """Project folder whose references/ holds reference photos (<category>/<project>), or None."""
    path = (path or "").strip("/")
    if sources.split(path)[0] is not None:
        return None             # an extra source is only read: no project folder of ours there
    disk, _inner = resolve(path)
    rel = os.path.relpath(disk, ROOT).replace(os.sep, "/")
    lib = settings.protected_for(rel)
    if lib is not None:
        # a print made from a read-only library keeps its reference photos in a project of its own
        if rel == lib["path"]:
            return None
        it = next((x for x in QUEUE_STORE.load()["items"] if x.get("path") == path), None)
        title = re.sub(r'[\\/:*?"<>|]', "", (it or {}).get("title") or stem_of(path)).strip().lstrip(".")[:60] or "Print"
        if title.lower() == lib["label"].lower():
            return None
        return f"{settings.projects_category(lib)}/{title}"
    parts = rel.split("/")
    if len(parts) < (2 if os.path.isdir(disk) else 3) or ext_of(parts[1]) in ARCH_EXT or parts[0].startswith("."):
        return None
    return "/".join(parts[:2])


def refs_list(path):
    d = ref_dir(path)
    out = {"dir": (d + "/references") if d else None, "items": [], "can_add": bool(d) and os.access(ROOT, os.W_OK)}
    if d:
        full = os.path.join(ROOT, d, "references")
        try:
            names = sorted(n for n in os.listdir(full) if ext_of(n) in IMAGE_EXT and not n.startswith(".") and not odd_name(n))
        except OSError:
            names = []
        for n in names:
            rel = f"{d}/references/{n}"
            try:
                out["items"].append({"path": rel, "name": n, "v": version_of(rel)})
            except OSError:
                continue
    return out


def refs_add(path, name, raw):
    sources.assert_not_source(path)
    d = ref_dir(path)
    if not d or not os.access(ROOT, os.W_OK):
        raise ValidationError("This file is not in a project folder yet, so there is nowhere to keep reference photos.")
    assert_writable(d)
    if not raw:
        raise ValidationError("That picture file is empty.")
    if len(raw) > MAX_PHOTO_BYTES:
        raise PayloadTooLarge("That picture is too big (over 25 MB).")
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
        im = ImageOps.exif_transpose(im)
    except Exception:
        raise ValidationError("That file is not a picture the site can read (use JPG, PNG or WebP).")
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:     # see-through turns white, not black
        im = im.convert("RGBA")
        im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
    im = im.convert("RGB")
    im.thumbnail((2400, 2400))

    full = os.path.realpath(os.path.join(ROOT, d, "references"))
    if not full.startswith(ROOT + os.sep):
        raise ForbiddenError("Invalid reference folder.")

    base = re.sub(r'[\x00-\x1f\\/:*?"<>|]', "", os.path.splitext(os.path.basename(str(name)))[0]).strip(". ")
    base = clip_name(base, 80) or "reference"
    with fs_lock:
        old_umask = os.umask(0)
        try:
            os.makedirs(full, mode=0o777, exist_ok=True)
        finally:
            os.umask(old_umask)
        dst, i = os.path.join(full, base + ".jpg"), 2
        while os.path.exists(dst):
            dst = os.path.join(full, f"{base} ({i}).jpg")
            i += 1
        tmp = f"{dst}.{os.getpid()}.{threading.get_ident()}.part"
        try:
            im.save(tmp, "JPEG", quality=88)
            os.chmod(tmp, 0o666)
            os.rename(tmp, dst)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    log(f"reference photo {os.path.relpath(dst, ROOT)}")
    return refs_list(path)


def refs_delete(path, file):
    sources.assert_not_source(path)
    sources.assert_not_source(file)
    d = ref_dir(path)
    file = (file or "").strip("/")
    if not d or os.path.dirname(file) != d + "/references" or ext_of(file) not in IMAGE_EXT:
        raise ValidationError("That is not one of this project's reference photos.")
    assert_writable(file)
    expected_dir = os.path.realpath(os.path.join(ROOT, d, "references"))
    full = os.path.realpath(os.path.join(ROOT, file))
    if not full.startswith(expected_dir + os.sep) or not full.startswith(ROOT + os.sep):
        raise ForbiddenError("Invalid reference photo path.")
    with fs_lock:
        if os.path.isfile(full):
            os.remove(full)
            try:
                os.rmdir(os.path.dirname(full))
            except OSError:
                pass
    return refs_list(path)


def refs_bundle(path):
    """Model file + project's reference photos as one stored zip."""
    path = (path or "").strip("/")
    name = path.rsplit("/", 1)[-1]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr(name, read_bytes(path))
        for it in refs_list(path)["items"]:
            z.write(os.path.join(ROOT, it["path"]), "references/" + it["name"])
    return buf.getvalue(), os.path.splitext(name)[0] + " with reference photos.zip"
