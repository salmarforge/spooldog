<div align="center">
  <img src="docs/logo.png" alt="Spooldog" width="220">
  <h1>Spooldog</h1>
  <p><b>Your 3D print library, queue and print log in one self-hosted page.</b><br>
  See a model in your own filament colours before you print it,<br>
  and keep a photo and a note of how every print turned out.</p>

  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-AGPL--3.0-22b573" alt="Licence: AGPL-3.0"></a>
  <a href="https://github.com/salmarforge/spooldog/pkgs/container/spooldog"><img src="https://img.shields.io/badge/image-ghcr.io-22b573" alt="Container image on ghcr.io"></a>
  <img src="https://img.shields.io/badge/runs-on%20your%20network-22b573" alt="Runs on your own network">
  <img src="https://img.shields.io/badge/database-none-22b573" alt="No database">
</div>

<p align="center">
  <a href="#quickstart">Quickstart</a> ·
  <a href="#what-it-does">What it does</a> ·
  <a href="docs/first-run.md">First ten minutes</a> ·
  <a href="#more">Docs</a>
</p>

![A category in the library: one card per project, showing what is printed and what is on the printer](docs/screenshots/library-desktop.png)

## Quickstart

You need Docker and a folder of models (STL, 3MF, OBJ, loose or in zip, 7z and rar packs).

```sh
docker run -d --name spooldog -p 8080:8080 \
  -v /path/to/your/models:/models \
  -v spooldog-data:/data \
  ghcr.io/salmarforge/spooldog:latest
```

Open `http://localhost:8080`. A welcome card shows what it found and helps you set up.

`:latest` is the stable release. For the newest features, at the price of the odd rough edge, use
`:nightly` instead ([versions](docs/configuration.md#versions)).

Just looking? This runs a made-up demo library and touches none of your files:

```sh
docker run --rm -p 8080:8080 -e SPOOLDOG_DEMO=1 ghcr.io/salmarforge/spooldog:latest
```

There is also a [Compose file](docker-compose.example.yml), and
[the first ten minutes](docs/first-run.md) walks you through the rest.

To read models from a second drive or NAS share too, mount that folder read-only into the container
(for example `-v /path/to/second:/mnt/second:ro`, or a matching line under `volumes:` in your Compose
file) and add `/mnt/second` under **Setup › Sources**. Extra sources are always read-only and appear as
top-level folders in the library.

## What it does

No account, no cloud, no database. Your library stays a plain folder, and Spooldog never starts, pauses
or stops a print.

### See it before you print it

Open any model in the browser, on a phone or a desktop. Try it in the colours of your own spools, check
its size against your printer's bed, and stand it on your desk in AR at real size.

| In a spool you own | Size and bed fit | AR at real size |
|:-:|:-:|:-:|
| <img src="docs/screenshots/viewer-spools-phone.png" width="250" alt="A model painted in four colours, with a picker for each colour"> | <img src="docs/screenshots/viewer-size-phone.png" width="250" alt="The size panel: scale, height in mm and whether it fits the printer bed"> | <img src="docs/screenshots/viewer-ar-phone.png" width="250" alt="The AR sheet on a phone, with the files for iPhone and Android"> |

### A print log that remembers

Every print keeps its settings, photos and notes, so "which version worked?" has an answer. With a
printer connected, the camera takes a photo when a print finishes.

![The Printed page: each print with its date, colour, notes and a place for photos](docs/screenshots/printed-desktop.png)

### A queue for what is next

Line up models with scale, copies and colours, and see how long the list will take.

![The print queue with estimates and notes](docs/screenshots/queue-desktop.png)

### A library that stays tidy

Categories, search, tags and collections over the folders you already have. New uploads can be filed by
rules you set, packs open without unpacking, and a big collection can be marked read-only.

**More than one folder.** A library spread over drives can be one library. Mount the other folder into the
container (read-only is best), for example `- /path/on/host:/mnt/second:ro` under `volumes:` in your Compose
file, then add it on Setup with a name and the path inside the container (`/mnt/second`). It shows as one
top-level folder named after it. Spooldog only reads an extra source, never writes to it, and reads the folders
one at a time, so a slow drive is not hammered. A drive that is not mounted is shown as missing and read again
when it is back.

## Optional extras

Everything above works with just the container and your folder. These need a little more:

| Extra | What it adds | Needs |
|---|---|---|
| A printer | live status and camera, photos at finish, prints ticked off by themselves | Klipper (Moonraker), OctoPrint, PrusaLink or Bambu Lab: [Printers and cameras](docs/printers.md) |
| A slicer helper | grams and time for unsliced models, and Send to printer | OrcaSlicer helper (`PRINTS_ESTIMATE`) with universal dynamic profiles and saved presets: [Slicers and profiles](docs/slicer.md) |
| An AI assistant (MCP) | Claude Code, Codex or another MCP client looks through your library and asks for tags, collections, queue items and notes, which wait for your approval | a token from Setup: [AI assistants](docs/assistants.md) |
| An AI helper | an **Ask** button on queue items: say what you want changed and get the prepared job back | an assistant you connect yourself: [`ask/`](ask/), and read [Security](docs/security.md) first |

## Security

Spooldog has no sign-in and is made for a home network you trust: anyone who can open the page can use
it. Do not put it on the internet as it is. For anything beyond your own network, put it behind a reverse
proxy that adds sign-in. The AI helper can run commands on its machine and needs extra care.
[Security](docs/security.md) has the details and what to do.

## More

- [The first ten minutes](docs/first-run.md)
- [Installing and configuring](docs/configuration.md): folders, versions, every setting
- [Printers and cameras](docs/printers.md)
- [Slicers and profiles](docs/slicer.md)
- [Security](docs/security.md)
- [How it is built, and development](docs/development.md)

## Licence

Copyright (C) 2026 salmarforge. Spooldog is free software under the
[GNU Affero General Public License, version 3](LICENSE). If you change it and let others use your version
over a network, you must offer them its source code under the same licence.

[three.js](https://threejs.org/) is included under its MIT licence (`app/static/vendor/three-LICENSE`).
STEP files are read in the browser by [meshStep](https://github.com/CNCKitchen/meshStep), included with its source
under the AGPL-3.0 (`app/static/vendor/meshstep/`).
The screenshots show a real library; the models in them belong to their designers. The first-run pictures show the built-in demo library.
