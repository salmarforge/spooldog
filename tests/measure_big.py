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
import io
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

    def get_json(self, path, timeout=300):
        return json.loads(self.get(path, timeout)[1])

    def post(self, path, obj=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(obj or {}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()

    def call(self, path):
        t0 = time.perf_counter()
        _s, body = self.get(path)
        return (time.perf_counter() - t0) * 1000, len(body)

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


def endpoints(big_folder):
    return [
        ("home (root list)", "/api/list?path="),
        (f"big folder ({big_folder})", "/api/library/grid?path=" + urllib.parse.quote(big_folder)),
        ("flat library", "/api/library/grid?flat=1"),
        ("search one letter", "/api/search?q=a"),
        ("search three words", "/api/search?q=" + urllib.parse.quote(SEARCH3)),
        ("tags", "/api/tags"),
        ("collections", "/api/collections"),
        ("queue", "/api/queue"),
        ("history", "/api/queue/history"),
        ("dupes status", "/api/dupes"),
    ]


def server_env(tmp, port):
    return dict(os.environ,
                PRINTS_ROOT=os.path.join(tmp, "root"), PRINTS_DATA=os.path.join(tmp, "data"),
                PRINTS_CACHE=os.path.join(tmp, "cache"), PRINTS_PORT=str(port),
                PRINTS_PRINTER_URL="", PRINTS_ESTIMATE="/nonexistent", PRINTS_FILER="0",
                PRINTS_WARM="0", SPOOLDOG_DEMO="0", PYTHONPATH="lib")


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
        for name, path in eps:
            times = [site.call(path)[0] for _ in range(REPS)]
            idle[name] = (times, len(site.get(path)[1]))

        if site.post("/api/scan/rescan", {})[0] != 202:
            raise SystemExit("rescan did not answer 202")
        prev = st["last_done"]
        t2 = time.perf_counter()
        wait_for(site, lambda: site.scan()["last_done"] if site.scan()["last_done"] != prev else None,
                 "second index pass", 900)
        st2 = site.scan()
        wall2 = time.perf_counter() - t2
        h2 = site.health()

        site.post("/api/scan/rescan", {})
        prev3 = site.scan()["last_done"]
        seen, _ = wait_for(site, lambda: "scanning" if site.scan()["state"] == "scanning" else None,
                           "third index pass to start", 60, interval=0.02, soft=True)
        t3 = time.perf_counter()
        busy = {}
        for name, path in eps:
            busy[name] = [site.call(path)[0] for _ in range(REPS)]
        t_block = time.perf_counter() - t3
        finished_during = site.scan()["last_done"] != prev3
        wait_for(site, lambda: site.scan()["last_done"] if site.scan()["last_done"] != prev3 else None,
                 "third index pass to finish", 900)
        took3 = site.scan()["last_took_s"]

        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        logf.seek(0)
        entries = re.findall(r"index: (\d+) entries", logf.read())

        print(f"start until first page works: {t_first_page:.2f}s (warm pass off)")
        print(f"index pass 1: server took {st['last_took_s']:.1f}s (wall from start {wall1:.1f}s), "
              f"rss after {h1['rss_mb']} MB (peak {h1['peak_mb']} MB)")
        print(f"index pass 2 (rescan, no changes): server took {st2['last_took_s']:.1f}s "
              f"(wall {wall2:.1f}s incl. the settle), rss after {h2['rss_mb']} MB (peak {h2['peak_mb']} MB)")
        print(f"index pass 3 (rescan before the busy block): server took {took3:.1f}s; the block ran "
              f"{t_block:.1f}s; pass seen running before the block: {'yes' if seen else 'no'}; "
              f"pass finished during the block: {'yes' if finished_during else 'no'}")
        print(f"index lines in the server log: {len(entries)}" + (f", last: {entries[-1]} entries" if entries else ""))
        print()
        head = f"{'page':38} {'idle med':>9} {'idle worst':>10} {'busy med':>9} {'busy worst':>10} {'size':>8}"
        print(head)
        print("-" * len(head))
        for name, _path in eps:
            it, size = idle[name]
            bt = busy[name]
            print(f"{name:38} {med(it):8.1f}ms {max(it):9.1f}ms {med(bt):8.1f}ms "
                  f"{max(bt):9.1f}ms {size / 1024:7.1f}KB")
        print("\nfive slowest (idle median):")
        for name, _path in sorted(eps, key=lambda np_: -med(idle[np_[0]][0]))[:5]:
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

    t0 = time.time()
    library.build_index()
    print(f"  in-process index build: {time.time() - t0:.1f}s")
    snap = library.get_index()
    catalogs.live()
    big = stats["big_folder"]
    fns = [
        ("home (root list)", lambda: library.list_dir("", False)),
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
        pr = cProfile.Profile()
        pr.enable()
        for _ in range(PROF_REPS):
            fn()
        pr.disable()
        s = io.StringIO()
        pstats.Stats(pr, stream=s).sort_stats("tottime").print_stats(8)
        out, grab = [], False
        for ln in s.getvalue().splitlines():
            if "ncalls" in ln and "tottime" in ln:
                grab = True
                out.append(ln)
            elif grab:
                if not ln.strip():
                    break
                out.append(ln)
        print(f"\n  {name} (tottime per call = the total divided by {PROF_REPS}):")
        for ln in out:
            print("   " + ln)


if __name__ == "__main__":
    sys.exit(main())