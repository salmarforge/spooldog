"""Changes to the files: uploads, the 30-day trash, and renaming a project."""
import os
import posixpath
import re
import secrets
import shutil
import time

import catalogs
import credits
import descriptions
import mover
import ownthumb
import settings
import sources
import tags
import versions
from config import (
    ARCH_EXT, CAD_EXT, DATA, IMAGE_EXT, MAX_MODEL_BYTES, MODEL_EXT, ROOT, TRASH, TRASH_DAYS, AppError, ext_of, filer,
    ForbiddenError, log, PayloadTooLarge, stem_of, ValidationError,
)
from names import clip_name, path_fixer
from store import COLL_STORE, QUEUE_STORE
from library_read import INDEX_WAKE, assert_writable, fs_lock, is_protected, resolve
from library_photos import ref_dir


# ------------------------------------------------------------------ Uploads, 30-day trash & project rename
def write_state():
    """Can the site write to the library, and if not, is that the mount (read-only on purpose) or the owner?"""
    if os.access(ROOT, os.W_OK):
        return "ok"
    try:
        if os.statvfs(ROOT).f_flag & os.ST_RDONLY:
            return "readonly"
    except OSError:
        pass
    return "owner"


def no_write(verb):
    """Why the site can't add/change/move files, and what to do about it."""
    if write_state() == "readonly":
        return f"Your models folder is mounted read-only, so the site only looks and can't {verb} files."
    return (f"The site can't {verb} files: it runs as user {os.getuid()} and may not write to your models folder. "
            "Make the folder writable for that user, or start the container as the folder's owner "
            "(--user, or user: in Compose).")


def save_upload(name, rfile, n, version_of_path="", into_dir=""):
    sources.assert_not_source(version_of_path)
    sources.assert_not_source(into_dir)
    if filer is None or not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("add"))
    name = os.path.basename(str(name).replace("\\", "/")).strip()
    name = re.sub(r'[\x00-\x1f:*?"<>|]', "", name).lstrip(".").strip()
    name = clip_name(name[:len(name) - len(ext_of(name))], 150).strip() + ext_of(name)      # a long name keeps its ending
    into = ""
    if version_of_path:
        if not name or ext_of(name) not in MODEL_EXT:
            raise ValidationError("A new version has to be an STL, 3MF, OBJ or AMF file.")
        into = ref_dir(version_of_path)
        if not into:
            raise ValidationError("That model is not in a project folder, so a version can't be added to it.")
        assert_writable(into)
    elif not name or ext_of(name) not in filer.UPLOAD_EXT:
        raise ValidationError("Only STL, 3MF, OBJ, AMF, ZIP, 7Z, RAR and TAR files can be added.")
    elif into_dir:
        into = posixpath.normpath(into_dir.strip("/"))
        if into.startswith("..") or is_protected(into) or not ref_dir(into) or not os.path.isdir(os.path.join(ROOT, into)):
            raise ValidationError("Files can only be added inside a project folder.")
    if n <= 0:
        raise ValidationError("That file is empty.")
    if n > MAX_MODEL_BYTES:
        raise PayloadTooLarge(f"That file is too big (over {MAX_MODEL_BYTES // 1024 // 1024} MB).")

    part = os.path.join(ROOT, f".upload-{secrets.token_hex(6)}.part")
    try:
        left = n
        with open(part, "wb") as f:
            while left > 0:
                buf = rfile.read(min(left, 1 << 20))
                if not buf:
                    raise ValidationError("The upload was cut off before it finished.")
                f.write(buf)
                left -= len(buf)
        os.chmod(part, 0o666)
        with fs_lock:
            if into:
                target_dir = os.path.realpath(os.path.join(ROOT, into))
                if not target_dir.startswith(ROOT + os.sep):
                    raise ForbiddenError("Invalid destination folder.")
                old_umask = os.umask(0)
                try:
                    os.makedirs(target_dir, mode=0o777, exist_ok=True)
                finally:
                    os.umask(old_umask)
            else:
                target_dir = ROOT
            dst = os.path.join(target_dir, name)
            ext = ext_of(dst)
            stem_ = dst[: len(dst) - len(ext)]
            i = 2
            while os.path.exists(dst):
                dst = f"{stem_} ({i}){ext}"
                i += 1
            os.rename(part, dst)
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    log(f"upload {os.path.relpath(dst, ROOT)} ({n} bytes)")
    if version_of_path:
        versions.link(os.path.relpath(dst, ROOT).replace(os.sep, "/"), version_of_path, "version")
    INDEX_WAKE.set()
    return {
        "name": os.path.basename(dst),
        "size": n,
        "path": os.path.relpath(dst, ROOT).replace(os.sep, "/") if into else "",
    }


