<div align="center">
  <img src="docs/logo.png" alt="Spooldog" width="220">
  <h1>Spooldog</h1>
  <p><b>Your 3D print library, queue and print log in one self-hosted page.</b><br>
  Turn a model around in 3D, in your own filament colours,<br>
  and stand it on your desk in AR before you print it.</p>

  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-AGPL--3.0-22b573" alt="Licence: AGPL-3.0"></a>
  <a href="https://github.com/salmarforge/spooldog/pkgs/container/spooldog"><img src="https://img.shields.io/badge/image-ghcr.io-22b573" alt="Container image on ghcr.io"></a>
  <img src="https://img.shields.io/badge/runs-on%20your%20network-22b573" alt="Runs on your own network">
  <img src="https://img.shields.io/badge/database-none-22b573" alt="No database">
</div>

<p align="center">
  <a href="#quickstart">Quickstart</a> ·
  <a href="#what-it-does">What it does</a> ·
  <a href="docs/first-run.md">First ten minutes</a> ·
  <a href="https://spooldog.com/">Manual</a>
</p>

![A model in the 3D view, painted from the spools on the shelf](docs/screenshots/viewer-desktop.webp)

**See it before you print it.** Open any model in the browser, on a phone or a computer. Paint it in the
colours of your own spools, check it against your printer's bed, and stand it in your room in AR at real size.

| In a spool you own | Size and bed fit | AR at real size |
|:-:|:-:|:-:|
| <img src="docs/screenshots/viewer-spools-phone.webp" width="230" alt="A model on a phone with a picker for each of its colours"> | <img src="docs/screenshots/viewer-size-phone.webp" width="230" alt="The Size pane: percentage, height in mm and whether it fits the printer bed"> | <img src="docs/screenshots/viewer-ar-phone.webp" width="230" alt="The AR sheet, with the files for iPhone and Android"> |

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

No account, no cloud, no database. Your library stays a plain folder, nothing leaves your server unless you
switch it on, and Spooldog never starts, pauses or stops a print.

- **[The 3D view and AR](docs/viewer.md).** Your spools' colours, size, section cut, X-ray, measuring, sliced
  files layer by layer, and STEP files.
- **[The library](docs/library.md).** Search, tags, collections, moving files, duplicates and similar models,
  over the folders you already have, extra drives included. An original and its versions know each other.
- **[The queue](docs/queue.md).** What to print next, whether your spools will do, a check for likely trouble,
  a sheet to take along, and a wish page for others at home.
- **[Filaments](docs/filaments.md).** What is left on each spool, what a print costs, labels with a code, and
  Spoolman if you use it.
- **[While it prints](docs/printing.md).** The camera, a message when it is done, a time-lapse, and reminders
  to look after the printer.
- **[Nameplates and pet tags](docs/nameplates.md).** A live 3D maker for two-colour tags, with a phone number on the
  back: save and queue, or download 3MF, STL, press-in parts or OpenSCAD.
- **[Converting a project for your printer](docs/converter.md).** Somebody else's 3MF, from PrusaSlicer too, set up
  for your printer and your spools.
- **[As an app](docs/first-run.md).** Install it from the browser on a phone or a computer, and open model files
  with it without uploading them.

![The queue: what prints now, and what is next with time, grams and cost](docs/screenshots/queue-desktop.webp)

Every print keeps its settings, photos and notes, so "which version worked?" has an answer.

![The Printed page: each print with its photos, note and cost](docs/screenshots/printed-desktop.webp)

## New in 1.8.0

**Make a tag for your pet in a minute** (December 2026). Type a name and watch the tag change in 3D as you type.

![The tag maker: name, shape, size, colours and font beside a paw-shaped tag in 3D](docs/screenshots/nameplate-form-desktop.webp)

- **Tags that look like real ones:** paw, bone, heart, fish, cat's head and more, with a raised rim, two colours and
  the ring hole in its own tab.
