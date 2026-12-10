#!/usr/bin/env python3
"""prints-ask: the worker behind the site's "Ask Claude" button. Runs on a machine that has Claude Code.

Every 20 s it reads the queue (this also tells the site the helper is alive). An item whose ask.state is
"waiting" gets one headless Claude Code run in the working folder, with file and shell tools only (no connectors).
That run prepares the print and writes the result back to the queue item; it never starts a print.
One job at a time. Log: ask/ask.log; each run's output in ask/runs/.

The site only listens to a helper that holds an agent's token: add the agent on the site's Setup page, tick
"Pick up requests from the Ask button", and save the token it shows in a file only this machine can read.

Settings (environment): SPOOLDOG_AGENT_TOKEN_FILE (the file with the agent's token), SPOOLDOG_ASK_CWD (folder the
run starts in), SPOOLDOG_ASK_PROMPT (instructions file), SPOOLDOG_LIBRARY (the print library as this machine sees
it), SPOOLDOG_CLAUDE (path of the claude binary).

SECURITY: the run may execute any shell command as this user without asking (bypassPermissions), and its
instructions include text from the site (request, notes, file names, photos), which has no sign-in. Treat that
text as untrusted: run this worker as an unprivileged user in its own container or VM, without SSH keys or
other credentials it does not need. See the README's Security section.
"""
import fcntl, json, os, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
try:        # this install's settings: local/ask.env, KEY=VALUE lines (see ask/ask.env.example)
    for _l in open(os.path.join(HERE, "..", "local", "ask.env")):
        if "=" in _l and not _l.lstrip().startswith("#"):
            _k, _v = _l.strip().split("=", 1)
            os.environ.setdefault(_k.strip(), os.path.expanduser(_v.strip()))
except OSError:
    pass
QAPI = os.path.join(HERE, "qapi")
VAULT = os.path.expanduser(os.environ.get("SPOOLDOG_ASK_CWD", "~"))
LIBRARY = os.environ.get("SPOOLDOG_LIBRARY", "").rstrip("/")
RUNS = os.path.join(HERE, "runs")
TIMEOUT = 45 * 60
CLAUDE = os.path.expanduser(os.environ.get("SPOOLDOG_CLAUDE", "~/.local/bin/claude"))


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def api(method, path, body=None):
    p = subprocess.run([QAPI, method, path, json.dumps(body) if body is not None else ""], capture_output=True, text=True, timeout=90)
    if p.returncode != 0:
        raise RuntimeError((p.stdout or p.stderr)[:300])
    return json.loads(p.stdout)


# The instructions for a run are specific to one install (its paths, its notes, its house rules), so they are
# not in the repo: local/ask-prompt.md, a str.format template with {item}, {text}, {refs} and {id}.
# See ask/prompt.example.md.
PROMPT_FILE = os.environ.get("SPOOLDOG_ASK_PROMPT", os.path.join(HERE, "..", "local", "ask-prompt.md"))


def fail(qid, msg):
    """Say on the item that the run failed; the site may be restarting, so try for a few minutes."""
    for _ in range(12):
        try:
            api("POST", f"/api/queue/{qid}", {"ask": {"state": "failed", "msg": msg}})
            return
        except Exception:
            time.sleep(20)


def run(item):
    qid = item["id"]
    got = api("POST", f"/api/queue/{qid}", {"ask": {"state": "working"}})
    if ((got or {}).get("ask") or {}).get("state") != "working":      # cancelled in the meantime
        log(qid, "not started: the request was withdrawn")
        return
    try:
        _run(item)
    except Exception as e:          # never leave the item on "working"
        log(qid, "run broke:", repr(e)[:300])
        fail(qid, "the helper hit a problem before it finished; ask again")


