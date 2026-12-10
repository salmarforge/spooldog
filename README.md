<div align="center">
  <img src="docs/logo.png" alt="Spooldog" width="220">
  <h1>Spooldog</h1>
  <p><b>Your 3D print library, queue and print log in one self-hosted page.</b><br>
  See a model in your own filament colours before you print it, hand the fiddly prep to an AI helper,<br>
  and keep a photo and a note of how every print turned out.</p>

  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-AGPL--3.0-22b573" alt="Licence: AGPL-3.0"></a>
  <a href="https://github.com/salmarforge/spooldog/pkgs/container/spooldog"><img src="https://img.shields.io/badge/image-ghcr.io-22b573" alt="Container image on ghcr.io"></a>
  <img src="https://img.shields.io/badge/runs-on%20your%20network-22b573" alt="Runs on your own network">
  <img src="https://img.shields.io/badge/database-none-22b573" alt="No database">
</div>

<p align="center">
  <a href="#quickstart">Quickstart</a> ·
  <a href="#what-it-does">What it does</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="docs/first-run.md">First ten minutes</a> ·
  <a href="#development">Development</a>
</p>

![A category in Spooldog: one card per project, with badges for what is on the printer and what has been printed](docs/screenshots/library-desktop.png)

## Quickstart

You need Docker and a folder of models (STL, 3MF, OBJ, loose or in zip, 7z and rar packs).

```sh
docker run -d --name spooldog -p 8080:8080 \
  -v /path/to/your/models:/models \
  -v spooldog-data:/data \
  ghcr.io/salmarforge/spooldog:latest
```

Open `http://localhost:8080`. A welcome card shows what Spooldog found and offers to turn your top-level
folders into categories with one tap.

**Just looking?** Run the demo. It builds a made-up library in its own cache and never touches your files:

```sh
docker run --rm -p 8080:8080 -e SPOOLDOG_DEMO=1 ghcr.io/salmarforge/spooldog:latest
```

**Prefer Compose?** [`docker-compose.example.yml`](docker-compose.example.yml) is the same thing with the usual
hardening:

```sh
mkdir -p models && docker compose -f docker-compose.example.yml up -d
```

No printer is needed. Add one later with `PRINTS_PRINTER_URL` and the camera, status and print log light up.
[The first ten minutes](docs/first-run.md) walks through the rest.

### What works out of the box, and what needs more