- **Your lettering:** thirteen fonts or your own font file, and on the back a phone number, a pocket for
  an NFC tag or, on bigger plates, a QR code.
- **Print it or take it with you:** save it to the library and queue it, or download a two-colour 3MF, an STL,
  press-in parts or OpenSCAD.
- **More than pets:** keychains, door plates, badges and labels, and a whole list of names at once.

[How to make one](docs/nameplates.md). 1.7.0 and 1.8.0 also fix well over a hundred small faults.

**From 1.6.0:** "Can I print this now?" for every model, a check for likely trouble before you print, duplicates and
similar models, sliced files layer by layer, STEP files, exact filament use and costs, print messages, time-lapses,
care reminders, and a wish page for others at home.

Everything else is in the [release notes](https://github.com/salmarforge/spooldog/releases) and under
**What's new** in the site. To update, pull the image and replace the container; your data stays in `/data`
([backup and updating](docs/setup.md)).

## Optional extras

Everything above works with just the container and your folder. These need a little more:

| Extra | What it adds | Needs |
|---|---|---|
| A printer | live status and camera, photos at finish, prints ticked off by themselves | Klipper (Moonraker), OctoPrint, PrusaLink or Bambu Lab: [Printers and cameras](docs/printers.md) |
| A slicer helper | grams and time for unsliced models, and Send to printer | OrcaSlicer helper (`PRINTS_ESTIMATE`) with universal dynamic profiles and saved presets: [Slicers and profiles](docs/slicer.md) |
| An AI assistant (MCP) | Claude Code, Codex or another MCP client looks through your library and asks for tags, collections, queue items and notes, which wait for your approval | a token from Setup: [AI assistants](docs/assistants.md) |
| AI suggestions | tags, a short description, and a place for uploads filing can't tell, which wait for your approval | any OpenAI-compatible address, also one at home: [AI suggestions](docs/assistants.md#suggestions-for-tags-and-descriptions) |
| An AI helper | an **Ask** button on queue items: say what you want changed and get the prepared job back | an assistant you connect yourself: [`ask/`](ask/), and read [Security](docs/security.md) first |

## Security

Spooldog has no sign-in and is made for a home network you trust: anyone who can open the page can use
it. Do not put it on the internet as it is. For anything beyond your own network, put it behind a reverse
proxy that adds sign-in. The AI helper can run commands on its machine and needs extra care.
[Security](docs/security.md) has the details and what to do.

## More

The whole manual is at [spooldog.com](https://spooldog.com/), and inside the site under **Help**.

- [The first ten minutes](docs/first-run.md)
- [Setup, backup and updating](docs/setup.md)
- [Installing and configuring](docs/configuration.md): folders, versions, every setting
- [Printers and cameras](docs/printers.md)
- [Slicers and profiles](docs/slicer.md)
- [AI and assistants](docs/assistants.md)
- [Security](docs/security.md)
- [How it is built, and development](docs/development.md)

## Licence

Copyright (C) 2026 salmarforge. Spooldog is free software under the
[GNU Affero General Public License, version 3](LICENSE). If you change it and let others use your version
over a network, you must offer them its source code under the same licence.

[three.js](https://threejs.org/) is included under its MIT licence (`app/static/vendor/three-LICENSE`).
STEP files are read in the browser by [meshStep](https://github.com/CNCKitchen/meshStep), included with its source
under the AGPL-3.0 (`app/static/vendor/meshstep/`).
The fonts in `app/fonts/`, [Atkinson Hyperlegible](https://brailleinstitute.org/freefont) and
[Arimo](https://github.com/googlefonts/arimo), are under the SIL Open Font License (`app/fonts/OFL*.txt`).
The nameplate fonts in `app/fonts/plate/` are under the SIL Open Font License or the Apache License 2.0, each with
its licence file beside it.
The screenshots show the built-in demo library: every model in it is made up.
