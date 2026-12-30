"""Centralized configuration, structured logging, and typed application errors."""
import logging
import os
import re
import sys

from names import odd_name

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
_LIB = os.path.join(HERE, "lib")
if _LIB not in sys.path:
    sys.path.insert(1, _LIB)
os.environ.setdefault("LIBARCHIVE", os.path.join(_LIB, "native", "libarchive.so.13"))

# Structured logger (concise timestamped lines matching container log format)
_LEVEL = os.environ.get("PRINTS_LOG_LEVEL", "").strip().upper()
logging.basicConfig(
    level=_LEVEL if _LEVEL in ("NOTSET", "DEBUG", "INFO", "WARN", "WARNING", "ERROR", "FATAL", "CRITICAL") else "INFO",
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger("prints")


def log(*args):
    logger.info(" ".join(str(a) for a in args))


def env_int(name, default):
    """A whole-number setting; left empty or mistyped, the site starts with the default."""
    t = os.environ.get(name, "").strip()
    try:
        return int(t) if t else default
    except ValueError:
        log(f"{name}={t!r} is not a whole number; using {default}")
        return default


def mem_mb():
    """(resident MB, peak resident MB) of this process, from /proc/self/status; (0, 0) where there is none."""
    rss = hwm = 0
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1]) // 1024
                elif line.startswith("VmHWM:"):
                    hwm = int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return rss, hwm


try:
    import ctypes
    _malloc_trim = ctypes.CDLL("libc.so.6").malloc_trim
except (OSError, AttributeError):
    _malloc_trim = None


def release_memory():
    """Hand the heap a big job freed back to the system. glibc keeps it otherwise, and the site then sits hundreds of
    MB higher after rendering a few models (measured: 207 MB held after ten thumbnails, 57 MB after this)."""
    if _malloc_trim is not None:
        try:
            _malloc_trim(0)
        except Exception:
            pass


# Paths & limits
CACHE = os.environ.get("PRINTS_CACHE", "/cache")
# Demo mode: a made-up library built in the cache; the real PRINTS_ROOT and PRINTS_DATA are never read or written.
DEMO = os.environ.get("SPOOLDOG_DEMO", "").strip().lower() in ("1", "true", "yes")
# Look-only demo (SPOOLDOG_DEMO_READONLY=1, only with the demo above): nothing a visitor does is saved. See demo_guard.py.
DEMO_READONLY = DEMO and os.environ.get("SPOOLDOG_DEMO_READONLY", "").strip().lower() in ("1", "true", "yes")
STATIC = os.path.realpath(os.path.join(HERE, "static"))
PORT = env_int("PRINTS_PORT", 8080)
# The wish page has a port of its own (0: none). PRINTS_WISH_URL: the address to show for it, when it is not this host and port.
WISH_PORT = 0 if os.environ.get("PRINTS_WISH_PORT") == "" else env_int("PRINTS_WISH_PORT", 8081)
WISH_URL = os.environ.get("PRINTS_WISH_URL", "").strip()
MAX_FACES = env_int("PRINTS_MAX_FACES", 1500000)
AR_FACES = env_int("PRINTS_AR_FACES", 250000)
AR_SCENE_FACES = env_int("PRINTS_AR_SCENE_FACES", 400000)
MAX_MODEL_BYTES = env_int("PRINTS_MAX_MODEL_MB", 400) * 1024 * 1024
MAX_PHOTO_BYTES = 25 * 1024 * 1024
MAX_JSON_BYTES = 65536
MESH_CACHE_MB = env_int("PRINTS_MESH_CACHE_MB", 4000)
# Memory: a preview (viewer mesh, thumbnail, AR) of a big model runs in a helper process held to this much address
# space; estimates and Send read in the site's own process and share one pool of this size between them.
MESH_MEM_MB = env_int("PRINTS_MESH_MEM_MB", 1200)
HEAVY_MB = env_int("PRINTS_HEAVY_MB", 1400)
# The demo keeps its list in a hidden folder so it does not show up as a loose file under Other files.
FILAMENT_FILE = os.environ.get("PRINTS_FILAMENTS", ".spooldog/Filaments.md" if DEMO else "Filaments.md")
PRINTER_URL = os.environ.get("PRINTS_PRINTER_URL", "").strip().rstrip("/")      # e.g. http://printer.lan:7125; empty = no printer
# Which kind of printer answers there: moonraker (Klipper; the default), octoprint, prusalink or bambu. See printers.py.
PRINTER_KIND = os.environ.get("PRINTS_PRINTER_KIND", "").strip().lower() or "moonraker"
PRINTER_KEY = os.environ.get("PRINTS_PRINTER_KEY", "").strip()          # API key (OctoPrint, PrusaLink) or access code (Bambu)
PRINTER_SERIAL = os.environ.get("PRINTS_PRINTER_SERIAL", "").strip()    # Bambu only
# Any address that gives one picture or an MJPEG stream (a webcam server, an ESP32 camera, a camera bridge).
# Empty: the printer's own camera, where the printer has one the site can read.
CAMERA_URL = os.environ.get("PRINTS_CAMERA_URL", "").strip()
PRINTER_NAME = os.environ.get("PRINTS_PRINTER_NAME", "").strip()[:40]
SLICER_DOC_URL = "https://spooldog.com/slicer/"