def _run(item):
    qid = item["id"]
    text = (item.get("ask") or {}).get("text") or item.get("note") or ""
    os.makedirs(RUNS, exist_ok=True)
    out = os.path.join(RUNS, f"{time.strftime('%Y%m%d-%H%M%S')}-{qid}.txt")
    slim = {k: item.get(k) for k in ("id", "path", "title", "scale", "copies", "colours", "note", "size", "status", "gcode", "info")}
    refs = ""
    try:
        from urllib.parse import quote
        r = api("GET", "/api/refs?path=" + quote(item["path"]))
        if r.get("items"):
            refs = ("\nReference photos attached to this project (how it should look: box art, painted examples). Look at each\n"
                    "with the Read tool before choosing colours or details, and keep the project in this same folder:\n"
                    + "\n".join("  " + (LIBRARY + "/" if LIBRARY else "") + x["path"] for x in r["items"]) + "\n")
    except Exception as e:
        log(qid, "references not read:", repr(e)[:120])
    prompt = open(PROMPT_FILE, encoding="utf-8").read().format(item=json.dumps(slim, ensure_ascii=False, indent=1), text=text[:2000], id=qid, refs=refs)
    try:
        if os.path.isdir(os.path.join(VAULT, ".git")):      # notes kept in git: start from the latest
            subprocess.run(["git", "pull", "-q", "--rebase", "--autostash"], cwd=VAULT, capture_output=True, timeout=120)
    except Exception as e:
        log(qid, "vault not refreshed:", repr(e)[:120])
    log(qid, "start:", text[:120].replace("\n", " "))
    cmd = [CLAUDE, "-p", prompt, "--tools", "Bash,Read,Write,Edit,Glob,Grep", "--strict-mcp-config",
           "--permission-mode", "bypassPermissions", "--model", "opus", "--output-format", "text"]
    try:
        with open(out, "w") as f:
            p = subprocess.run(cmd, cwd=VAULT, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=TIMEOUT)
        why = None if p.returncode == 0 else f"the Claude run ended with an error (exit {p.returncode})"
    except subprocess.TimeoutExpired:
        why = f"it took longer than {TIMEOUT // 60} minutes and was stopped"
    cur = next((x for x in api("GET", "/api/queue?worker=1")["items"] if x["id"] == qid), None)
    state = ((cur or {}).get("ask") or {}).get("state")
    if cur is not None and state not in ("done", "failed"):       # the run did not report: say so on the item
        tail = ""
        try:
            tail = open(out).read().strip()[-300:]
        except OSError:
            pass
        fail(qid, (why or "Claude finished without reporting a result") + (": " + tail if tail else ""))
        state = "failed"
    log(qid, "end:", state, why or "")


def beat():
    """Keep telling the site the helper is alive, also while a run is busy."""
    while True:
        time.sleep(40)
        try:
            api("GET", "/api/queue?worker=1")
        except Exception:
            pass


def main():
    lock = open(os.path.join(HERE, "worker.lock"), "a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    lock.seek(0); lock.truncate(); lock.write(str(os.getpid())); lock.flush()
    log("worker started, pid", os.getpid())
    threading.Thread(target=beat, daemon=True).start()
    first = True
    while True:
        try:
            got = api("GET", "/api/queue?worker=1")
            if "me" not in got:
                if first:
                    log("the site does not know this helper: no agent token (SPOOLDOG_AGENT_TOKEN_FILE), so no Ask button")
                first = False
                time.sleep(60)
                continue
            for it in got["items"]:
                st = (it.get("ask") or {}).get("state")
                if (it.get("ask") or {}).get("agent") not in (None, got["me"]):     # asked of another agent
                    continue
                if st == "working" and first:      # a run that died with the last worker
                    api("POST", f"/api/queue/{it['id']}", {"ask": {"state": "failed", "msg": "the helper restarted while working on this; ask again"}})
                elif st == "waiting":
                    run(it)
                    break
            first = False
        except Exception as e:
            log("error:", repr(e)[:300])
        time.sleep(20)


if __name__ == "__main__":
    main()
