"""The queue itself: the whole list, and adding, changing and deleting items."""
import io
import os
import secrets
import threading
import time

from PIL import Image, ImageOps

import plates
import settings
from config import (
    CAD_EXT, CAD_REFUSED, IMAGE_EXT, MAX_PHOTO_BYTES, MODEL_EXT, PHOTO_DIR, ext_of, log, NotFound, PayloadTooLarge, same_version,
    stem_of, ValidationError,
)
from library import resolve, version_of
from mover import moved_to
from store import QUEUE_STORE
from queue_ask import ask_agents
from queue_spools import _known_spools, _spool_warnings, list_stock
from queue_fields import PICTURE_REFUSED, _apply_fields, _book_by_hand, _file_filaments
from queue_lists import _check_list, queue_totals
from queue_history import _cost_of, _cost_parts, _price_rows
from queue_estimate import _fine_nozzle, estimate_get, estimate_start, file_estimate
from queue_again import _last_time


def _file_changed(it):
    """The file's version now, when a job still to print was queued with another one; else None."""
    if it.get("status") == "printed" or not it.get("v"):
        return None
    try:
        v = version_of(it["path"])
    except Exception:
        return None
    return None if same_version(it["v"], v) else v


def _refresh_replaced(q):
    """A queued file replaced in place: its estimate (and with it grams and cost) is the old file's, so it is
    worked out again. Answers the queue as it is after that."""
    changed = {it["id"]: (v, file_estimate(it["path"], it.get("plate"))) for it in q["items"] if (v := _file_changed(it))}
    if not changed:
        return q
    again = []
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        for it in q["items"]:
            v, est = changed.get(it["id"], (None, None))
            if v is None or it.get("v") == v:
                continue
            old = (it.pop("estimate", None) or {}).get("profile")
            it["v"] = v
            if est:
                it["estimate"] = est
            else:
                again.append((it["id"], it["path"], it.get("scale", 100.0), None if old in ("file", "project") else old,
                              it.get("plate")))
        QUEUE_STORE.save(q)
    for args in again:
        threading.Thread(target=_auto_estimate, args=args, daemon=True).start()
    return q


def q_list():
    q = _refresh_replaced(QUEUE_STORE.load())
    items = []
    for it in q["items"]:
        # the file's version as it is now: a project replaced in place must not show its old mesh or thumbnail
        # (browsers keep those by path + v)
        try:
            v = version_of(it["path"])
        except Exception:
            v = it.get("v")
        items.append(dict(it, v=v) if v != it.get("v") else it)
    by_id = {it["id"]: it for it in q["items"]}
    items = [dict(it, last_time=_last_time(by_id[it["again_of"]]))
             if it.get("again_of") in by_id and it.get("status") != "printed" else it for it in items]
    known = _known_spools()
    items = _spool_warnings(items, known)
    agents = ask_agents()
    totals = queue_totals(q)
    for lst in totals["lists"]:
        lst["stock"] = list_stock([it for it in q["items"] if it.get("list") == lst["id"]], known)
    prices = _price_rows()
    if prices:
        rate = settings.power_per_hour()
        parts = {it["id"]: _cost_parts(it, prices, rate) for it in q["items"]}
        by_item = {i: _cost_of([p]) for i, p in parts.items()}
        items = [dict(it, cost=by_item[it["id"]]) if by_item.get(it["id"]) else it for it in items]
        for lst in totals["lists"]:
            lst["cost"] = _cost_of([parts[it["id"]] for it in q["items"] if it.get("list") == lst["id"]])
    return dict(q, items=items, agents=agents, claude=any(a["alive"] for a in agents), priorities=settings.priorities(),
                **totals)


def q_add(body):
    path = str(body.get("path", "")).strip("/")
    try:
        disk, inner = resolve(path)
    except NotFound:
        new = moved_to(path)
        where = (f"It was moved to {os.path.dirname(new)}: add it from there." if new
                 else "It may have been moved, renamed or deleted. Reload the page.")
        raise NotFound(f"{os.path.basename(path)} is not there any more. {where}") from None
    if inner is None and os.path.isdir(disk):
        raise ValidationError("That is a folder. Open it and add the models you want.")
    if ext_of(path) in CAD_EXT:
        raise ValidationError(CAD_REFUSED)
    if ext_of(path) in IMAGE_EXT:
        raise ValidationError(PICTURE_REFUSED)
    item = {
        "id": secrets.token_hex(4),
        "path": path,
        "title": "",
        "scale": 100.0,
        "copies": 1,
        "copies_done": 0,
        "colours": [],
        "note": "",
        "info": "",
        "status": "queued",
        "added": time.strftime("%Y-%m-%d %H:%M"),
        "by": str(body.get("by", "site"))[:20],
        "history": [],
    }
    try:
        item["v"] = version_of(path)
    except Exception:
        pass
    one = plates.pick(path, body.get("plate"))      # one plate of a project is a print of its own
    if one:
        item["plate"] = one["n"]
    _apply_fields(item, body)
    if not item["title"]:
        item["title"] = stem_of(path) + (f", plate {one['n']}" if one else "")
    if one and "size" not in item:
        item["size"] = [round(v * item["scale"] / 100, 1) for v in one["size"]]
    if not item.get("estimate"):
        est = file_estimate(path, item.get("plate"))       # a sliced file says its own time and filament: no estimate job
        if est:
            item["estimate"] = est
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        item["list"] = _check_list(q, str(body["list"])) if body.get("list") else q["lists"][0]["id"]
        q["items"].append(item)
        QUEUE_STORE.save(q)
    if not item.get("estimate") and item["by"] != "claude":
        threading.Thread(target=_auto_estimate, args=(item["id"], path, item["scale"], None, item.get("plate")),
                         daemon=True).start()
    return item


