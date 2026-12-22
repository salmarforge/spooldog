"""How much memory reading a model takes, and one pool of it for the work that has to read a whole model in the
site's own process (estimates and Send to printer). Previews run in a helper process with a limit of their own
(media.py, meshjob.py) and do not take from this pool."""
import contextlib
import os
import tarfile
import threading
import time
import zipfile

from config import HEAVY_MB, Busy, ModelTooBig, NotFound, ext_of, log, mem_mb, release_memory
from library import TAR_EXT, archive_tree, resolve

MB = 1024 * 1024
WAIT_S = 60
GREW_LOG_MB = 300
BUSY_MSG = "The site is busy with another big model; try again in a minute."
TOO_BIG_MSG = "This model is too big to send from the site; slice it in OrcaSlicer."
TURN_BYTES_PER_FACE = 110
_ASSUMED_RATIO = 8      # a 3MF or zipped AMF inside a pack whose directory can't be read: its XML is about this much bigger


def _member(disk, inner):
    """Size of a file inside a pack, and a way to open it as a file (or None when the pack can't seek)."""
    d, _, base = inner.rpartition("/")
    for name, size, full in archive_tree(disk).get(d, {}).get("files", []):
        if name == base:
            return size, full
    raise NotFound(inner)


def file_size(rel):
    """Size of a file in the library, also one inside a pack."""
    disk, inner = resolve(rel)
    return os.path.getsize(disk) if inner is None else _member(disk, inner)[0]


def _zip_model_bytes(f, x):
    """Uncompressed size of the model part of a 3MF or zipped AMF, from its zip directory; None when not a zip."""
    try:
        with zipfile.ZipFile(f) as z:
            infos = z.infolist()
    except (zipfile.BadZipFile, OSError, EOFError, ValueError):
        return None
    if x == ".3mf":
        return sum(i.file_size for i in infos if i.filename.lower().endswith(".model"))
    return sum(i.file_size for i in infos if not i.is_dir())


@contextlib.contextmanager
def _open_member(disk, full):
    """A member of a zip or tar pack as a seekable file, or None (other packs are read in one go)."""
    if ext_of(disk) == ".zip":
        with zipfile.ZipFile(disk) as z, z.open(full) as f:
            yield f
    elif ext_of(disk) in TAR_EXT:
        with tarfile.open(disk) as t:
            yield t.extractfile(t.getmember(full))
    else:
        yield None


def _probe(disk, inner, full, fn):
    """fn(file) on the model file, or None when it can't be opened as a seekable file."""
    try:
        if inner is None:
            with open(disk, "rb") as f:
                return fn(f)
        with _open_member(disk, full) as f:
            return None if f is None else fn(f)
    except (OSError, KeyError, EOFError, zipfile.BadZipFile, tarfile.TarError):
        return None


def guess_peak(rel, turn=False):
    """Bytes a full read of this model will hold at its peak: binary STL about 3x the file, text STL and OBJ about
    6x, 3MF and AMF about 3x their uncompressed model part (plus the file); a file inside a pack is read into memory
    first, so one more copy of it. turn: Send will also turn the part onto its best side. That starts when the file
    itself has been let go, and holds up to TURN_BYTES_PER_FACE for each face, the mesh included: less than reading a
    binary STL took, so it only counts when it is the bigger of the two."""
    disk, inner = resolve(rel)
    x = ext_of(rel)
    full = None
    if inner is None:
        size = os.path.getsize(disk)
        extra = 0
    else:
        size, full = _member(disk, inner)
        extra = size
    if x == ".stl":
        head = _probe(disk, inner, full, lambda f: f.read(512)) or b""
        n = int.from_bytes(head[80:84], "little") if len(head) >= 84 else 0
        text = not (n > 0 and 84 + 50 * n == size) and head.lstrip().lower().startswith(b"solid")
        peak, faces = (6 if text else 3) * size, size // (150 if text else 50)
    elif x == ".obj":
        peak, faces = 6 * size, size // 80
    elif x in (".3mf", ".amf"):
        unc = _probe(disk, inner, full, lambda f: _zip_model_bytes(f, x))
        if unc is None:
            unc = size if inner is None and x == ".amf" else size * _ASSUMED_RATIO   # a plain XML AMF, or a guess
        peak, faces = size + 3 * unc, unc // 60
    else:
        peak, faces = 3 * size, 0
    return max(peak + extra, TURN_BYTES_PER_FACE * faces if turn else 0)


class Budget:
    """One pool of memory for the whole process. take() waits up to WAIT_S for room, then turns the job away."""

    def __init__(self, mb):
        self.total = int(mb) * MB
        self.used = 0
        self.cv = threading.Condition()

    @contextlib.contextmanager
    def take(self, need, what="", wait=WAIT_S):
        need = max(int(need), 1)
        if need > self.total:
            log(f"memory: refused {what} ({need // MB} MB needed, the pool is {self.total // MB} MB)")
            raise ModelTooBig(TOO_BIG_MSG)
        deadline = time.monotonic() + wait
        with self.cv:
            while self.used + need > self.total:
                left = deadline - time.monotonic()
                if left <= 0:
                    log(f"memory: busy, turned away {what} ({need // MB} MB needed, {self.used // MB} MB in use)")
                    raise Busy(BUSY_MSG)
                self.cv.wait(left)
            self.used += need
        try:
            yield
        finally:
            with self.cv:
                self.used -= need
                self.cv.notify_all()


HEAVY = Budget(HEAVY_MB)


@contextlib.contextmanager
def watch(kind, path):
    """Log a heavy job that grew this process by more than GREW_LOG_MB. Set info["faces"] inside the block."""
    rss0, hwm0 = mem_mb()
    info = {"faces": None}
    try:
        yield info
    finally:
        rss_end = mem_mb()[0]
        release_memory()
        rss1, hwm1 = mem_mb()
        grew = max(rss_end, hwm1 if hwm1 > hwm0 else 0) - rss0
        if grew > GREW_LOG_MB:
            log(f"memory: {kind} {path} grew the site by {grew} MB ({info['faces']} faces, now {rss1} MB, peak {hwm1} MB)")
