---
title: Spooldog
hide:
  - navigation
---

<div class="hero" markdown>

![Spooldog](logo.png){ width="200" }

# Spooldog

**Your 3D print library, queue and print log in one self-hosted page.**

See a model in your own filament colours before you print it,
and keep a photo and a note of how every print turned out.

[Get started](#quickstart){ .md-button .md-button--primary }
[Source on GitHub](https://github.com/salmarforge/spooldog){ .md-button }

</div>

![A category in the library: one card per project, showing what is printed and what is on the printer](screenshots/library-desktop.png)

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

No account, no cloud, no database. Your library stays a plain folder, and Spooldog never starts, pauses
or stops a print.

- **See it before you print it.** Open any model in the browser, try it in the colours of your own
  spools, check it against your printer's bed, and stand it on your desk in AR at real size.
- **A print log that remembers.** Every print keeps its settings, photos and notes.
- **A queue for what is next.** Line up models with scale, copies and colours.
- **A library that stays tidy.** Categories, search, tags and collections over the folders you already have.

| In a spool you own | Size and bed fit | AR at real size |
|:-:|:-:|:-:|
| ![A model painted in four colours, with a picker for each colour](screenshots/viewer-spools-phone.png){ width="230" } | ![The size panel: scale, height in mm and whether it fits the printer bed](screenshots/viewer-size-phone.png){ width="230" } | ![The AR sheet on a phone, with the files for iPhone and Android](screenshots/viewer-ar-phone.png){ width="230" } |

## Where next

- [The first ten minutes](first-run.md)
- [Installing and configuring](configuration.md)
- [Printers and cameras](printers.md)
- [Slicers and profiles](slicer.md)
- [Security](security.md): read this before you put Spooldog anywhere but your own network
- [How it is built](development.md)