def _protected_tree(rel):
    """The read-only library that contains rel OR sits inside rel, or None."""
    rel = (rel or "").strip("/")
    lib = settings.protected_for(rel)
    if lib is not None:
        return lib
    pre = rel + "/"
    return next((p for p in settings.protected() if p["path"] == rel or p["path"].startswith(pre)), None)


def delete_folder(path):
    """Move a project folder (or subfolder inside a category) to .trash/<date>/ (kept 30 days)."""
    path = posixpath.normpath(str(path or "").strip("/"))
    sources.assert_not_source(path)
    disk, inner = resolve(path)
    rel = os.path.relpath(disk, ROOT).replace(os.sep, "/")
    if inner is not None or not os.path.isdir(disk):
        raise ValidationError("Only a folder of its own can be deleted, not one inside a pack.")
    lib = _protected_tree(rel)
    if lib is not None:
        raise ForbiddenError(f"Files in the {lib['label']} library cannot be changed from here.")
    parts = [p for p in rel.split("/") if p]
    if len(parts) < 2 or any(p.startswith(".") for p in parts):
        raise ValidationError("Only a project folder (inside a category) can be deleted here.")
    if not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("change"))
    pre = rel + "/"
    with QUEUE_STORE.lock:
        for it in QUEUE_STORE.load()["items"]:
            p = it.get("path", "")
            if p == rel or p.startswith(pre):
                if it.get("sending") or (it.get("ask") or {}).get("state") in ("waiting", "working"):
                    raise ValidationError("Something from this folder is being prepared right now. Delete it when that is done.")
                if it.get("status") != "printed":
                    raise ValidationError("A file in this folder is in the print queue. Remove it from the queue first.")
    with fs_lock:
        dst = os.path.join(ROOT, TRASH, time.strftime("%Y-%m-%d"), rel)
        old_umask = os.umask(0)
        try:
            os.makedirs(os.path.dirname(dst), mode=0o777, exist_ok=True)
        finally:
            os.umask(old_umask)
        i, base = 2, dst
        while os.path.exists(dst):
            dst = f"{base}.{i}"
            i += 1
        os.rename(disk, dst)
    import library           # late: the index imports this module
    library.path_deleted(rel)
    log(f"deleted folder {rel} (in {TRASH} for {TRASH_DAYS} days)")
    INDEX_WAKE.set()
    return {"ok": True, "trash": os.path.relpath(dst, ROOT).replace(os.sep, "/"), "was": rel, "folder": True}


def in_print_queue(path):
    """Is this path waiting in the print queue right now (a queue item that has not been printed)."""
    with QUEUE_STORE.lock:
        return any(it.get("path") == path and it.get("status") != "printed" for it in QUEUE_STORE.load()["items"])


def _queued_inside(rel):
    """Whether something inside this pack is waiting in the print queue. A pack member is only ever printed
    as part of its pack, so a queued member holds the whole pack here."""
    pre = rel + "/"
    with QUEUE_STORE.lock:
        return any(it.get("path", "").startswith(pre) and it.get("status") != "printed"
                   for it in QUEUE_STORE.load()["items"])


