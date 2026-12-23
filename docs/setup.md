# Setup, backup and updating

**New after version 1.5.0:** extra folders under Sources, Library scanning, time-lapses in a backup, and what
stays on screen when the connection drops. The [nightly version](configuration.md#versions) has them first; the stable
version gets them with its next release.

Everything is set on one page: **Setup** (under **More** on a phone). It starts with nothing set, and Spooldog
works that way too. [Install and configure](configuration.md#setup-page) lists every section.

![The top of the Setup page](screenshots/setup-phone.webp){ .phone }

## Three things worth setting first

- **Categories.** Your top-level folders, with a short label if you like. **Figures** marks one for miniatures,
  which get the fine profile.
- **Filing.** Choose **File by itself when sure** or **Always ask me**. **Try a file name** shows where an
  upload would go, and why. Uploads are only filed by themselves when the server allows it (`PRINTS_FILER=1`).
- **Sources.** A second drive or a NAS folder, shown as one more top-level folder. Mount it into the container
  first (`-v /path/on/host:/mnt/second:ro`), then add it with a name and `/mnt/second`. Spooldog only reads it.

**Library scanning** says when the library was last read, and **Scan issues** lists files that could not be
read, with the reason.

## Back up

A backup is one zip with what Spooldog knows that is not in your files: tags, collections, the queue and its
history, print photos and Setup. **Your models are not in it**, so keep a copy of your library folder too.

- **Back up now** makes one. **Every day** or **Every week** makes them by itself and keeps the last few.
- They are kept in the `backups` folder of the data folder. Press **Download** to keep one somewhere else.
- **Restore…** first shows what it would replace and backs up how things are now, so you can take the restore
  back.

Agent tokens, the AI key and the webhook address are never in a backup. Time-lapses are left out unless you tick
them.

## Update

Your settings live in the data volume and your models in their own folder, so a new version is only a new
container. Make a backup first, then:

```sh
docker compose pull && docker compose up -d
```

Started with `docker run`? Fetch the new image, remove the old container and run the same command as the first
time:

```sh
docker pull ghcr.io/salmarforge/spooldog:latest
docker rm -f spooldog
```

Removing the container does not remove the `spooldog-data` volume. The version you run is at the bottom of
Setup, and **What's new** in the menu tells you what changed. `:latest` is the stable release, `:nightly` has
the newest features ([versions](configuration.md#versions)).

The first start after 1.5.0 reads the whole library once, and it looks empty until that is done: a few minutes with a
big one. Later starts show it at once.

Going back to 1.5.0 works on the same data: it opens, with your queue, notes and spools. What newer versions
added does not show there, and saving anything in 1.5.0's Setup forgets the settings it does not know (currency,
power price and AI suggestions among them), so set those again after updating.

## Phone, tablet and weak signal

The site fits a phone, a tablet and a computer. When the connection drops, Queue, Printer and Filaments keep
showing what they last read and say since when. **Help** in the menu has this manual and, on a computer, the
keyboard shortcuts: `/` searches, the arrow keys move between cards, `Enter` opens one and `?` shows the rest.
