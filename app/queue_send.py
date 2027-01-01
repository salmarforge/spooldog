"""Send to printer: turning the part, laying it out, slicing and uploading (never starting a print)."""
import io
import json
import os
import re
import threading
import time
import traceback
import zipfile

import numpy as np

import config
import headspool
import membudget
import meshio
import plates
import settings
import sources
import spoolmatch
from config import (
    BED, HEX_RE, MODEL_EXT, PRINTER_URL, ROOT, SLICER_DOC_URL, estimate, ext_of, log, NotFound, stem_of,
    ValidationError,
)
from library import read_bytes, resolve
from printer import printer_loaded
from store import QUEUE_STORE
from queue_ask import _ask_hint
from queue_spools import _hexdist, _spool_row, spool_rows
from queue_estimate import _fine_nozzle
from queue_items import q_change

SENDS = {}
SEND_POLL_S = 5
SEND_LOST_S = 30        # a job the helper has neither queued nor answered for this long is gone
SEND_LOST = "the slicer helper lost this job, so it did not go out. Send it again."
send_lock = threading.Lock()
SPOOL_PRESET = [
    (r"petg", "Generic PETG @U1"),
    (r"tpu", "Snapmaker TPU 90A @U1"),
    (r"silk", "Snapmaker PLA Silk @U1"),
    (r"matte", "Snapmaker PLA Matte @U1"),
    (r"snapspeed", "Snapmaker PLA SnapSpeed @U1"),
    (r"pla", "Snapmaker PLA SnapSpeed @U1"),
]
PROFILE_LABEL = {
    "standard": "0.20 mm standard",
    "minis": "0.12 mm fine, supports",
    "minis02": "0.08 mm on the 0.2 mm nozzle, supports",
}

# ------------------------------------------------------------------ Orientation & Send to printer (print=false upload)
_ORIENT_CHUNK = 1 << 16      # faces worked on at a time; a multiple of 8, so the packed masks line up


