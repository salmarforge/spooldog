"""Which spool is on each printer head, as the person said: head_spools.json in the data folder.

One entry per head number (1-based, a string key): {"spool": <spoolmatch.identity()>, "report": <the head's
spoolmatch.head_report() when chosen>, "at": "<iso time>"}. A choice holds while the head reports the same
preset. When the head reports another one (a new spool or preset) the choice is dropped and the entry keeps only
{"spool": None, "report", "at", "asked": True}, so the card asks until the person answers or clears it. Nothing
here ever talks to the printer: the report is read from printer_loaded() by the caller.
"""
import os
import time

import spoolmatch
from config import DATA, NotFound, ValidationError
from store import JsonStore

STORE = JsonStore(os.path.join(DATA, "head_spools.json"), dict)


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _present(loaded):
    """{"1": head, ...} for the heads that hold a spool now; {} when the printer didn't answer."""
    if not isinstance(loaded, dict) or not isinstance(loaded.get("heads"), list):
        return {}
    return {str(h.get("head")): h for h in loaded["heads"] if isinstance(h, dict) and h.get("present")}


def current(loaded):
    """The stored choices, after turning each one whose head now reports another spool into a question (saved
    once). A head that isn't reported (printer off, head empty) keeps its choice."""
    data = STORE.load()
    heads = _present(loaded)
    stale = [n for n, e in data.items() if n in heads and isinstance(e, dict)
             and e.get("report") != spoolmatch.head_report(heads[n])]
    if not stale:
        return {n: e for n, e in data.items() if isinstance(e, dict)}

    def fix(d):
        for n in stale:
            e = d.get(n)
            if isinstance(e, dict) and n in heads and e.get("report") != spoolmatch.head_report(heads[n]):
                d[n] = {"spool": None, "report": spoolmatch.head_report(heads[n]), "at": _now(), "asked": True}
        return {k: v for k, v in d.items() if isinstance(v, dict)}

    return STORE.mutate(fix)


def head_of(loaded, n):
    """The present head n, or an error the page can show."""
    h = _present(loaded).get(str(n))
    if h is not None:
        return h
    if not isinstance(loaded, dict) or loaded.get("error") or not isinstance(loaded.get("heads"), list):
        raise ValidationError("The printer isn't answering, so the site can't tell what is on that head.",
                              status=503, code="printer_unreachable")
    raise NotFound(f"Head {n} has no spool loaded.")


def choose(loaded, n, spool, rows):
    """Remember that the spool (an identity as the pick list gives it) is on head n; answers the head's match."""
    head = head_of(loaded, n)
    row = spoolmatch.find_spool(spool, rows) if isinstance(spool, dict) else None
    if row is None or not spoolmatch.usable(row):
        raise ValidationError("That spool isn't in your list any more, or it's used up.", code="no_spool")
    entry = {"spool": spoolmatch.identity(row), "report": spoolmatch.head_report(head), "at": _now()}
    STORE.mutate(lambda d: d.__setitem__(str(n), entry))
    return {"head": n, "match": spoolmatch.match_head(head, rows, entry)}


def clear(loaded, n, rows):
    """Forget head n's choice (and any question about it); answers the ranked guess."""
    STORE.mutate(lambda d: d.pop(str(n), None))
    return {"head": n, "match": spoolmatch.match_head(head_of(loaded, n), rows)}


def pick_list(loaded, n, rows, q=""):
    """GET /api/printer/heads/<n>/spools: ranked spools first, then the other usable ones by name."""
    head = _present(loaded).get(str(n))
    if head is None and isinstance(loaded, dict) and isinstance(loaded.get("heads"), list) and not loaded.get("error"):
        raise NotFound(f"Head {n} has no spool loaded.")
    chosen = current(loaded).get(str(n))
    return {"head": n, "spools": spoolmatch.candidates(head, rows, q, chosen)}


def sent_spool(report, n, rows):
    """At Send: the identity of the spool chosen for head n while it reports what it does now (report), so the
    print's grams come off it; None when there is no such choice or the spool is gone."""
    e = STORE.load().get(str(n))
    if not isinstance(e, dict) or not e.get("spool") or not report or e.get("report") != report:
        return None
    row = spoolmatch.find_spool(e["spool"], rows)
    return spoolmatch.identity(row) if row is not None and spoolmatch.usable(row) else None