def _bed():
    """Build volume in mm from PRINTS_BED: "256x256x256", or one number for a cube. Default 270 mm."""
    try:
        v = [float(x) for x in os.environ.get("PRINTS_BED", "").lower().replace("×", "x").split("x") if x.strip()]
        v = v * 3 if len(v) == 1 else v
        if len(v) == 3 and all(20 <= x <= 5000 for x in v):
            return [round(x, 1) for x in v]
    except ValueError:
        pass
    return [270.0, 270.0, 270.0]


BED = _bed()
# Optional link shown on the Filaments page to where the filament list can be edited by hand (a file share, a cloud folder).
FILAMENTS_LINK = os.environ.get("PRINTS_FILAMENTS_LINK", "")
# The name in the page title, the side menu and on a phone's home screen.
SITE_NAME = (os.environ.get("PRINTS_SITE_NAME", "").strip() or "Spooldog")[:30]
FILER_ON = os.environ.get("PRINTS_FILER", "0") == "1"
# "0" turns Send to printer off even when the slicer helper could send (e.g. a test copy of the site).
SEND_ON = os.environ.get("PRINTS_SEND", "1") != "0"
SEND_DRY = os.environ.get("PRINTS_SEND", "1").strip().lower() == "dry"   # slice a Send, never upload: a test site

# Constants
MODEL_EXT = frozenset({".stl", ".3mf", ".obj", ".amf"})
CAD_EXT = frozenset({".step", ".stp"})  # listed like models and drawn by the browser; never meshed, queued or sent here
CAD_REFUSED = "Export it as 3MF or STL from your CAD program to print it."
GCODE_EXT = frozenset({".gcode"})     # sliced files: picture and facts from their comments, no viewer
IMAGE_EXT = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif"})
ARCH_EXT = frozenset({".zip", ".7z", ".rar", ".tar", ".tgz", ".tar.gz"})
JUNK = ("__macosx/", ".ds_store", "thumbs.db", "desktop.ini")
JUNK_RE = re.compile(r"^(card|large|medium|small|tiny|tinycard)_(preview|display|thumb)_", re.I)
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
AR_KEY_RE = re.compile(r"^[0-9a-f]{20}$")
QUEUE_ID_RE = re.compile(r"^[0-9a-f]{8}$")
COLL_ID_RE = re.compile(r"^[0-9a-z]{3,8}$")
EST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

MESH_VERSION = 6
TRASH = ".trash"
TRASH_DAYS = 30
STATUSES = ("queued", "sliced", "uploaded", "printed")

os.makedirs(os.path.join(CACHE, "thumbs"), exist_ok=True)
os.makedirs(os.path.join(CACHE, "mesh"), exist_ok=True)