def why_not_deletable(path):
    """Why this path could not be moved to the trash right now, in plain words, or None when delete_file
    would take it. A listing greys a file out with this before anyone clicks; delete_file still decides in
    the end, and asks the same questions here, so the two never disagree about the rules."""
    path = (path or "").strip("/")
    try:
        sources.assert_not_source(path)
    except AppError:
        return "This library is only read"
    try:
        disk, inner = resolve(path)
    except AppError:
        return "There is no such file here."
    if inner not in (None, ""):
        return "Inside a pack"
    if not os.path.isfile(disk):
        return "There is no such file here."
    rel = os.path.relpath(disk, ROOT).replace(os.sep, "/")
    try:
        assert_writable(rel)
    except AppError:
        return "This library is only read"
    if not ref_dir(path) or ext_of(rel) not in MODEL_EXT | CAD_EXT | IMAGE_EXT | ARCH_EXT:
        return "Only models, pictures and packs inside a project folder can be moved to the trash here."
    if not os.access(ROOT, os.W_OK):
        return "This library is only read"
    if in_print_queue(path):
        return "In the print queue"
    if ext_of(rel) in ARCH_EXT and _queued_inside(rel):
        return "Something inside this pack is in the print queue"
    return None


def delete_file(path):
    """Move a model, picture, pack or project folder to .trash/<date>/ (kept 30 days). Never touches a
    read-only library."""
    path = (path or "").strip("/")
    sources.assert_not_source(path)
    disk, inner = resolve(path)
    if inner is None and os.path.isdir(disk):
        return delete_folder(path)
    rel = os.path.relpath(disk, ROOT).replace(os.sep, "/")
    if inner not in (None, "") or not os.path.isfile(disk):
        raise ValidationError("Only a file of its own can be deleted, not one inside a pack.")
    assert_writable(rel)
    if not ref_dir(path) or ext_of(rel) not in MODEL_EXT | CAD_EXT | IMAGE_EXT | ARCH_EXT:
        raise ValidationError("Only models, pictures and packs inside a project folder can be deleted here.")
    if not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("change"))
    if in_print_queue(path):
        raise ValidationError("This file is in the print queue. Remove it from the queue first.")
    if ext_of(rel) in ARCH_EXT and _queued_inside(rel):
        raise ValidationError("Something inside this pack is in the print queue. Remove it from the queue first.")
    with fs_lock:
        dst = os.path.join(ROOT, TRASH, time.strftime("%Y-%m-%d"), rel)
        old_umask = os.umask(0)
        try:
            os.makedirs(os.path.dirname(dst), mode=0o777, exist_ok=True)
        finally:
            os.umask(old_umask)
        i, base = 2, dst
        while os.path.exists(dst):
            dst = f"{base}.{i}"
            i += 1
        os.rename(disk, dst)
    import library           # late: the index imports this module
    library.path_deleted(rel)
    log(f"deleted {rel} (in {TRASH} for {TRASH_DAYS} days)")
    INDEX_WAKE.set()
    return {"ok": True, "trash": os.path.relpath(dst, ROOT).replace(os.sep, "/"), "was": rel}


def undelete_file(trash, was):
    sources.assert_not_source(was)
    src = os.path.realpath(os.path.join(ROOT, (trash or "").strip("/")))
    dst = os.path.realpath(os.path.join(ROOT, (was or "").strip("/")))
    troot = os.path.realpath(os.path.join(ROOT, TRASH))
    is_dir = os.path.isdir(src)
    if not src.startswith(troot + os.sep) or not (os.path.isfile(src) or is_dir) or not dst.startswith(ROOT + os.sep):
        raise ValidationError("That item is no longer in the trash.")
    orig = os.path.relpath(src, troot).replace(os.sep, "/").split("/", 1)[-1]
    rel = os.path.relpath(dst, ROOT).replace(os.sep, "/")
    orig_base = os.path.basename(orig)
    rel_base = os.path.basename(rel)
    same_base = orig_base == rel_base or (orig_base.startswith(rel_base + ".") and orig_base[len(rel_base) + 1:].isdigit())
    if (
        os.path.dirname(rel) != os.path.dirname(orig)
        or not same_base
        or _protected_tree(rel) is not None
        or any(x.startswith(".") for x in rel.split("/"))
        or (len(rel.split("/")) < 2 if is_dir else ext_of(rel) not in MODEL_EXT | CAD_EXT | IMAGE_EXT | ARCH_EXT)
    ):
        raise ValidationError("It can only be put back where it was.")
    with fs_lock:
        if os.path.exists(dst) or not os.path.isdir(os.path.dirname(dst)):
            raise ValidationError("It can't be put back: its place is taken or its folder is gone.")
        os.rename(src, dst)
    import library           # late: the index imports this module
    library.path_restored(rel)
    log(f"restored {was}")
    INDEX_WAKE.set()
    return {"ok": True}


