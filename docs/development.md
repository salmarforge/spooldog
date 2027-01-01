# How Spooldog is built

| Folder | Runs in | What it is |
|---|---|---|
| `app/` | the site's container | Python standard-library HTTP server in small modules, mesh reading, upload filing, catalog, one read-only driver per kind of printer. The page in `static/` is plain ES modules with three.js vendored |
| `orca/prints-estimate.py` | a container with OrcaSlicer | Watcher that slices estimate and send-to-printer jobs and uploads them with printing off |
| `ask/` | the agent's machine | Helper behind an agent's Ask button, and `qapi`, a small command-line client for the site's API |
| `tests/` | anywhere | Backend tests on a temporary library; no printer needed |
| `docs/` | | This manual, its pictures (from the demo library) and an example catalog definition |
| `Dockerfile`, `.github/` | | The image and its release workflow |

## The slicer helper (advanced)

Unsliced model estimates (grams and print time) and Send to printer come from `orca/prints-estimate.py`, a
folder-drop watcher that runs next to command-line OrcaSlicer and shares one folder with the site
(`PRINTS_ESTIMATE`). Dynamic universal profiles and saved presets (`app/profiles.py`) pass calculated Orca
setting overrides in each request JSON while keeping the closest base preset (`standard`, `minis`, `minis02`)
so older watchers keep working. If slicing a saved multi-colour 3MF directly fails in OrcaSlicer, the watcher
falls back to slicing the extracted mesh with the chosen profile. As it stands it expects Snapmaker Orca in a
container, slicer profiles for the Snapmaker U1, and for Send a helper script from your own slicer setup that
is not part of this repository. Treat it as a working example to adapt.

## Development

```sh
python3 tests/test_backend.py                  # backend tests on a temporary library
python3 tests/test_update.py                   # starting on a data folder written by 1.5.0
node --test tests/nameplate-build.test.mjs     # the pet tag builder, which runs in the page (app/static/js/tag/)
node tests/walk/walk.mjs                      # walks every page of a made-up copy in a browser and lists what is off (needs playwright)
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
