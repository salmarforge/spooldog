# The look-only demo

A copy of the site that anyone can open and look around in, and that nothing they do can change. It is
meant for a demo you put on the internet: it serves a made-up library of models that are invented for
the demo, so none of your own folders, models, queue or settings are ever shown.

Start it with both switches:

```sh
docker run --rm -p 8080:8080 -e SPOOLDOG_DEMO=1 -e SPOOLDOG_DEMO_READONLY=1 \
  -v /cache --memory=1g --memory-swap=1g --read-only --tmpfs=/tmp --cap-drop=ALL \
  --security-opt=no-new-privileges \
  ghcr.io/salmarforge/spooldog:latest
```

`SPOOLDOG_DEMO_READONLY=1` only works together with `SPOOLDOG_DEMO=1`; with the demo off it does nothing,
and a normal install is not affected. The demo builds its made-up library in the cache folder, so no
models folder and no data folder need mounting: `-v /cache` is a throwaway volume that Docker makes and
removes with the container.

## What a visitor can and cannot do

Open pages, browse, search, look at models in the viewer, check them against a bed, open the catalog,
look at the queue and the print log: all of it works.

Anything that would change something is refused with one plain sentence, shown as a notice in the page:

> This is the public demo: nothing is saved here.

The one thing a visitor can send is their own SVG logo for a tag: the outlines come back and nothing is kept.

That covers every other POST, PUT, PATCH and DELETE on the site - uploads, adding to the queue, tags,
renaming, deleting, Setup changes, agent requests and the MCP interface. An upload is refused before
any of it is read. The wish page for others is not offered at all, and its port stays closed.

The refusal happens in one place in the server, in front of every route, and only a list of reading
addresses is open. So a route added later is closed in the demo until somebody decides to open it.
The page shows a small **Demo** mark, and the notice appears wherever an action was refused.

## Nothing leaves the demo, and nothing of yours is in it

- AI assistants, the webhook test, Spoolman and the shared filament list are switched off in this mode:
  the demo never asks another machine anything.
- A settings answer never carries a key, a token or a webhook address.
- Set no printer (`PRINTS_PRINTER_URL`): the demo's printer pages would otherwise show the status of a
  printer on your own network. The site works fully without one.
- The made-up models, names, spools and print log entries are written for the demo
  (`app/demo_library.py`). Nothing of your library, your names or your machine is in the image.
- No accounts, no logins: everyone who opens the address sees the same thing.

## Run it in front of a proxy

Put the demo behind your reverse proxy rather than giving it a port on the open internet, so it gets
HTTPS, and so a flood of requests reaches the proxy first, not the site.

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;   # one address, not a chain of them
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_http_version 1.1;
    client_max_body_size 1m;                          # the demo never takes an upload; keep the door small
}
```

- Bind the container to the machine only (`"127.0.0.1:8080:8080"`) so it cannot be reached directly.
- Keep the hardening from [security](security.md): `--read-only`, `--cap-drop=ALL`,
  `--security-opt=no-new-privileges`, and no `PRINTS_PRINTER_KEY` or AI settings.
- **Give it a memory limit** (`--memory=1g` above). Model files are untrusted input, and a big or
  crafted one can make the site ask for a lot of memory; the limit means it takes the demo down at
  worst, and the demo rebuilds itself when it starts again. The per-model limits
  (`PRINTS_MAX_MODEL_MB`, `PRINTS_MESH_MEM_MB`, `PRINTS_HEAVY_MB`) stay as they are.
- Give it its own cache volume or none at all, and start it again now and then: a demo copy is throwaway.
- Set `PRINTS_SITE_NAME` to a name of your own for the demo, if you want the page title to say demo.

## Trying it on your own machine

```sh
cd app && SPOOLDOG_DEMO=1 SPOOLDOG_DEMO_READONLY=1 PRINTS_CACHE=/tmp/spooldog-demo-cache python3 server.py
```

Then open `http://localhost:8080`. Try to add a model, tag something or change Setup: the notice appears
and nothing changes. The tests that keep this mode honest are in `tests/test_demo_readonly.py`.