def trash_purge():
    troot = os.path.join(ROOT, TRASH)
    try:
        days = os.listdir(troot)
    except OSError:
        return
    for d in days:
        try:
            if time.time() - time.mktime(time.strptime(d, "%Y-%m-%d")) > TRASH_DAYS * 86400:
                shutil.rmtree(os.path.join(troot, d))
                log(f"trash: removed {d} for good")
        except (ValueError, OSError):
            pass


def repath(old, new=None):
    """Keep queue items, collections, tags and the hidden list pointing at a moved or renamed folder/file. Several at
    once: old is {old: new} (names.path_fixer), and each list is written once."""
    import aisuggest         # late: these import this module
    import wishes
    tags.repath(old, new)
    descriptions.repath(old, new)
    versions.repath(old, new)
    aisuggest.repath(old, new)
    credits.repath(old, new)
    catalogs.repath(old, new)
    mover.repath(old, new)
    ownthumb.repath(old, new)
    wishes.repath(old, new)
    fix = path_fixer(old, new)
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        if any(fix(it.get(k, "")) != it.get(k, "") for it in q["items"] for k in ("path", "source")):
            for it in q["items"]:
                if it.get("source"):
                    it["source"] = fix(it["source"])
                was = it.get("path", "")
                it["path"] = fix(was)
                if it["path"] != was and it.get("title") == stem_of(was):
                    it["title"] = stem_of(it["path"])
            QUEUE_STORE.save(q)
    with COLL_STORE.lock:
        c = COLL_STORE.load()
        rules = [col["smart"] for col in c["collections"] if isinstance(col.get("smart"), dict)]
        if any(fix(p) != p for col in c["collections"] for p in col["items"]) or \
                any(fix(r.get("path") or "") != (r.get("path") or "") for r in rules):
            for col in c["collections"]:
                col["items"] = [fix(p) for p in col["items"]]
            for r in rules:             # a smart collection's folder follows too
                if r.get("path"):
                    r["path"] = fix(r["path"])
            COLL_STORE.save(c)


def rename_project(path, name):
    """Rename a project folder (<category>/<project>). Queue items, collections, and filer logs follow."""
    path = posixpath.normpath(str(path or "").strip("/"))
    sources.assert_not_source(path)
    parts = path.split("/")
    full = os.path.realpath(os.path.join(ROOT, path))
    if (
        len(parts) != 2
        or parts[0].startswith(".")
        or parts[1].startswith(".")
        or is_protected(path)
        or not full.startswith(ROOT + os.sep)
        or not os.path.isdir(full)
    ):
        raise ValidationError("Only a project folder (one level inside a category) can be renamed here.")
    if not os.access(ROOT, os.W_OK):
        raise ValidationError(no_write("change"))
    clean_name = re.sub(r'[\x00-\x1f\\/:*?"<>|]', "", str(name or "")).strip(" .")
    clean_name = clip_name(clean_name, 80).strip(" .")
    if not clean_name:
        raise ValidationError("Type a name for the folder.")
    new = f"{parts[0]}/{clean_name}"
    if new == path:
        return {"path": path}
    if is_protected(new):
        raise ForbiddenError("That folder name is reserved.")
    dst = os.path.realpath(os.path.join(ROOT, new))
    if not dst.startswith(ROOT + os.sep):
        raise ForbiddenError("Invalid destination folder.")
    for it in QUEUE_STORE.load()["items"]:
        if it.get("path", "").startswith(path + "/") and (
            it.get("sending") or (it.get("ask") or {}).get("state") in ("waiting", "working")
        ):
            raise ValidationError("Something from this folder is being prepared right now. Rename it when that is done.")
    with fs_lock:
        if os.path.exists(dst) and new.lower() != path.lower():
            raise ValidationError(f"There is already a folder called {clean_name} in {parts[0]}.")
        os.rename(full, dst)
    repath(path, new)
    if filer is not None:
        filer.repath(DATA, path, new)
    import library           # late: the index imports this module
    library.paths_moved({path: new})
    log(f"project renamed: {path} -> {new}")
    INDEX_WAKE.set()
    return {"path": new}
