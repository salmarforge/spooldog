"""Centralized configuration, structured logging, and typed application errors."""
import logging
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
_LIB = os.path.join(HERE, "lib")
if _LIB not in sys.path:
    sys.path.insert(1, _LIB)
os.environ.setdefault("LIBARCHIVE", os.path.join(_LIB, "native", "libarchive.so.13"))

# Structured logger (concise timestamped lines matching container log format)
logging.basicConfig(
    level=os.environ.get("PRINTS_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
    stream=sys.stdout,
)
logger = logging.getLogger("prints")


def log(*args):
    logger.info(" ".join(str(a) for a in args))


# Paths & limits
CACHE = os.environ.get("PRINTS_CACHE", "/cache")
# Demo mode: a made-up library built in the cache; the real PRINTS_ROOT and PRINTS_DATA are never read or written.
DEMO = os.environ.get("SPOOLDOG_DEMO", "").strip().lower() in ("1", "true", "yes")
STATIC = os.path.realpath(os.path.join(HERE, "static"))
PORT = int(os.environ.get("PRINTS_PORT", "8080"))
MAX_FACES = int(os.environ.get("PRINTS_MAX_FACES", "1500000"))
AR_FACES = int(os.environ.get("PRINTS_AR_FACES", "250000"))
AR_SCENE_FACES = int(os.environ.get("PRINTS_AR_SCENE_FACES", "400000"))
MAX_MODEL_BYTES = int(os.environ.get("PRINTS_MAX_MODEL_MB", "400")) * 1024 * 1024
MAX_PHOTO_BYTES = 25 * 1024 * 1024
MAX_JSON_BYTES = 65536
MESH_CACHE_MB = int(os.environ.get("PRINTS_MESH_CACHE_MB", "4000"))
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
# Optional network slicer for estimates (e.g. http://slicer.lan:6868 for PancakeSlicer). Empty: folder helper only.
SLICER_URL = os.environ.get("PRINTS_SLICER_URL", "").strip().rstrip("/")
SLICER_KIND = os.environ.get("PRINTS_SLICER_KIND", "").strip().lower() or "pancakeslicer"
SLICER_TOKEN = os.environ.get("PRINTS_SLICER_TOKEN", "").strip()
SLICER_PRINTER = os.environ.get("PRINTS_SLICER_PRINTER", "").strip()
SLICER_PROCESS = os.environ.get("PRINTS_SLICER_PROCESS", "").strip()
SLICER_PROCESS_MINIS = os.environ.get("PRINTS_SLICER_PROCESS_MINIS", "").strip()
SLICER_FILAMENT = os.environ.get("PRINTS_SLICER_FILAMENT", "").strip()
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

# Constants
MODEL_EXT = frozenset({".stl", ".3mf", ".obj", ".amf"})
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

MESH_VERSION = 4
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
        demo_library.build(tmp)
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
        d = os.path.join(CACHE, "data")
        os.makedirs(d, exist_ok=True)
        return d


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


def stem_of(path):
    base = path.rsplit("/", 1)[-1]
    return base[:-7] if base.lower().endswith(".tar.gz") else os.path.splitext(base)[0]


def is_junk(name):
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


class ForbiddenError(AppError):
    status = 403
    code = "forbidden"


class RateLimitError(AppError):
    status = 429
    code = "rate_limited"
