"""One preview job (viewer mesh, thumbnail, AR scene) in a process of its own, held to a memory limit, so a model
too big for it ends this helper and not the site. Reads a JSON request on stdin, writes its result to the cache
like the site would, and answers one JSON line on stdout. Started by media.run_child()."""
import json
import os
import resource
import sys


def main():
    req = json.loads(sys.stdin.buffer.read())
    out = sys.stdout
    sys.stdout = sys.stderr     # the site's log lines go to its log, stdout carries only the answer
    try:        # if the container runs short anyway, the kernel ends this helper before the site
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass
    import config
    import media
    import meshio
    lim = int(req["mem_mb"]) * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (lim, lim))
    try:
        res = dict(media.child_job(req), ok=True)
    except MemoryError:
        res = {"refused": "out of memory"}
    except meshio.MeshTooLarge as e:
        res = {"error": str(e), "kind": "too_large"}
    except meshio.MeshError as e:
        res = {"error": str(e), "kind": "mesh"}
    except config.AppError as e:
        res = {"error": str(e), "kind": "app", "status": e.status, "code": e.code}
    except Exception as e:
        res = {"error": repr(e)[:300], "kind": "other"}
    res["peak_mb"] = config.mem_mb()[1]
    out.write(json.dumps(res))
    out.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
