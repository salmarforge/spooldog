#!/usr/bin/env python3
"""Measure the site on a big made-up library: start-up, the index passes, and the main pages' calls.

Builds the library with make_big_library.py in a temp folder, starts the app on it (warm pass off, no
printer), and prints one table: the median and worst of 10 calls per page, first while the site sits
idle and then while an index pass runs. Then a cProfile section: where each page's time goes. The temp
folder is removed afterwards (--keep leaves it). Not part of the normal test run; run one size at a
time under the heavy lock:

    python3 tests/measure_big.py --files 5000|20000 [--keep] [--no-profile] [--port N]
"""
import argparse
import cProfile
import gzip
import json
import os
import pstats
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(os.path.dirname(HERE), "app")
sys.path.insert(0, HERE)
import make_big_library as maker

REPS = 10            # calls per page in each block
CYCLES = 60          # most rescans spent on collecting the busy calls
PROF_REPS = 5        # calls per page under cProfile
SEARCH3 = "gear bracket stand"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def med(xs):
    ys = sorted(xs)
    n = len(ys)
    return ys[n // 2] if n % 2 else (ys[n // 2 - 1] + ys[n // 2]) / 2


class Site:
    def __init__(self, base):
        self.base = base

    def get(self, path, timeout=300):
        with urllib.request.urlopen(self.base + path, timeout=timeout) as r:
            return r.status, r.read()

    def fetch(self, path):
        """As a browser asks, gzip accepted: (bytes sent, bytes unpacked)."""
        req = urllib.request.Request(self.base + path, headers={"Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req, timeout=300) as r:
            body = r.read()
            packed = r.headers.get("Content-Encoding") == "gzip"
        return len(body), len(gzip.decompress(body)) if packed else len(body)

    def get_json(self, path, timeout=300):
        return json.loads(self.get(path, timeout)[1])

    def post(self, path, obj=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(obj or {}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()

    def call(self, paths):
        """One page: its calls one after another; (ms, bytes sent, bytes unpacked)."""
        t0 = time.perf_counter()
        sizes = [self.fetch(p) for p in paths]
        ms = (time.perf_counter() - t0) * 1000
        return ms, sum(x[0] for x in sizes), sum(x[1] for x in sizes)

    def scan(self):
        return self.get_json("/api/scan")

    def health(self):
        return self.get_json("/api/health")


def wait_for(site, fn, what, timeout, interval=0.1, soft=False):
    """Poll fn until it returns something that is not None; returns (value, seconds waited).
    soft=True returns (None, waited) instead of giving up."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            v = fn()
        except (urllib.error.URLError, ConnectionError, OSError):
            v = None
        if v is not None:
            return v, time.time() - t0
        time.sleep(interval)
    if soft:
        return None, time.time() - t0
    raise SystemExit(f"{what}: nothing after {timeout:.0f}s; last scan: {site.scan()}")


# what the page asks for when Home opens
HOME = ["/api/settings", "/api/sources", "/api/firstrun", "/api/list?path=", "/api/catalogs/cards", "/api/tags",
        "/api/collections", "/api/queue", "/api/recent", "/api/filaments", "/api/uploads", "/api/proposals",
        "/api/hidden", "/api/credits"]


def endpoints(big_folder):
    return [
        ("home (all its calls)", HOME),
        (f"big folder ({big_folder})", ["/api/library/grid?path=" + urllib.parse.quote(big_folder)]),
        ("big folder, whole listing", ["/api/list?path=" + urllib.parse.quote(big_folder)]),
        ("flat library", ["/api/library/grid?flat=1"]),
        ("search one letter", ["/api/search?q=a"]),
        ("search three words", ["/api/search?q=" + urllib.parse.quote(SEARCH3)]),
        ("tags", ["/api/tags"]),
        ("collections", ["/api/collections"]),
        ("queue", ["/api/queue"]),
        ("history", ["/api/queue/history"]),
        ("dupes status", ["/api/dupes"]),
    ]


def busy_block(site, eps):
    """Rescan again and again and call the pages in turn while each pass runs, until each has REPS calls."""
    busy = {name: [] for name, _p in eps}
    took, turn, cycles = [], 0, 0
    while cycles < CYCLES and min(len(v) for v in busy.values()) < REPS:
        before = site.scan()["last_done"]
        site.post("/api/scan/rescan", {})
        wait_for(site, lambda: True if (st := site.scan())["state"] == "scanning" or st["last_done"] != before
                 else None, "index pass to start", 60, interval=0.01)
        while site.scan()["state"] == "scanning":
            name, paths = eps[turn % len(eps)]
            turn += 1
            if len(busy[name]) < REPS:
                busy[name].append(site.call(paths)[0])
        wait_for(site, lambda: True if site.scan()["last_done"] != before else None, "index pass to finish", 900)
        took.append(site.scan()["last_took_s"])
        cycles += 1
    return busy, took, cycles


def stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()


def server_env(tmp, port):
    return dict(os.environ,
                PRINTS_ROOT=os.path.join(tmp, "root"), PRINTS_DATA=os.path.join(tmp, "data"),
                PRINTS_CACHE=os.path.join(tmp, "cache"), PRINTS_PORT=str(port),
                PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent", PRINTS_FILER="0",
                PRINTS_WARM="0", PRINTS_WISH_PORT="0", SPOOLDOG_DEMO="0", PYTHONPATH="lib")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--files", type=int, choices=(5000, 20000), required=True)
    ap.add_argument("--keep", action="store_true", help="leave the temp folder behind")
    ap.add_argument("--no-profile", action="store_true", help="skip the cProfile section")
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="spooldog-big-")
    logf = open(os.path.join(tmp, "server.log"), "w+")
    proc = None
    try:
        t0 = time.time()
        stats = maker.build(tmp, a.files)
        print(f"library: {stats['files']} model files ({stats['on_disk']} on disk, "
              f"{stats['pack_files']} in packs), {stats['folders']} folders, "
              f"{stats['bytes'] / 1e6:.1f} MB, built in {time.time() - t0:.1f}s")

        port = a.port or free_port()
        t_start = time.perf_counter()
        proc = subprocess.Popen([sys.executable, "-s", "server.py"], cwd=APP,
                                env=server_env(tmp, port), stdout=logf, stderr=subprocess.STDOUT)
        site = Site(f"http://127.0.0.1:{port}")
        wait_for(site, lambda: True if site.get("/")[0] == 200 else None, "first page", 120)
        t_first_page = time.perf_counter() - t_start

        wait_for(site, lambda: site.scan()["last_took_s"]
                 if site.scan()["state"] != "scanning" and site.scan()["last_took_s"] is not None
                 else None, "first index pass", 900)
        st = site.scan()
        h1 = site.health()
        wall1 = time.perf_counter() - t_start

        eps = endpoints(stats["big_folder"])
        idle = {}
        for name, paths in eps:
            calls = [site.call(paths) for _ in range(REPS)]
            idle[name] = ([c[0] for c in calls], calls[-1][1], calls[-1][2])

        if site.post("/api/scan/rescan", {})[0] != 202:
            raise SystemExit("rescan did not answer 202")
        prev = st["last_done"]
        t2 = time.perf_counter()
        wait_for(site, lambda: site.scan()["last_done"] if site.scan()["last_done"] != prev else None,
                 "second index pass", 900)
        st2 = site.scan()
        wall2 = time.perf_counter() - t2
        h2 = site.health()

        busy, took3, cycles = busy_block(site, eps)
        stop(proc)
        logf.seek(0)
        entries = re.findall(r"index: (\d+) entries", logf.read())

        t3 = time.perf_counter()
        proc = subprocess.Popen([sys.executable, "-s", "server.py"], cwd=APP,
                                env=server_env(tmp, port), stdout=logf, stderr=subprocess.STDOUT)
        wait_for(site, lambda: None if site.get_json("/api/firstrun").get("indexing") else True,
                 "library after a restart", 900, interval=0.02)
        t_again = time.perf_counter() - t3
        first_home = site.call(HOME)[0]
        wait_for(site, lambda: site.scan()["last_done"], "index pass after a restart", 900)
        took4, h4 = site.scan()["last_took_s"], site.health()
        stop(proc)

        print(f"start until first page works: {t_first_page:.2f}s (warm pass off)")
        print(f"index pass 1: server took {st['last_took_s']:.1f}s (wall from start {wall1:.1f}s), "
              f"rss after {h1['rss_mb']} MB (peak {h1['peak_mb']} MB)")
        print(f"index pass 2 (rescan, no changes): server took {st2['last_took_s']:.1f}s "
              f"(wall {wall2:.1f}s incl. the settle), rss after {h2['rss_mb']} MB (peak {h2['peak_mb']} MB)")
        print(f"restart: library there after {t_again:.2f}s, first Home {first_home:.0f}ms, "
              f"its index pass took {took4:.1f}s, rss after {h4['rss_mb']} MB (peak {h4['peak_mb']} MB)")
        print(f"busy calls: {cycles} more rescans, those passes took {min(took3):.1f}-{max(took3):.1f}s; "
              "a call counts when a pass was running as it started")
        print(f"index lines in the server log: {len(entries)}" + (f", last: {entries[-1]} entries" if entries else ""))
        print()
        head = (f"{'page':38} {'idle med':>9} {'idle worst':>10} {'busy med':>9} {'busy worst':>10} "
                f"{'busy n':>6} {'size':>9} {'gzipped':>8}")
        print(head)
        print("-" * len(head))
        for name, _paths in eps:
            it, sent, size = idle[name]
            bt = busy[name]
            b_med, b_max = (f"{med(bt):.1f}ms", f"{max(bt):.1f}ms") if bt else ("-", "-")
            print(f"{name:38} {med(it):7.1f}ms {max(it):8.1f}ms {b_med:>9} {b_max:>10} {len(bt):6} "
                  f"{size / 1024:7.1f}KB {sent / 1024:6.1f}KB")
        print("\nfive slowest (idle median):")
        for name, _paths in sorted(eps, key=lambda np_: -med(idle[np_[0]][0]))[:5]:
            print(f"  {name:38} {med(idle[name][0]):8.1f}ms")

        if not a.no_profile:
            profile_phase(tmp, stats)
        if a.keep:
            print(f"\nleft the library at {tmp}")
        return 0
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
        logf.close()
        if not a.keep:
            shutil.rmtree(tmp, ignore_errors=True)


def profile_phase(tmp, stats):
    """Where each page's time goes, in this process on the same library (the server is stopped by now)."""
    os.environ.update(server_env(tmp, 0))
    print("\ncProfile (5 calls per page, in-process on the same library):")
    sys.path[:0] = [APP, os.path.join(APP, "lib")]
    import library
    import catalogs
    import tags
    import queue_service
    import dupesjob
    from store import COLL_STORE

    print("\n  index pass, first then again:")
    for label in ("first index pass", "second index pass"):
        profiled(label, library.build_index, 1)
    snap = library.get_index()
    catalogs.live()
    big = stats["big_folder"]
    fns = [
        ("home: list", lambda: library.list_dir("", False)),
        ("home: recent", library.recent),
        (f"big folder ({big})",
         lambda: library.grid(big, False, "name", "any", [], "", [], "", False, 0, 120,
                              queue_service.printed_by_path())),
        ("flat library",
         lambda: library.grid("", True, "name", "any", [], "", [], "", False, 0, 120,
                              queue_service.printed_by_path())),
        ("search one letter", lambda: catalogs.search("a", False, "")),
        ("search three words", lambda: catalogs.search(SEARCH3, False, "")),
        ("tags", lambda: (tags.overlay(snap), tags.orphaned()["tags"])),
        ("collections", lambda: tags.mark_collections(queue_service.c_view(COLL_STORE.load(), False), False)),
        ("queue", queue_service.q_list),
        ("history", lambda: queue_service.q_history("", "")),
        ("dupes status", dupesjob.status),
    ]
    for name, fn in fns:
        fn()
        profiled(name, fn, PROF_REPS)


def profiled(name, fn, reps):
    """Print the time per call, the three functions with the most own time, and who asked for the deep copies."""
    pr = cProfile.Profile()
    pr.enable()
    for _ in range(reps):
        fn()
    pr.disable()
    st = pstats.Stats(pr)

    def label(f):
        return f"{os.path.basename(f[0])}:{f[2]}" if f[0] != "~" else f[2]

    print(f"\n  {name}: {st.total_tt / reps * 1000:.1f}ms per call under the profiler")
    for f, v in sorted(st.stats.items(), key=lambda kv: -kv[1][2])[:3]:
        print(f"     own time {v[2] / reps * 1000:7.1f}ms  {label(f)}")
    callers = {}
    for f, v in st.stats.items():
        if f[2] == "deepcopy" and f[0].endswith("copy.py"):
            for c, cv in v[4].items():
                if not c[0].endswith("copy.py"):
                    callers[label(c)] = callers.get(label(c), 0) + cv[3]
    for c, t in sorted(callers.items(), key=lambda kv: -kv[1])[:3]:
        if t / reps >= 0.001:
            print(f"     deepcopy {t / reps * 1000:7.1f}ms  asked for by {c}")


if __name__ == "__main__":
    sys.exit(main())