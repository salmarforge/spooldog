---
title: Spooldog
hide:
  - navigation
---

<div class="hero" markdown>

![Spooldog](logo.png){ .logo }

# Spooldog

**Your 3D print library, queue and print log in one self-hosted page.**

Turn a model around in 3D, in your own filament colours,
and stand it on your desk in AR before you print it.

[Get started](#quickstart){ .md-button .md-button--primary }
[Source on GitHub](https://github.com/salmarforge/spooldog){ .md-button }

</div>

![A model in the 3D view, painted from the spools on the shelf](screenshots/viewer-desktop.webp)

| In a spool you own | Size and bed fit | AR at real size |
|:-:|:-:|:-:|
| ![A model on a phone with a picker for each of its colours](screenshots/viewer-spools-phone.webp) | ![The Size pane: percentage, height in mm and whether it fits the bed](screenshots/viewer-size-phone.webp) | ![The AR sheet, with the files for iPhone and Android](screenshots/viewer-ar-phone.webp) |

## New: make a tag for your pet

Type a name and watch the tag change in 3D as you type. New in version 1.8.0 (December 2026).

[![The tag maker: name, shape, size, colours and font beside a paw-shaped tag in 3D](screenshots/nameplate-form-desktop.webp)](nameplates.md)

- **Tags that look like real ones:** paw, bone, heart, fish, cat's head and more, with a raised rim, two colours and
  the ring hole in its own tab.
- **Your lettering:** thirteen fonts or your own font file, and on the back a phone number, a pocket for an NFC tag
  or, on bigger plates, a QR code.
- **Print it or take it with you:** save it and queue it, or download a two-colour 3MF, an STL, press-in parts or
  OpenSCAD.
- **More than pets:** keychains, door plates, badges and labels, and a whole list of names at once.

[Make a tag](nameplates.md){ .md-button }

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
`:nightly` instead ([versions](configuration.md#versions)).

Just looking? This runs a made-up demo library and touches none of your files:

```sh
docker run --rm -p 8080:8080 -e SPOOLDOG_DEMO=1 ghcr.io/salmarforge/spooldog:latest
```

Then follow [the first ten minutes](first-run.md).

## What it does

No account, no cloud, no database. Your library stays a plain folder, nothing leaves your server unless you
switch it on, and Spooldog never starts, pauses or stops a print.

Each page says at the top what is new and since which version. Everything that changed is in the
[release notes](https://github.com/salmarforge/spooldog/releases).

- [The 3D view and AR](viewer.md): see a model in your own colours, at its real size, in your own room.
- [The library](library.md): find, tag, collect and move models, and clear out duplicates.
- [The queue](queue.md): what to print next, whether your spools will do, and wishes from others at home.
- [Filaments](filaments.md): what is left, what a print costs, and a label with a code for every spool.
- [While it prints](printing.md): the camera, messages, time-lapses and care for the printer.
- [Nameplates and pet tags](nameplates.md): a live 3D maker for two-colour tags, one name or a whole list at once.
- [Convert a project](converter.md): a copy of someone else's 3MF, set up for your printer.
- [AI and assistants](assistants.md): suggested tags, or an assistant that asks before it changes anything.

## Set it up

- [The first ten minutes](first-run.md)
- [Setup, backup and updating](setup.md)
- [Installing and configuring](configuration.md)
- [Printers and cameras](printers.md)
- [Slicers and profiles](slicer.md)
- [Security](security.md): read this before you put Spooldog anywhere but your own network
- [How it is built](development.md)
