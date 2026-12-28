"""The page's own files, served so a browser keeps them: every script and style is asked for by an address that
carries a hash of its content, written into the page as it goes out (no build step: the files stay as they are)."""
import hashlib
import html
import json
import mimetypes
import os
import posixpath
import re
import urllib.parse

from config import SITE_NAME, STATIC, NotFound

KEEP = "public, max-age=31536000, immutable"
_ENTRY = "/app.js"
_VIEWER = "/js/viewer/main.js"      # loaded when the first model opens, see js/viewer.js
_IMPORT = re.compile(r"""^(?:import|export)\b(?:[^'";]*?\bfrom)?\s*['"]([^'"]+)['"]""", re.M)
_hashes = {}        # path -> ((mtime_ns, size), hash)


def _digest(data):
    return hashlib.sha256(data).hexdigest()[:12]


def _hash(full):
    st = os.stat(full)
    stamp = (st.st_mtime_ns, st.st_size)
    hit = _hashes.get(full)
    if not hit or hit[0] != stamp:
        with open(full, "rb") as f:
            hit = _hashes[full] = (stamp, _digest(f.read()))
    return hit[1]


def _versions():
    """Address -> versioned address, for every script and style of the site."""
    out = {}
    for root, dirs, files in os.walk(STATIC):
        # the wish page has its own port; meshstep is read by a worker, which the page's import map does not reach
        dirs[:] = sorted(d for d in dirs if d not in ("wish", "meshstep"))
        for name in sorted(files):
            if name.endswith((".js", ".css")):
                full = os.path.join(root, name)
                url = "/" + os.path.relpath(full, STATIC).replace(os.sep, "/")
                out[url] = url + "?v=" + _hash(full)
    return out


def release():
    """One short name for what the page is made of; it changes when any of it does."""
    parts = list(_versions().values())
    parts += [_hash(os.path.join(STATIC, n)) for n in ("index.html", "manifest.webmanifest")]
    return _digest("\n".join(parts).encode())


def _imports(url, seen):
    """The modules this one needs before it can run, itself first."""
    if url in seen:
        return seen
    seen.append(url)
    with open(os.path.join(STATIC, url[1:]), encoding="utf-8") as f:
        source = f.read()
    for spec in _IMPORT.findall(source):
        if spec == "three":
            spec = "/vendor/three.module.js"
        elif spec.startswith("."):
            spec = posixpath.normpath(posixpath.join(posixpath.dirname(url), spec))
        if spec.startswith("/") and os.path.isfile(os.path.join(STATIC, spec[1:])):
            _imports(spec, seen)
    return seen


def _page(body):
    urls = _versions()
    text = body.decode("utf-8")
    text = re.sub(r'((?:href|src)=")(/[^"?#]+\.(?:js|css))"', lambda m: m.group(1) + urls.get(m.group(2), m.group(2)) + '"',
                  text)
    imports = dict(urls, three=urls["/vendor/three.module.js"])
    first = _imports(_ENTRY, [])
    later = [urls[u] for u in _imports(_VIEWER, []) if u not in first]
    # preloaded, so a slow line fetches the modules side by side and not one level of imports after another
    head = ('<script type="importmap">%s</script>\n' % json.dumps({"imports": imports}, separators=(",", ":"))
            + "".join('<link rel="modulepreload" href="%s">\n' % urls[u] for u in first)
            + '<meta name="app-release" content="%s">\n' % release()
            + '<script type="application/json" id="viewerModules">%s</script>' % json.dumps(later))
    return re.sub(r'<script type="importmap">.*?</script>', lambda m: head, text, count=1, flags=re.S).encode()


def serve(h, path, query):
    """A file of the page for this request; an address the site does not know gets the page itself."""
    if path == "/release":      # asked by a page left open
        return h.send_bytes(release().encode(), "text/plain; charset=utf-8", "no-store")
    if path == "/api" or path.startswith("/api/"):
        raise NotFound(path)
    if path in ("", "/"):
        path = "/index.html"
    p = posixpath.normpath(urllib.parse.unquote(path)).lstrip("/")
    full = os.path.realpath(os.path.join(STATIC, p))
    if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
        full = os.path.join(STATIC, "index.html")
    with open(full, "rb") as f:
        body = f.read()
    if full.endswith("index.html") and os.path.dirname(full) == STATIC:
        body = _page(body)
    if full.endswith(("index.html", ".webmanifest")):      # the install's own name for the site
        name = json.dumps(SITE_NAME, ensure_ascii=False)[1:-1] if full.endswith(".webmanifest") else html.escape(SITE_NAME)
        body = body.replace(b"{{site}}", name.encode())
    ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
    if full.endswith(".js"):
        ctype = "text/javascript"
    tag = _digest(body)
    asked = urllib.parse.parse_qs(query).get("v", [""])[0]
    # only the content an address names is kept for good: an older page asking for an older one is asked again
    cache = KEEP if asked == tag else "no-cache"
    extra = {"ETag": '"%s"' % tag}
    if h.headers.get("If-None-Match") == extra["ETag"]:
        return h.send_bytes(b"", ctype, cache, status=304, extra=extra)
    return h.send_bytes(body, ctype, cache, extra=extra)
