# How Spooldog is built

| Folder | Runs in | What it is |
|---|---|---|
| `app/` | the site's container | Python standard-library HTTP server in small modules, mesh reading, upload filing, catalog, one read-only driver per kind of printer. The page in `static/` is plain ES modules with three.js vendored |
| `orca/prints-estimate.py` | a container with OrcaSlicer | Watcher that slices estimate and send-to-printer jobs and uploads them with printing off |
| `ask/` | the agent's machine | Helper behind an agent's Ask button, and `qapi`, a small command-line client for the site's API |
| `tests/` | anywhere | Backend tests on a temporary library; no printer needed |
| `docs/` | | First-run guide, example catalog definition, screenshots |
| `Dockerfile`, `.github/` | | The image and its release workflow |

## The slicer helper (advanced)

Unsliced model estimates (grams and print time) and Send to printer come from OrcaSlicer, the most widely used
slicer of the family Spooldog reads. A second slicer can be added next to it for comparison.

1. **OrcaSlicer helper (default; `orca/prints-estimate.py`).** A folder-drop watcher that runs next to a
   command-line OrcaSlicer and shares one folder with the site (`PRINTS_ESTIMATE`). It makes every estimate,
   the queue's automatic estimates and Send to printer. As it stands it expects Snapmaker Orca in a container,
   slicer profiles for the Snapmaker U1, and for Send a helper script from your own slicer setup that is not
   part of this repository. Treat it as a working example to adapt.
2. **PancakeSlicer over HTTP (optional extra, estimates only).** Point `PRINTS_SLICER_URL` at a self-hosted
   [PancakeSlicer](https://github.com/ZimengXiong/PancakeSlicer) container (`http://slicer.lan:6868`).
   With the Orca helper set up, the viewer shows a second button, "Also with PancakeSlicer", and both
   estimates side by side; nothing else changes. Without the Orca helper, PancakeSlicer makes the estimates and
   Send to printer is not offered. `app/pancakeslicer.py` uploads models by SHA-256 to PancakeSlicer's
   `/api/v1/` endpoints, asks for a planar batch slice (`force_planar: true`, `priority: "batch"`) and caches
   results in `<PRINTS_CACHE>/estimates/`. PancakeSlicer uses its own profiles, not the settings saved in a
   3MF, so its numbers can differ from Orca's. It never sends to a printer.

## Development

```sh
python3 tests/test_backend.py                  # backend tests on a temporary library
docker build -t spooldog:dev .                 # the image
```

Changes go to main, which builds `:edge` and `:sha-<commit>` (and `:nightly` once a night). A release
is cut by pushing a tag (`v1.2.3`) on a commit that has run on a test copy of the site without problems;
that builds `:1.2.3`, `:1.2` and `:latest`. `.github/workflows/image.yml` runs the tests, builds the
image, runs the tests inside it and pushes it to the GitHub Container Registry. Version numbers: a new
feature raises the middle number, fixes only raise the last.

`./deploy slicer` puts the slicer watcher on your host. It reads where things go from `local/deploy.env`
(see `deploy.env.example`); `local/` holds one install's own settings and is not part of the repository.

## Brand

The artwork lives in [`docs/brand/`](https://github.com/salmarforge/spooldog/tree/main/docs/brand): `logo.png` (the pup on its spool), `pup.png` and
`spool.png` on their own, each 1024 px on a clear background. The browser tab shows the spool alone so it
is easy to spot; the menu and home-screen icons use the full logo.