| You get | With |
|---|---|
| Library, search, viewer, colours, size, AR, collections, catalog, queue as a to-print list, print log with your own photos and notes | just the container and your folder |
| Printer status, live camera, photos saved at finish and pause, prints marked done by themselves | a printer the site can read: Klipper (Moonraker), OctoPrint, PrusaLink or Bambu Lab. See [Printers and cameras](#printers-and-cameras) |
| Grams and time for a file that is already sliced (G-code or a sliced 3MF) | nothing extra: read from the file |
| Grams and time for unsliced models, and **Send to printer** | a slicer helper you set up yourself (see below). **Today it is written for the Snapmaker U1 only** |
| The **Ask** button | an agent you connect yourself: an AI assistant with access to your files and slicer, and instructions you write (see [`ask/`](ask/)) |

Without the slicer helper, Send to printer and the estimate button are simply not shown, and Setup says
"Slicer helper: not set up". Slice in your own slicer as usual and use Spooldog for everything else.

## What it does

- **Yours.** No account, no cloud, no telemetry. It runs on your network and your files never leave it.
- **Light.** No database and no build step: one small Python server, JSON files for its data, one cache folder.
- **Honest about your files.** The library stays a plain folder you could have made by hand, and can open
  with anything else.
- **Hands off the printer.** Spooldog never starts, pauses or stops a print. That button stays yours.

### See it before you print it

A 3D viewer in the browser that opens in a moment, on a phone or a desktop.

- Try a model in the colours of **your own spools**; a painted multicolour 3MF keeps its regions and shows
  them in your filaments, not the designer's.
- A size slider with real-size references, a check against your printer's bed, and side-by-side compare
  with another model.
- For tabletop figures it finds the base and scales to the standard base sizes.
- **AR** on a phone: stand the model on your desk at its real size before you spend the filament.

| In a spool you own | Size and bed fit | AR at real size |
|:-:|:-:|:-:|
| <img src="docs/screenshots/viewer-spools-phone.png" width="250" alt="A model shown in a red spool picked from the filament list"> | <img src="docs/screenshots/viewer-size-phone.png" width="250" alt="The size panel: scale, height in mm and whether it fits the printer bed"> | <img src="docs/screenshots/viewer-ar-phone.png" width="250" alt="The AR sheet on a phone, with the files for iPhone and Android"> |

### Ask a helper to prepare the print

Connect an AI assistant as an **agent** and every queue item gets an **Ask** button. Type what you want in
plain words and the result lands on the item: the changed model, the sliced job waiting on the printer, and
a note of what was done.

Ask for a base and supports under a figure, three copies at 80 %, a part in another colour. Or leave a note:
here the item's note asked for four extra mounting pegs, and the helper added them to the plate, sliced it and
uploaded it, not started:

![A queue item with a note asking for four extra parts, the prepared job and the helper's log line](docs/screenshots/helper-note-desktop.png)

An agent works through the site's API with its own token and only the permissions you tick: answer
requests, change queue items, send to the printer, add files, delete files, edit lists. Agents can always
read and can never change Setup. The helper in [`ask/`](ask/) connects the button to a headless coding
assistant with instructions you write; anything else that can call an HTTP API works too. Read [Security](#security)
before you set the helper up.

### A print log that remembers

Every print keeps its settings, grams, time, photos and notes, so "which version worked?" has an answer.

- The printer's camera takes a **photo when a print finishes**, and another when it **pauses**, and files
  both on the job.
- Add your own photos and notes afterwards: what failed, what to change next time.
- **Print again** puts the same job back in the queue.

![A print's card: the 3D model, the camera photo from the moment it finished, and a note on what to do differently next time](docs/screenshots/print-notes-desktop.jpg)

| Photo taken at the finish | Your own photos | |
|:-:|:-:|:-:|
| <img src="docs/screenshots/photo-finish-phone.jpg" width="250" alt="The camera photo saved when the print finished"> | <img src="docs/screenshots/photo-own-1-phone.jpg" width="250" alt="A photo of the finished print, added afterwards"> | <img src="docs/screenshots/photo-own-2-phone.jpg" width="250" alt="Another photo of the finished print"> |

### Queue and printer

- Queue models with scale, copies and colours; drag to reorder, or sort by print time or filament use.
- Grams and time from a real slice, with a "ready by" time for the whole list.
- **Send to printer** slices a single-colour model and uploads it. The job waits on the printer until you
  start it there.
- Live camera, progress and layer count, next to the printer's own job history.
- A filament shelf: the spools you own, kept as a Markdown table in the library, shown next to what is
  loaded in the printer.

![The print queue with estimates, notes, and Send and Ask buttons](docs/screenshots/queue-desktop.png)

![The printer page: live camera and status](docs/screenshots/printer-desktop.jpg)

### A library that files itself

- **Categories you define**, the top-level folders that hold your projects.
- **Automatic filing.** New uploads move to `<category>/<project>/source/` under a clean name, by an ordered
  list of "goes to X when the name has these words". Anything unclear waits for one tap, and every move
  can be undone.
- **Projects.** Each model gets a folder with its source file, its print-ready versions and reference
  photos. Delete goes to a 30-day trash.
- **Packs without unpacking.** Browse and view inside zip, 7z and rar bundles.
- **Read-only libraries.** Mark a big collection as untouchable; the site never renames, replaces or
  deletes anything in it.
- **Catalog.** Turn a read-only library into cards with readable names and filters, by rules in a
  `catalog.json`, while every file stays where it is. See
  [`docs/catalog.example.json`](docs/catalog.example.json) and the notes at the top of
  [`app/catalog.py`](app/catalog.py).
- Fast search, collections, favourites, and thumbnails made by the site itself.

From the built-in demo library:

| Home | Catalog | Setup |
|:-:|:-:|:-:|
| <img src="docs/screenshots/home-phone.png" width="250" alt="The home page on a phone"> | <img src="docs/screenshots/catalog-phone.png" width="250" alt="The catalog page on a phone, with filters"> | <img src="docs/screenshots/setup-phone.png" width="250" alt="The Setup page on a phone"> |

## Install notes

- `/models` is your print library. Mount it read-only (`:ro`) to only look; the site then files and
  changes nothing.
- `/data` holds the queue, collections, print photos and your settings. Keep it.
- `/cache` holds thumbnails and converted meshes. It rebuilds itself.
- Spooldog runs as user 1000. If your models folder belongs to someone else, add `--user <uid>:<gid>` to run
  as its owner, so the site can add and file things and what it files stays yours. The welcome card tells
  you when it cannot write to the folder.

### Versions

Images are tagged by release: `:1.2.3` never changes, `:1.2` follows patch releases and `:latest` follows
releases. `:edge` is the current main branch, and every commit on main also gets `:sha-<commit>` for
pinning one exact state. The running version is shown at the bottom of the Setup page.

### Without Docker

```sh
pip install -r requirements.txt        # plus your system's libarchive (libarchive13)
cd app && PRINTS_ROOT=/path/to/models PRINTS_DATA=/tmp/sp-data PRINTS_CACHE=/tmp/sp-cache python3 server.py
```

## Configuration

### Environment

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
| `PRINTS_ESTIMATE` | folder shared with the slicer watcher. Missing: no estimates or sending |
| `PRINTS_FILAMENTS` | name of the filament list in the library (default `Filaments.md`) |
| `PRINTS_FILAMENTS_LINK` | optional link to where that list can be edited by hand |

### Setup page

Everything about your library's layout is set in the site and kept in `<PRINTS_DATA>/settings.json`.
A new install starts with nothing set: every top-level folder counts as a category.

| Section | What you set |
|---|---|
| Categories | folder, short label, whether it holds figures |
| Read-only libraries | folder, inbox for matching uploads, where its prints become projects, catalog page on or off |
| Filing rules | ordered "goes to X when the name has these words" |
| Agents | name, permissions, token |

The catalog's own rules live next to it in `<PRINTS_DATA>/catalog.json`.

### Security

Spooldog has no sign-in. It is made for a home network: anyone who can open the page can use it,
including Setup. Agent permissions bind requests that carry a token; a request without one counts as a
person. Tokens are shown once and stored as hashes. Run it on a network you trust or behind a reverse
proxy that adds sign-in, and give agents a token rather than open access.

**The helper in `ask/` is the part to be careful with.** It starts a coding assistant that may run any
shell command on the machine it runs on, without asking, and what it is told comes from the site:
the request text, notes, file names and reference photos. Anyone who can open the site, or a file with
a crafted name or picture in a downloaded pack, can therefore try to steer that run. Run the helper as
an unprivileged user in a container or VM of its own, with no SSH keys or other credentials beyond its
agent token and what it needs to reach the slicer, and only on a network where you trust everyone.

## Printers and cameras

The library, viewer, catalog, queue and print log work with any printer, or none. Connect a printer and
the site also shows what it is doing, keeps a camera photo when a print finishes or pauses, and ticks a
queue item off when its print is done. Spooldog only ever reads from a printer.

| Printer | Set | Status and progress | Camera | Loaded spools | How well tested |
|---|---|---|---|---|---|
| **Klipper with Moonraker** (Voron, Sovol, Qidi, Creality K series, Snapmaker U1, anything running Klipper) | `PRINTS_PRINTER_URL=http://printer.lan:7125` | yes, with layers | the webcams Moonraker lists | Snapmaker U1 | used daily on a Snapmaker U1; other Klipper printers against a simulated one |
| **OctoPrint** | `PRINTS_PRINTER_KIND=octoprint`, the address, and an API key in `PRINTS_PRINTER_KEY` | yes | OctoPrint's webcam | no | against a simulated printer only |
| **PrusaLink** (MK4, MK3.9, MINI, XL, Core One) | `PRINTS_PRINTER_KIND=prusalink`, the address, and the API key from the printer's menu | yes | set `PRINTS_CAMERA_URL` | no | against a simulated printer only |
| **Bambu Lab** over the local network | `PRINTS_PRINTER_KIND=bambu`, the printer's address, its access code in `PRINTS_PRINTER_KEY` and serial in `PRINTS_PRINTER_SERIAL` | yes, with layers | set `PRINTS_CAMERA_URL` | AMS trays | experimental: against a simulated printer only |

"Against a simulated printer" means the driver was written from the maker's published interface and
passes tests against a stand-in, but nobody has yet run it on the real machine. If you try one, an issue
saying what worked is very welcome.

**Any camera.** `PRINTS_CAMERA_URL` takes any address that answers with one picture or an MJPEG stream,
and replaces the printer's own camera: a webcam server such as crowsnest, ustreamer or mjpg-streamer
(`http://host/webcam/?action=snapshot`), an ESP32 camera (`http://host/capture`), a camera bridge such as
go2rtc (`http://host:1984/api/frame.jpeg?src=name`) or an NVR's latest-picture address.

**Prints you slice yourself.** You do not need the slicer helper for the site to follow a print. Queue a
model, slice it in your own slicer and print it under a name that still carries the model's name or the
queue item's title (`Cable clip_PLA_25m.gcode` for `Cable clip.stl`): the site ties the job to the item,
saves the photo on it and ticks it off.

**Bed size.** The fit check in the 3D view uses `PRINTS_BED`.

**Another printer or gadget.** A driver is one small class in [`app/printers.py`](app/printers.py) that
answers five questions (status, finished jobs, loaded spools, a camera picture, is this file still on the
printer). A printer with no job list of its own gets one kept by the site. Slicing still uses OrcaSlicer
profiles for the Snapmaker U1 (see the slicer helper below).

## How it is built

| Folder | Runs in | What it is |
|---|---|---|
| `app/` | the site's container | Python standard-library HTTP server in small modules, mesh reading, upload filing, catalog, one read-only driver per kind of printer. The page in `static/` is plain ES modules with three.js vendored |
| `orca/prints-estimate.py` | a container with OrcaSlicer | Watcher that slices estimate and send-to-printer jobs and uploads them with printing off |
| `ask/` | the agent's machine | Helper behind an agent's Ask button, and `qapi`, a small command-line client for the site's API |
| `tests/` | anywhere | Backend tests on a temporary library; no printer needed |
| `docs/` | | First-run guide, example catalog definition, screenshots |
| `Dockerfile`, `.github/` | | The image and its release workflow |

### The slicer helper (advanced)

Estimates and Send to printer come from `orca/prints-estimate.py`, a watcher that runs next to a
command-line OrcaSlicer and shares one folder with the site (`PRINTS_ESTIMATE`). As it stands it expects
Snapmaker Orca in a container, slicer profiles for the Snapmaker U1, and for Send a helper script from
your own slicer setup that is not part of this repository. Treat it as a working example to adapt, not a
turnkey feature; making it work for other printers is on the list.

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

The artwork lives in [`docs/brand/`](docs/brand/): `logo.png` (the pup on its spool), `pup.png` and
`spool.png` on their own, each 1024 px on a clear background. The browser tab shows the spool alone so it
is easy to spot; the menu and home-screen icons use the full logo.

## Licence

Copyright (C) 2026 salmarforge.

Spooldog is free software under the GNU Affero General Public License, version 3 (AGPL-3.0); see
[`LICENSE`](LICENSE). You may use, change and share it. If you change it and let others use your version
over a network, you must offer them its source code under the same licence.

## Credits

[three.js](https://threejs.org/) is included under its MIT licence (`app/static/vendor/three-LICENSE`).
The screenshots show a real library; the models in them belong to their designers.
