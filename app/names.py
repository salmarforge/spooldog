"""File and folder names that fit on a disk."""
import unicodedata


def clip_name(name, chars, max_bytes=200):
    """A name cut to what a disk takes: 255 bytes, which is far fewer letters in Chinese or emoji."""
    return name[:chars].encode("utf-8", "ignore")[:max_bytes].decode("utf-8", "ignore")


def fold(text):
    """Text as search compares it: lower case, and an accent typed or stored either way (one letter, or a letter and
    its mark, as a Mac writes file names) is the same letter."""
    return unicodedata.normalize("NFC", text).lower()


def odd_name(name):
    """True for a name on disk that is not valid UTF-8 (from an old computer or pack): no page can show or ask for it."""
    return not name.isascii() and any("\udc80" <= c <= "\udcff" for c in name)


def shown_name(name):
    """A name with the bytes that are not UTF-8 shown as a replacement mark."""
    return name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def path_fixer(old, new=None):
    """fix(path) for a file or folder moved from old to new: the path itself and everything below it follows. For
    several moved at once old is {old: new, ...}; the closest one that holds the path counts."""
    moved = dict(old) if new is None else {old: new}

    def fix(p):
        at = p
        while at:
            if at in moved:
                return moved[at] + p[len(at):]
            at = at.rpartition("/")[0]
        return p
    return fix


def sheet_name(name, fallback="list"):
    """A list's name as a file to download: letters of any alphabet stay, marks a disk may refuse go."""
    kept = "".join(c for c in unicodedata.normalize("NFC", str(name)) if c.isalnum() or c in " _-" or unicodedata.category(c)[0] == "M")
    return clip_name(" ".join(kept.split()), 100).strip() or fallback