def q_change(qid, body, agent=None):
    new_fils = None
    p = str(body.get("path") or "").strip("/")
    if p and "colours" not in body:     # a swapped file is read before the lock, not under it
        cur = next((it for it in QUEUE_STORE.load()["items"] if it["id"] == qid), None)
        if cur is not None and cur.get("path") != p:
            new_fils = (p, _file_filaments(p))
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        items = q["items"]
        idx = next((i for i, it in enumerate(items) if it["id"] == qid), None)
        if idx is None:
            raise NotFound("That is not there any more. Reload the page.")
        item = items[idx]
        if body.get("list") and body["list"] != item["list"]:   # to another list: at its end
            item["list"] = _check_list(q, str(body["list"]))
            items.append(items.pop(idx))
            idx = len(items) - 1
        done, status = int(item.get("copies_done", 0)), item.get("status")
        _apply_fields(item, body, agent, new_fils)
        _book_by_hand(item, body, done, status)
        mv = body.get("move")
        if mv in ("up", "down"):        # past the next unprinted item of the same list
            live = [i for i, it in enumerate(items) if it.get("status") != "printed" and it["list"] == item["list"]]
            near = [i for i in live if i < idx] if mv == "up" else [i for i in live if i > idx]
            if near:
                j = near[-1] if mv == "up" else near[0]
                items[idx], items[j] = items[j], items[idx]
        elif isinstance(mv, dict):
            items.pop(idx)
            j = next((i for i, it in enumerate(items) if it["id"] == mv.get("before")), len(items))
            if j < len(items):
                item["list"] = items[j]["list"]     # dropped before an item of another list: now on that list
            items.insert(j, item)
        elif mv in ("top", "bottom"):
            items.pop(idx)
            items.insert(0 if mv == "top" else len(items), item)
        item["updated"] = time.strftime("%Y-%m-%d %H:%M")
        QUEUE_STORE.save(q)
        return item


def q_delete(qid):
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        gone = [it for it in q["items"] if it["id"] == qid]
        if not gone:
            raise NotFound("That is not there any more. Reload the page.")
        q["items"] = [it for it in q["items"] if it["id"] != qid]
        QUEUE_STORE.save(q)
    for entry in gone[0].get("log", []):
        if entry.get("photo"):
            try:
                os.remove(os.path.join(PHOTO_DIR, entry["photo"]))
            except OSError:
                pass


def q_photo(qid, raw, note=""):
    if not raw:
        raise ValidationError("That picture file is empty.")
    if len(raw) > MAX_PHOTO_BYTES:
        raise PayloadTooLarge("That picture is too big (over 25 MB).")
    os.makedirs(PHOTO_DIR, exist_ok=True)
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
    except Exception:
        raise ValidationError("That file is not a picture the site can read.")
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:
        pass
    im = im.convert("RGB")
    im.thumbnail((1600, 1600))
    name = f"{qid}-{secrets.token_hex(3)}.jpg"
    dst = os.path.join(PHOTO_DIR, name)
    im.save(dst, "JPEG", quality=84)
    try:
        with QUEUE_STORE.lock:
            q = QUEUE_STORE.load()
            item = next((it for it in q["items"] if it["id"] == qid), None)
            if item is None:
                raise NotFound("That is not there any more. Reload the page.")
            item.setdefault("log", []).append({"t": time.strftime("%Y-%m-%d %H:%M"), "photo": name, "note": note[:500]})
            QUEUE_STORE.save(q)
            return item
    except Exception:
        try:
            os.remove(dst)
        except OSError:
            pass
        raise


def _auto_estimate(qid, path, scale, profile=None, plate=None):
    if ext_of(path) not in MODEL_EXT:
        return
    if not profile:
        profile = "standard"
        if settings.is_minis(path):
            profile = "minis02" if _fine_nozzle() else "minis"
    try:
        version = version_of(path)
        r = estimate_start(path, scale, profile, plate=plate)
        t0 = time.time()
        while r.get("state") == "pending" and time.time() - t0 < 3600:
            time.sleep(10)
            r = estimate_get(r["id"])
        if r.get("state") == "ready":
            it = next((x for x in QUEUE_STORE.load()["items"] if x["id"] == qid), None)
            if it is not None and not it.get("estimate") and float(it.get("scale", 100)) == float(scale) \
                    and version_of(path) == version:
                q_change(qid, {"estimate": {"grams": r.get("grams"), "minutes": r.get("minutes"),
                                            "profile": "project" if r.get("profile") == "project" else profile}})
    except NotFound:
        pass
    except Exception as e:
        log(f"auto estimate {path}: {e!r}"[:300])
