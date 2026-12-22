"""What a print cost: its grams at what its spool was bought for, and electricity by the hour. Money is only ever
worked out from numbers somebody typed (or Spoolman holds); anything not known is None, never a guess."""
import re

_SIZE_RE = re.compile(r"^(?:(\d+(?:[.,]\d+)?)\s*(kg|g))(?:\s*x\s*(\d+))?$", re.I)


def money(v):
    """A typed amount ("24.99", "24,99", "$24.99") -> a number of 0 or more, else None."""
    if v is None or isinstance(v, bool):
        return None
    t = re.sub(r"[^\d.,-]", "", str(v))
    t = t.replace(",", "") if "." in t else t.replace(",", ".")
    try:
        n = float(t)
    except ValueError:
        return None
    return n if 0 <= n < 1e9 else None


def size_grams(v):
    """A Spool size cell ("750 g", "1 kg", "250 g x 4") -> grams, else None."""
    m = _SIZE_RE.match(str(v or "").strip())
    if not m:
        return None
    g = float(m.group(1).replace(",", ".")) * (1000 if m.group(2).lower() == "kg" else 1) * int(m.group(3) or 1)
    return int(round(g)) or None


def price_cell(cell, size=""):
    """A Price cell -> (price, the grams it bought). "24.99 / 750 g" says both; a bare "24.99" is for the spool
    size in its own column. Either is None when not known."""
    head, _, tail = str(cell or "").partition("/")
    price = money(head)
    if price is None:
        return None, None
    return price, size_grams(tail if tail.strip() else size)


def per_gram(price, grams):
    return None if price is None or not grams else price / grams


def add_up(prints):
    """prints: (outcome, copies, filament cost or None, electricity cost) -> what was spent on printed and on failed
    or cancelled ones, how much of that is electricity, how many prints were priced and how many had no known cost."""
    t = {"printed": 0.0, "failed": 0.0, "power": 0.0, "priced": 0, "unknown": 0}
    for outcome, n, filament, power in prints:
        if filament is None:
            t["unknown"] += n
            continue
        t["printed" if outcome == "printed" else "failed"] += (filament + power) * n
        t["power"] += power * n
        t["priced"] += n
    return dict(t, printed=round(t["printed"], 2), failed=round(t["failed"], 2), power=round(t["power"], 2))
