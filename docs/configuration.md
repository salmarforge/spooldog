# Installing and configuring Spooldog

## Folders and user

- `/models` is your print library. Mount it read-only (`:ro`) to only look; the site then files and
  changes nothing.
- `/data` holds the queue, collections, print photos and your settings. Keep it.
- `/cache` holds thumbnails and converted meshes. It rebuilds itself.
- Spooldog runs as user 1000. If your models folder belongs to someone else, add `--user <uid>:<gid>` to run
  as its owner, so the site can add and file things and what it files stays yours. The welcome card tells
  you when it cannot write to the folder.

## Versions

Two channels:

- **Stable** (`:latest`): releases only. A release is cut once the changes in it have run on a test copy
  for a while. `:1.2.3` never changes and `:1.2` follows patch releases. Use this unless you want to try
  things early.
- **Nightly** (`:nightly`): the main branch as it stood that night, with the newest features and fixes.
  It passes the tests, but it has not had the time on a test copy that a release has, so things can break.
  `:edge` is the same thing after every change instead of once a night, and every commit on main also gets
  `:sha-<commit>` for pinning one exact state.

You can switch between them at any time; the data folder works with both. The running version is shown at
the bottom of the Setup page.

## Without Docker

```sh
pip install -r requirements.txt        # plus your system's libarchive (libarchive13)
cd app && PRINTS_ROOT=/path/to/models PRINTS_DATA=/tmp/sp-data PRINTS_CACHE=/tmp/sp-cache python3 server.py
```

## Environment

| Variable | Meaning |
|---|---|
| `PRINTS_ROOT` | the print library folder (default `/models`) |
| `PRINTS_DATA` | queue, collections, print photos and settings (default `/data`); keep this |
| `PRINTS_CACHE` | thumbnails and converted meshes (default `/cache`); safe to delete |
| `PRINTS_PORT` | default `8080` |
| `SPOOLDOG_DEMO` | `1` to serve a made-up demo library built in the cache folder; your real folders are never read or written |
| `PRINTS_SITE_NAME` | the name in the page title and menu (default `Spooldog`) |
| `PRINTS_FILER` | `1` to file new uploads automatically |
| `PRINTS_PRINTER_URL` | the printer's address, e.g. `http://printer.lan:7125`. Empty: no printer features |
| `PRINTS_PRINTER_KIND` | `moonraker` (default), `octoprint`, `prusalink` or `bambu` |
| `PRINTS_PRINTER_KEY` | API key (OctoPrint, PrusaLink; optional for Moonraker) or the access code (Bambu) |
| `PRINTS_PRINTER_SERIAL` | the printer's serial number (Bambu only) |
| `PRINTS_CAMERA_URL` | any address that gives one picture or an MJPEG stream. Empty: the printer's own camera |
| `PRINTS_BED` | build space in mm for the fit check, e.g. `256x256x256` (default `270x270x270`) |
| `PRINTS_PRINTER_NAME` | a name for the printer, shown in Setup |
| `PRINTS_SLICER_URL` | address of a [PancakeSlicer](https://github.com/ZimengXiong/PancakeSlicer) server as an extra slicer next to the Orca helper, e.g. `http://slicer.lan:6868` (estimates only; never sends to a printer). Used by default only when `PRINTS_ESTIMATE` is not set up |
| `PRINTS_SLICER_TOKEN` | optional Bearer token for PancakeSlicer (a `slice`-scoped token is enough) |
| `PRINTS_SLICER_PRINTER` | printer name or ID in PancakeSlicer, e.g. a bundled variant such as `Snapmaker U1 (0.4 nozzle)` (default: first printer in its library; needed when the library is empty) |
| `PRINTS_SLICER_PROCESS` | optional process profile name or ID for standard estimates (default: the printer's default process) |
| `PRINTS_SLICER_PROCESS_MINIS` | optional process profile name or ID for figures/miniatures (default: standard process with fine layer height and tree supports) |
| `PRINTS_SLICER_FILAMENT` | optional filament name or ID (default: the printer's assigned filament in PancakeSlicer) |
| `PRINTS_SEND` | `0` turns Send to printer off even when the slicer helper could send, e.g. on a test copy of the site (default on) |
| `PRINTS_ESTIMATE` | folder shared with the OrcaSlicer helper (`orca/prints-estimate.py`), the default slicer for estimates and Send to printer |
| `PRINTS_FILAMENTS` | name of the filament list in the library (default `Filaments.md`) |
| `PRINTS_FILAMENTS_LINK` | optional link to where that list can be edited by hand |

## Setup page

Everything about your library's layout is set in the site and kept in `<PRINTS_DATA>/settings.json`.
A new install starts with nothing set: every top-level folder counts as a category.

| Section | What you set |
|---|---|
| Categories | folder, short label, whether it holds figures |
| Read-only libraries | folder, inbox for matching uploads, where its prints become projects, catalog page on or off |
| Filing rules | ordered "goes to X when the name has these words" |
| Agents | name, permissions, token |

The catalog's own rules live next to it in `<PRINTS_DATA>/catalog.json`.