def _demo_folders():
    """Build the demo library into <CACHE>/demo when missing or out of date; return its (root, data)."""
    import shutil
    import demo_library
    base = os.path.join(os.path.realpath(CACHE), "demo")
    marker = os.path.join(base, "version")
    try:
        with open(marker, encoding="utf-8") as f:
            have = f.read().strip()
    except OSError:
        have = None
    if have != str(demo_library.DEMO_VERSION):
        tmp = base + ".new"
        shutil.rmtree(tmp, ignore_errors=True)
        demo_library.build(tmp, final=base)
        with open(os.path.join(tmp, "version"), "w", encoding="utf-8") as f:
            f.write(str(demo_library.DEMO_VERSION))
        shutil.rmtree(base, ignore_errors=True)
        os.rename(tmp, base)
        log(f"demo library built in {base}")
    return os.path.realpath(os.path.join(base, "root")), os.path.join(base, "data")


def _resolve_data_dir():
    """Where queue, collections, and photos live: PRINTS_DATA (/data) if writable, else cache/data."""
    d = os.environ.get("PRINTS_DATA", "/data")
    try:
        os.makedirs(d, exist_ok=True)
        probe = os.path.join(d, f".w.{os.getpid()}")
        with open(probe, "w", encoding="utf-8"):
            pass
        os.remove(probe)
        return d
    except OSError:
        fallback = os.path.join(CACHE, "data")

        def saved(where):
            return any(os.path.exists(os.path.join(where, n)) for n in ("queue.json", "collections.json"))
        if saved(d) and not saved(fallback):    # an empty queue would look like everything saved is gone
            log(f"the data folder {d} can't be written: what is saved there is shown, and changes will fail")
            return d
        log(f"the data folder {d} can't be written; saving in {fallback}")
        os.makedirs(fallback, exist_ok=True)
        return fallback


if DEMO:
    ROOT, DATA = _demo_folders()
else:
    ROOT = os.path.realpath(os.environ.get("PRINTS_ROOT", "/models"))
    DATA = _resolve_data_dir()
PHOTO_DIR = os.path.join(DATA, "photos")


def ext_of(name):
    """Lower-case extension; '.tar.gz' counts as one."""
    if name.lower().endswith(".tar.gz"):
        return ".tar.gz"
    return os.path.splitext(name)[1].lower()


def same_version(stored, now):
    """Also true for a pack's version saved before it carried the change time."""
    return now == stored or bool(stored) and now.startswith(stored + "-")


def stem_of(path):
    base = path.rsplit("/", 1)[-1]
    return base[:-7] if base.lower().endswith(".tar.gz") else os.path.splitext(base)[0]


def is_junk(name):
    if odd_name(name):
        return True
    n = name.lower()
    base = n.rstrip("/").rsplit("/", 1)[-1]
    return JUNK[0] in n or base in JUNK or base.startswith("._") or base.startswith(".") or bool(JUNK_RE.match(base))


# Optional vendored/sibling modules
try:
    import arscene  # noqa: E402
except Exception as _e:  # pragma: no cover
    arscene = None
    log("arscene not available:", _e)

try:
    import catalog  # noqa: E402
except Exception as _e:  # pragma: no cover
    catalog = None
    log("catalog not available:", _e)

try:
    import estimate  # noqa: E402
except Exception as _e:  # pragma: no cover
    estimate = None
    log("estimate not available:", _e)

try:
    import filer  # noqa: E402
except Exception as _e:  # pragma: no cover
    filer = None
    log("filer not available:", _e)

try:
    import libarchive  # noqa: E402
except Exception as _e:  # pragma: no cover
    libarchive = None
    log("libarchive not available:", _e)


# Typed application exceptions
class AppError(Exception):
    status = 400
    code = "bad_request"

    def __init__(self, message, status=None, code=None):
        super().__init__(message)
        if status is not None:
            self.status = status
        if code is not None:
            self.code = code


class NotFound(AppError):
    status = 404
    code = "not_found"


class ValidationError(AppError):
    status = 400
    code = "validation_error"


class PayloadTooLarge(AppError):
    status = 413
    code = "payload_too_large"


class ModelTooBig(AppError):
    """A model that needs more memory than the site may give it; the site keeps running."""
    status = 413
    code = "model_too_large"


class Busy(AppError):
    status = 503
    code = "busy"


class ForbiddenError(AppError):
    status = 403
    code = "forbidden"


class RateLimitError(AppError):
    status = 429
    code = "rate_limited"
