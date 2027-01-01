"""The demo's look-only mode: SPOOLDOG_DEMO_READONLY=1 together with SPOOLDOG_DEMO=1.

One gate, run before any route: only the addresses below are open, and only for reading.
Everything else - every other POST, PUT, PATCH and DELETE, an upload before its body is read, and any
address that is not on this list - is answered with the same plain sentence. A route added later
is closed in the demo until somebody puts it here on purpose.

What could leave the server is off in this mode: Spoolman and the shared filament list answer
"off" in settings.py, the AI and the webhook test are write routes and never run here, and the
wish page's own port is not opened at all (server.py). A settings answer never carries a key:
public() keeps tokens and addresses to itself.
"""
import os
import posixpath
import re
import urllib.parse

from config import DEMO, DEMO_READONLY, PRINTER_URL, STATIC, ForbiddenError, log

MESSAGE = "This is the public demo: nothing is saved here."
CODE = "demo_readonly"

# Reading, by name. "/api/" and "/docs/" are not enough on their own: a new route behind either
# would be open in the demo without anyone deciding that.
READ = frozenset({
    "/mcp",                                                    # answers "use POST", and POST is closed
    "/release",                             # "is there a new version of the site": a reading, and nothing saved
    "/api/list", "/api/library/grid", "/api/canprint", "/api/similar", "/api/search", "/api/versions",
    "/api/catalogs", "/api/catalogs/one", "/api/catalogs/cards", "/api/catalogs/of",
    "/api/catalogs/suggest", "/api/catalogs/cover",
    "/api/tags", "/api/credits", "/api/description", "/api/hidden", "/api/history", "/api/catalog",
    "/api/recent", "/api/uploads", "/api/filing/learned", "/api/refs", "/api/bundle",
    "/api/scan", "/api/scan/issues", "/api/sources", "/api/dupes",
    "/api/ai",                          # its status only; asking it needs a POST
    "/api/filament-list",               # answers "off" in this mode (settings.filament_list)
    "/api/filaments", "/api/filaments/prints", "/api/filaments/match", "/api/gcode", "/api/spool-label",
    "/api/settings", "/api/firstrun", "/api/health", "/api/proposals", "/api/presets",
    "/api/wishes", "/api/queue", "/api/queue/history", "/api/queue/history.csv", "/api/queue/history.pdf",
    "/api/collections", "/api/move/targets",
    "/api/printer", "/api/printer/history", "/api/printer/cam", "/api/care",
    "/api/ar", "/api/estimate", "/api/check", "/api/plates", "/api/plates/picture",
    "/api/nameplate/mesh", "/api/nameplate/printers", "/api/nameplate/icons", "/api/nameplate/fonts", "/api/nameplate/draft",
    "/api/nameplate/fontfile", "/api/nameplate/glyphs", "/api/nameplate/qr", "/api/nameplate/stl",
    "/api/timelapse", "/api/backup", "/api/backup/file", "/api/files.csv", "/api/notify",
    "/thumb", "/mesh", "/raw",
})

READ_RE = tuple(re.compile(rx) for rx in (
    r"^/api/queue/[0-9a-f]{8}/again$",
    r"^/api/queue/lists/[0-9a-z]{4,8}\.csv$",
    r"^/api/queue/lists/[0-9a-z]{4,8}\.pdf$",
    r"^/api/printer/heads/[1-9][0-9]?/spools$",
    r"^/api/timelapse/[0-9a-f]{8}$",
    r"^/api/timelapse/[0-9a-f]{8}/file$",
    r"^/ar/[0-9a-f]{20}\.(usdz|glb)$",
    r"^/photo/[0-9a-f]{8}-[0-9a-f]{6}\.jpg$",
    r"^/timelapse/[0-9a-f]{8}/[0-9]{1,12}\.jpg$",
))


# Asked with a POST because of its size, and only answers: the outlines of a visitor's own logo, kept nowhere.
READ_POST = frozenset({"/api/nameplate/icon"})


def _inside_static(path):
    """GET of a file of the site itself (its page, its scripts, its pictures): reading."""
    p = posixpath.normpath(urllib.parse.unquote(path if path not in ("", "/") else "/index.html")).lstrip("/")
    full = os.path.realpath(os.path.join(STATIC, p))
    return full.startswith(STATIC + os.sep) and os.path.isfile(full)


def _inside_guide(path):
    """GET of a page or a picture of the guide (the same folders and rules as server.docs)."""
    p = posixpath.normpath(urllib.parse.unquote(path[len("/docs/"):])).lstrip("/")
    app_dir = os.path.dirname(STATIC)
    for base in (os.path.join(app_dir, "docs"), os.path.join(app_dir, "..", "docs")):
        base = os.path.realpath(base)
        full = os.path.realpath(os.path.join(base, p))
        if full.startswith(base + os.sep) and os.path.isfile(full):
            return True
    return False


def reading(method, path):
    if method == "POST" and path in READ_POST:
        return True
    if method not in ("GET", "HEAD"):
        return False
    if path in READ or any(rx.match(path) for rx in READ_RE):
        return True
    return _inside_static(path) or (path.startswith("/docs/") and _inside_guide(path))


def check(method, path):
    """The one place: every request this mode does not open for reading is refused here."""
    if DEMO_READONLY and not reading(method, path):
        raise ForbiddenError(MESSAGE, code=CODE)


if DEMO_READONLY:
    log("the demo is look-only (SPOOLDOG_DEMO_READONLY): nothing a visitor does is saved")
    if PRINTER_URL:
        log("a demo the public can open should be set with no printer: the printer's own status pages are open here")
elif DEMO is False and os.environ.get("SPOOLDOG_DEMO_READONLY", "").strip():
    log("SPOOLDOG_DEMO_READONLY only works with the demo library (SPOOLDOG_DEMO=1), so it is not used")