def orient(tris):
    """Turn a part onto the side with least overhang and good bed contact. Returns (tris, overhang_mm2, description).

    The double-precision work goes a slice of faces at a time; only each face's area and two bits per candidate side
    are kept for the whole part (see membudget.TURN_BYTES_PER_FACE). The areas are kept so that every sum adds the same numbers in the same order as
    working on the whole mesh at once would: the chosen side must not depend on the slicing.
    A side that rests on nothing only wins when no candidate gets a base: a part standing on its own base is not stood on its tip."""
    t = np.asarray(tris)
    count = len(t)
    slices = [slice(i, min(i + _ORIENT_CHUNK, count)) for i in range(0, count, _ORIENT_CHUNK)]

    def faces(sl):
        c = t[sl].astype(np.float64)
        cr = np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0])
        return c, cr, np.linalg.norm(cr, axis=1) / 2

    def normals(cr, ar):
        ok = ar > 1e-9
        n = np.zeros_like(cr)
        n[ok] = cr[ok] / (2 * ar[ok, None])
        return n, ok

    # the area facing each way, in steps of 1/50: one cell for every rounded normal from (-50,-50,-50) to (50,50,50)
    area = np.empty(count)
    facing = np.zeros(101 ** 3)
    for sl in slices:
        _c, cr, ar = faces(sl)
        area[sl] = ar
        n, ok = normals(cr, ar)
        key = np.clip(np.round(n[ok] * 50).astype(np.int64), -50, 50) + 50
        np.add.at(facing, (key[:, 0] * 101 + key[:, 1]) * 101 + key[:, 2], ar[ok])
    cells = np.flatnonzero(facing)
    w = facing[cells]
    cands = [np.array(v, float) for v in ((0, 0, -1), (0, 0, 1), (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0))]
    for i in np.argsort(-w)[:8]:
        v = (np.array(np.unravel_index(cells[i], (101, 101, 101))) - 50) / 50.0
        if np.linalg.norm(v) > 0.5:
            cands.append(v / np.linalg.norm(v))
    del facing

    def rot_to_down(d):
        a, b = d / np.linalg.norm(d), np.array([0.0, 0.0, -1.0])
        v, c = np.cross(a, b), float(np.dot(a, b))
        if np.linalg.norm(v) < 1e-9:
            return np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
        vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
        return np.eye(3) + vx + vx @ vx * (1 / (1 + c))

    rots = [rot_to_down(d) for d in cands]
    ups = [R.T[:, 2] for R in rots]
    low, high = np.full(len(rots), np.inf), np.full(len(rots), -np.inf)
    for sl in slices:
        verts = t[sl].astype(np.float64).reshape(-1, 3)
        for k, up in enumerate(ups):
            vz = verts @ up
            low[k], high[k] = np.minimum(low[k], vz.min()), np.maximum(high[k], vz.max())

    on_bed = np.zeros((len(rots), (count + 7) // 8), np.uint8)      # one bit a face: flat on the bed ...
    hangs = np.zeros_like(on_bed)                                   # ... or hanging over it
    for sl in slices:
        c, cr, ar = faces(sl)
        n, _ok = normals(cr, ar)
        cen = c.mean(1)
        cut = slice(sl.start // 8, (sl.stop + 7) // 8)
        for k, up in enumerate(ups):
            nz, z = n @ up, cen @ up - low[k]
            on_bed[k, cut] = np.packbits((nz < -0.985) & (z < 0.15))
            hangs[k, cut] = np.packbits((nz < -0.707) & (z >= 0.15))

    def area_of(bits):
        return area[np.unpackbits(bits, count=count).view(bool)].sum()

    scored = [(area_of(on_bed[k]), area_of(hangs[k]), high[k] - low[k]) for k in range(len(rots))]
    del on_bed, hangs
    holds = max(contact for contact, _over, _h in scored)      # the best base any candidate gets

    best = as_is = None
    for k, (contact, over, h) in enumerate(scored):
        score = over - 0.25 * min(contact, 4000) + 0.01 * h + (500 if contact < 30 else 0)
        if k == 0:
            as_is = score           # the first candidate is the part as the file has it
        if contact < 30 <= holds:
            continue        # a part resting on a tip or an edge has no base to print on, so it loses to any that has one
        if best is None or score < best[0] - 1e-6:
            best = (score, rots[k], contact)

    if not (scored[0][0] < 30 <= holds) and as_is <= best[0] + max(50.0, 0.1 * abs(best[0])):
        out, how = np.asarray(tris, dtype=np.float32), "as the file has it"
    else:
        out = np.empty((count, 3, 3), np.float32)
        for sl in slices:
            out[sl] = (t[sl].astype(np.float64).reshape(-1, 3) @ best[1].T).reshape(-1, 3, 3)
        how = f"turned onto its flattest side ({best[2]:.0f} mm² on the bed)"

    t = out         # faces() reads the turned part from here on
    zmin = min((float(out[sl, :, 2].min()) for sl in slices), default=0.0)
    steep = np.zeros(count, bool)
    for sl in slices:
        c, cr, ar = faces(sl)
        area[sl] = ar
        nz = np.where(ar > 1e-9, cr[:, 2] / np.maximum(2 * ar, 1e-12), 0)
        steep[sl] = (nz < -0.9) & (c.mean(1)[:, 2] - zmin >= 0.15)
    return out, float(area[steep].sum()), how


def _layout(tris, arranged, designer_support):
    """How a part that is not a figure goes on the bed -> (tris, extra settings, description). A saved slicer
    project (arranged) is never turned and gets supports only when it has them on: someone already laid it out,
    and holes and bridges look like overhang to orient(). A plain model is turned onto its best side."""
    on = ["enable_support=1", "support_type=tree(auto)"]
    if arranged:
        if str(designer_support) == "1":
            return tris, on, "as the project has it, tree supports (the project has them on)"
        return tris, [], "as the project has it"
    tris, over, how = orient(tris)
    if over > 300:
        return tris, on, how + f", tree supports for {over:.0f} mm² of overhang"
    return tris, [], how


def send_plan(item):
    path = item["path"]
    if ext_of(path) not in MODEL_EXT:
        raise ValidationError("This is a pack of several models. Open it and add the one you want.")
    cols = [c for c in item.get("colours") or [] if c.get("hex") and c["hex"] != "rainbow"]
    if len({c["hex"].upper() for c in cols}) > 1:
        raise ValidationError("This one has several colours, which Send to printer can't do." + _ask_hint())
    if not settings.is_filed(path):
        raise ValidationError("This file has not been filed yet. Give it a place first under Home, New uploads.")
    figure = settings.is_minis(path)
    profile = "minis" if figure else "standard"
    loaded = printer_loaded().get("heads") or []
    want = cols[0] if cols else None
    head, preset, is_loaded = 1, "Snapmaker PLA SnapSpeed @U1", False
    if want:
        near = sorted((h for h in loaded if h.get("hex")), key=lambda h: _hexdist(h["hex"], want["hex"]))
        if near and _hexdist(near[0]["hex"], want["hex"]) < 30:
            head = near[0]["head"]
            is_loaded = True
        else:
            free = [h["head"] for h in loaded if not h.get("present")]
            head = free[0] if free else 1
        text = " ".join(str(want.get(k, "")) for k in ("material", "finish", "brand", "colour")).lower()
        preset = next(p for rx, p in SPOOL_PRESET if re.search(rx, text) or rx == "pla")
    elif loaded:
        h1 = loaded[0]
        text = f"{h1.get('type', '')} {h1.get('sub', '')}".lower()
        preset = next(p for rx, p in SPOOL_PRESET if re.search(rx, text) or rx == "pla")
        is_loaded = True
        row = _spool_row(h1.get("hex") or "")
        want = {"hex": h1.get("hex") or "", "colour": row.get("colour") or "", "brand": row.get("brand", "")}

    if _fine_nozzle(head):
        # this head has the 0.2 mm nozzle: figures get the 0.08 mm profile and the 0.2 filament presets
        if not figure:
            raise ValidationError(f"Head {head} has the 0.2 mm nozzle, which is for figures." + _ask_hint())
        if "TPU" in preset:
            raise ValidationError("TPU can't go through the 0.2 mm nozzle." + _ask_hint())
        profile, preset = "minis02", preset + " 0.2 nozzle"

    disk, _inner = resolve(path)
    src = sources.split(path)[0]        # an extra source is only read: like a read-only library, a category gets it
    rel_disk = path.strip("/") if src else os.path.relpath(disk, ROOT).replace(os.sep, "/")
    pdir = rel_disk.rsplit("/", 1)[0] if "/" in rel_disk else ""
    parts = pdir.split("/")
    if "source" in parts:
        pdir = "/".join(parts[:parts.index("source")])
    title = re.sub(r'[\\/:*?"<>|]', "", item.get("title") or stem_of(path)).strip().lstrip(".")
    tail = f", plate {item['plate']}" if item.get("plate") else ""
    if tail and title.endswith(tail):       # a long name is cut before the plate's number, not through it
        title = title[:-len(tail)][:60 - len(tail)] + tail
    title = title[:60] or "Print"
    lib = {"path": src["name"], "label": src["name"]} if src else settings.protected_for(pdir)
    if lib is not None:      # made from a read-only library: the project goes to a category instead
        if title.lower() == lib["label"].lower():
            title = "Print"
        pdir = f"{settings.projects_category(lib)}/{title}"
    cname = re.sub(r'[\\/:*?"<>|]', " ", (want or {}).get("colour") or "").strip()
    slug = lambda s: re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")  # noqa: E731
    scale = float(item.get("scale") or 100)
    sz = "" if abs(scale - 100) < 0.05 else f" {scale:g}%"
    gcode = (slug(f"{title}{sz} {cname}") or "print")[:110] + "_SMOOTH.gcode"
    pname = f"{' '.join(filter(None, [title + sz, cname.lower()]))} (U1 slot {head}, SMOOTH plate).3mf"
    return {
        "profile": profile,
        "figure": figure,
        "head": head,
        "preset": preset,
        "colour": (want or {}).get("hex", ""),
        "gcode": gcode,
        "project_dir": pdir,
        "project_name": pname,
        "colour_name": cname,
        "loaded": is_loaded,
        "cool": "creality" in str((want or {}).get("brand", "")).lower() and "SnapSpeed" in preset,
    }


def q_send(qid):
    with send_lock:
        return _q_send(qid)


def _q_send(qid):
    if not PRINTER_URL:
        raise ValidationError("No printer is set up. Add the printer's address to send jobs to it.", code="no_printer")
    if estimate is None or not estimate.configured():
        raise ValidationError(
            f"Send to printer needs a slicer helper, which is not set up on this install. See {SLICER_DOC_URL} to set one up."
            + _ask_hint(),
            code="no_slicer",
        )
    if not estimate.supports_send():
        raise ValidationError(
            "Send to printer is turned off on this site (PRINTS_SEND=0). Estimates work, and you can slice and send in OrcaSlicer."
            + _ask_hint(),
            code="send_unsupported",
        )
    if not estimate.available():
        raise ValidationError("The slicer helper is not answering right now. Check that it is running, then try again." + _ask_hint())
    item = next((x for x in QUEUE_STORE.load()["items"] if x["id"] == qid), None)
    if item is None:
        raise NotFound("That is not there any more. Reload the page.")
    if item.get("status") == "printed":
        raise ValidationError("This one is already printed. Queue it again to reprint it.")
    sd = item.get("sending")
    if sd and time.time() - sd.get("t0", 0) < 1800:
        return item
    plan = send_plan(item)
    one = plates.pick(item["path"], item.get("plate"))      # before the memory pool: reading plates takes its own
    if item.get("plate") and not one:
        raise ValidationError("That plate is not in the file any more. Open the file and queue it again.")
    scale = float(item.get("scale") or 100)
    # the whole mesh is read here and sent as it is, so it takes its share of one memory pool until it is handed on;
    # a part that is not a figure is also turned onto its best side (orient)
    turn = not plan["figure"] and plan["profile"] != "minis02"
    with membudget.HEAVY.take(membudget.guess_peak(item["path"], turn), f"send {item['path']}"), \
            membudget.watch("send", item["path"]) as w:
        return _send_mesh(qid, item, plan, scale, w, one)


def _send_mesh(qid, item, plan, scale, w, one=None):
    designer_support = None
    arranged = False        # a saved slicer project: someone already laid it out and chose its supports
    data = read_bytes(item["path"])
    ext = ext_of(item["path"])
    tris, slots, _pal = plates.mesh(data, one["items"]) if one else meshio.read_mesh(data, ext)
    w["faces"] = len(tris)
    if len(tris) > estimate.MAX_FACES:
        raise config.ModelTooBig(membudget.TOO_BIG_MSG)      # the helper would refuse it after all the work
    if not plan["figure"] and ext == ".3mf":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                designer_support = json.loads(z.read("Metadata/project_settings.config")).get("enable_support")
                arranged = True
        except Exception:
            designer_support = None
    del data

    if slots is not None and len(np.unique(slots)) > 1:
        raise ValidationError("This file is painted in several colours, which Send to printer can't do." + _ask_hint())
    del slots, _pal
    tris = np.asarray(tris, dtype=np.float32)
    if not tris.flags.writeable:
        tris = tris.copy()
    tris *= np.float32(scale / 100.0)      # in place: the same numbers as a scaled copy, without a second mesh
    how = "as modelled (figure)"
    sets = ["curr_bed_type=High Temp Plate"]
    if plan["cool"]:
        sets += ["nozzle_temperature=215,215,215,215", "nozzle_temperature_initial_layer=215,215,215,215"]
    if plan["profile"] == "minis02":
        pass  # the 0.2 mm preset already has supports on the model, fused feet and no brim
    elif plan["figure"]:
        sets += [
            "support_on_build_plate_only=0", "support_bottom_z_distance=0.01",
            "support_top_z_distance=0.24", "sparse_infill_density=15%", "brim_type=no_brim",
        ]
    else:
        tris, more, how = _layout(tris, arranged, designer_support)
        sets += more
    ext_mm = np.ptp(tris.reshape(-1, 3), axis=0)
    if ext_mm[0] > BED[0] - 2 or ext_mm[1] > BED[1] - 2 or ext_mm[2] > BED[2]:
        raise ValidationError(f"Too big for the printer at this size ({ext_mm[0]:.0f} × {ext_mm[1]:.0f} × {ext_mm[2]:.0f} mm).")

    if not config.SEND_DRY:
        os.makedirs(os.path.join(ROOT, plan["project_dir"]), exist_ok=True)
    jid = estimate.submit_send(tris, plan["profile"], item.get("title") or stem_of(item["path"]), dict(plan, set=sets))
    del tris
    rep = next((h for h in (printer_loaded().get("heads") or []) if h.get("head") == plan["head"]), None)
    rep = spoolmatch.head_report(rep) if plan["loaded"] and rep and rep.get("present") else None
    chosen = headspool.sent_spool(rep, plan["head"], spool_rows()[0]) if rep else None
    with QUEUE_STORE.lock:
        q = QUEUE_STORE.load()
        it = next(x for x in q["items"] if x["id"] == qid)
        it["sending"] = {
            "job": jid, "t0": time.time(), "head": plan["head"], "how": how,
            "preset": plan["preset"], "colour": plan["colour_name"], "loaded": plan["loaded"],
            "hex": plan["colour"],
        }
        if rep:
            it["sending"]["report"] = rep       # what the head said it holds: its spool takes the grams
        if chosen:
            it["sending"]["spool"] = chosen     # the spool the person said is on that head: it takes them first
        QUEUE_STORE.save(q)
        item = it
    threading.Thread(target=_send_watch, args=(qid, jid), daemon=True).start()
    log(f"send {qid} -> {jid} head {plan['head']} {plan['profile']} {how}")
    return item


def _send_watch(qid, jid):
    if jid in SENDS:
        return
    SENDS[jid] = True
    try:
        t0 = time.time()
        r = gone = None
        while time.time() - t0 < 3600:
            r = estimate.result(jid)
            if r and not r.get("pending"):
                break
            if r or not estimate.configured():      # still queued, or the shared folder itself is away
                gone = None
            elif gone is None:
                gone = time.time()
            elif time.time() - gone >= SEND_LOST_S:
                r = {"ok": False, "error": SEND_LOST, "lost": True}
                break
            time.sleep(SEND_POLL_S)
        with QUEUE_STORE.lock:
            q = QUEUE_STORE.load()
            it = next((x for x in q["items"] if x["id"] == qid), None)
            if it is not None and (it.get("sending") or {}).get("job") not in (None, jid):
                return
            sd = (it or {}).pop("sending", None) if it else None
            if it is not None and r and r.get("ok") and not r.get("dry") and HEX_RE.match(str((sd or {}).get("hex") or "")):
                it["sent_hex"] = sd["hex"].upper()      # the colour it went out in: its spool loses the grams
                if sd.get("report"):
                    it["sent_head"] = sd["report"]      # and the head it went to: the spool is matched on it
                else:
                    it.pop("sent_head", None)
                if sd.get("spool"):
                    it["sent_spool"] = sd["spool"]      # the spool chosen for that head, before any matching
                else:
                    it.pop("sent_spool", None)
            if it is not None:
                QUEUE_STORE.save(q)
        if it is None:
            return
        sd = sd or {}
        said = f", {sd['colour']}" if sd.get("colour") else ""
        if r and r.get("ok") and r.get("dry"):
            h, m = divmod(int(r.get("minutes") or 0), 60)
            q_change(qid, {
                "info": f"Trial send: sliced only, nothing went to the printer (this site has PRINTS_SEND=dry) · "
                        f"head {r.get('head')}{said}, {sd.get('preset', '').replace(' @U1', '')} · "
                        f"{sd.get('how', '')} · {r['grams']} g, {h} h {m:02d} m",
            })
        elif r and r.get("ok"):
            h, m = divmod(int(r.get("minutes") or 0), 60)
            need = "" if sd.get("loaded", True) else f" (NOT loaded: put it in head {r['head']} first)"
            info = (
                f"On the printer as {r['gcode']} (not started) · head {r['head']}{said}{need}, "
                f"{sd.get('preset', '').replace(' @U1', '')} · "
                f"{PROFILE_LABEL.get(r.get('profile'), '0.20 mm standard')}, smooth plate · "
                f"{sd.get('how', '')} · {r['grams']} g, {h} h {m:02d} m · project saved as {r['project']}"
            )
            done = {"gcode": r["gcode"], "info": info, "log": "Sent to the printer from the site."}
            if it.get("status") != "printed":       # marked printed while it was sliced: that stays, with its numbers
                done.update(status="uploaded",
                            estimate={"grams": r["grams"], "minutes": r["minutes"], "profile": r.get("profile")})
            q_change(qid, done)
        else:
            err = (r or {}).get("error") or "timed out waiting to prepare the job"
            failed = {"log": f"Send to printer failed: {err}"}
            if r and r.get("lost"):
                failed["info"] = f"Not sent: {err}"         # on the card itself, not only in the log
            q_change(qid, failed)
    except Exception:
        traceback.print_exc()
    finally:
        SENDS.pop(jid, None)


def resume_sends():
    for it in QUEUE_STORE.load()["items"]:
        sd = it.get("sending")
        if sd and sd.get("job"):
            threading.Thread(target=_send_watch, args=(it["id"], sd["job"]), daemon=True).start()
