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

Unsliced model estimates (grams and print time) can come from either of two optional backends:

1. **PancakeSlicer over HTTP (estimates only).** Point `PRINTS_SLICER_URL` at a self-hosted
   [PancakeSlicer](https://github.com/ZimengXiong/PancakeSlicer) container (`http://slicer.lan:6868`).
   `app/pancakeslicer.py` uploads models by SHA-256 to PancakeSlicer's `/api/v1/` endpoints, requests a
   planar batch slice (`force_planar: true`, `priority: "batch"`), and caches results in `<PRINTS_CACHE>/estimates/`.
   Send to printer stays disabled for this backend until upload-only sending is tested across printer types.
2. **Folder-drop watcher (`orca/prints-estimate.py`).** Runs next to a command-line OrcaSlicer and shares
   one folder with the site (`PRINTS_ESTIMATE`) for estimates and Send to printer. As it stands it expects
   Snapmaker Orca in a container, slicer profiles for the Snapmaker U1, and for Send a helper script from
   your own slicer setup that is not part of this repository. Treat it as a working example to adapt.

## Development

```sh
python3 tests/test_backend.py                  # backend tests on a temporary library
docker build -t spooldog:dev .                 # the image
```

Releases are cut by pushing a tag (`v1.2.3`); `.github/workflows/image.yml` runs the tests, builds the
image, runs the tests inside it and pushes it to the GitHub Container Registry. Every push to main builds
`:edge` and `:sha-<commit>` the same way.

`./deploy slicer` puts the slicer watcher on your host. It reads where things go from `local/deploy.env`
(see `deploy.env.example`); `local/` holds one install's own settings and is not part of the repository.

## Brand

The artwork lives in [`docs/brand/`](https://github.com/salmarforge/spooldog/tree/main/docs/brand): `logo.png` (the pup on its spool), `pup.png` and
`spool.png` on their own, each 1024 px on a clear background. The browser tab shows the spool alone so it
is easy to spot; the menu and home-screen icons use the full logo.
