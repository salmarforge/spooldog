"""The wish page's own address: a second port that knows these few routes and nothing else of the site.

It shares no routing with the main handler on purpose: a route added to the site is not reachable from here.
"""
import os
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import wishes
from config import (ForbiddenError, NotFound, PHOTO_DIR, SITE_NAME, STATIC, ValidationError, WISH_PORT, log)

_FILES = {"/": ("wish/index.html", "text/html; charset=utf-8"), "/wish.js": ("wish/wish.js", "text/javascript"),
          "/wish.css": ("wish/wish.css", "text/css"), "/favicon.ico": ("favicon.ico", "image/x-icon"),
          "/icon-180.png": ("icon-180.png", "image/png")}
_CSP = {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
                                   "base-uri 'none'; form-action 'none'"}
_OFF = b"<!doctype html><meta name=viewport content='width=device-width'><p>The wish page is switched off.</p>"


def make_handler(site, limiter, thumb):
    """site: the main Handler, for its plain response helpers; thumb(handler, path, version) sends a picture."""

    class WishHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "prints"
        timeout = 60
        log_message = site.log_message
        guarded = site.guarded
        send_bytes = site.send_bytes
        send_json = site.send_json
        send_file = site.send_file
        body_json = site.body_json
        _content_length = site._content_length
        _read_exact = site._read_exact
        _write_common_headers = site._write_common_headers
        _close_if_body = site._close_if_body

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(u.query)
            q = lambda k: qs.get(k, [""])[0]  # noqa: E731

            def go():
                if not wishes.is_on():
                    return self.send_bytes(_OFF, "text/html; charset=utf-8", status=404)
                if u.path in _FILES:
                    name, ctype = _FILES[u.path]
                    with open(os.path.join(STATIC, name), "rb") as f:
                        body = f.read()
                    if ctype.startswith("text/html"):
                        body = body.replace(b"{{site}}", SITE_NAME.replace("&", "&amp;").replace("<", "&lt;").encode())
                    return self.send_bytes(body, ctype, extra=_CSP)
                if u.path == "/api/models":
                    offset = q("offset")
                    return self.send_json(wishes.models(q("q")[:100], int(offset) if offset.isdecimal() else 0))
                if u.path == "/api/wishes":
                    rows = wishes.listing()
                    return self.send_json({"wishes": [{k: v for k, v in w.items() if k != "photo"}
                                                      | {"photo": bool(w["photo"])} for w in rows],
                                           "colours": wishes.colours()})
                if u.path == "/thumb":
                    found = wishes.shown()
                    if q("path") not in found:
                        raise NotFound(u.path)
                    return thumb(self, q("path"), q("v"))
                if u.path == "/photo":
                    w = next((w for w in wishes.listing() if w["id"] == q("id") and w["photo"]), None)
                    if not w or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{6}\.jpg", w["photo"]):
                        raise NotFound(u.path)
                    return self.send_file(os.path.join(PHOTO_DIR, w["photo"]), "image/jpeg", {})
                raise NotFound(u.path)

            return self.guarded(go)

        do_HEAD = do_GET

        def do_POST(self):
            def go():
                if not wishes.is_on() or self.path != "/api/wishes":
                    return self._refuse()
                origin = self.headers.get("Origin")
                if ((origin and urllib.parse.urlsplit(origin).netloc != (self.headers.get("Host") or ""))
                        or not (self.headers.get("Content-Type") or "").startswith("application/json")):
                    raise ForbiddenError("A wish is made on the wish page itself.", code="bad_origin")
                limiter.check(self.client_address[0])       # not X-Forwarded-For: a caller writes that itself
                if self.headers.get("Transfer-Encoding"):
                    raise ValidationError("Send the wish with a length.")
                wishes.add(self.body_json())
                return self.send_json({"ok": True})

            return self.guarded(go)

        def _refuse(self):
            self.close_connection = True
            return self.send_json({"error": "Nothing can be changed from the wish page except adding a wish.",
                                   "code": "wish_page_only"}, 403)

        def do_PUT(self):
            return self.guarded(self._refuse)

        do_PATCH = do_DELETE = do_PUT

    return WishHandler


def start(handler):
    """Listen on the wish port beside the site; a port that is taken is logged and the site runs on without it."""
    if not WISH_PORT:
        return None
    try:
        srv = ThreadingHTTPServer(("0.0.0.0", WISH_PORT), handler)
    except OSError as e:
        log(f"wish page: port {WISH_PORT} is not free ({e})")
        return None
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"wish page on :{WISH_PORT} (switched on in Setup)")
    return srv
