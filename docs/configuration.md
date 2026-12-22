# Installing and configuring Spooldog

**New after version 1.5.0:** in the Setup table, Library scanning, Sources, This site's address, Print costs,
Shared filament list, AI suggestions, Wish page, Time-lapses and Print messages; also `SPOOLDOG_WATCH` and the
wish page's settings. The [nightly version](#versions) has them first; the stable version gets them with its next
release.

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
| `SPOOLDOG_WATCH` | how the site notices new and changed files in the library: `auto` (default: watch for changes, checking the folders every minute where that is not possible), `poll` (check the folders every minute) or `off` (no watching) |
| `PRINTS_PORT` | default `8080` |
| `PRINTS_LOG_LEVEL` | how much the server logs: `DEBUG`, `INFO` (default), `WARNING` or `ERROR` |
| `SPOOLDOG_DEMO` | `1` to serve a made-up demo library built in the cache folder; your real folders are never read or written (default off) |
| `SPOOLDOG_DEMO_READONLY` | `1`, with `SPOOLDOG_DEMO`, to make the demo look-only: every change is answered with "This is the public demo: nothing is saved here" and nothing is written, for a copy the public can open (default off). See [the public demo](demo.md) |
| `PRINTS_SITE_NAME` | the name in the page title and menu (default `Spooldog`) |
| `PRINTS_FILER` | `1` to file new uploads automatically (default off) |
| `PRINTS_WISH_PORT` | the wish page's own port (default `8081`, `0` for none) |
| `PRINTS_WISH_URL` | the wish page's address, when it is not this site's host with that port. Default none |
| `PRINTS_PRINTER_URL` | the printer's address, e.g. `http://printer.lan:7125`. Empty: no printer features |
| `PRINTS_PRINTER_KIND` | `moonraker` (default), `octoprint`, `prusalink` or `bambu` |
| `PRINTS_PRINTER_KEY` | API key (OctoPrint, PrusaLink; optional for Moonraker) or the access code (Bambu). Default none |
| `PRINTS_PRINTER_SERIAL` | the printer's serial number (Bambu only). Default none |
| `PRINTS_CAMERA_URL` | any address that gives one picture or an MJPEG stream. Empty: the printer's own camera |
| `PRINTS_BED` | build space in mm for the fit check, e.g. `256x256x256`, or one number for a cube (default `270x270x270`) |
| `PRINTS_PRINTER_NAME` | a name for the printer, shown in Setup. Default none |
| `PRINTS_SEND` | `0` turns Send to printer off even when the slicer helper could send, e.g. on a test copy of the site (default on). `dry` makes Send a trial: the job is sliced and the queue shows its head, layout, grams and time, but nothing is uploaded to the printer and no project is saved |
| `PRINTS_ESTIMATE` | folder shared with the OrcaSlicer helper (`orca/prints-estimate.py`) for estimates and Send to printer (default `/estimate`) |
| `PRINTS_FILAMENTS` | name of the filament list in the library (default `Filaments.md`, or `.spooldog/Filaments.md` in demo mode) |
| `PRINTS_FILAMENTS_LINK` | optional link to where that list can be edited by hand. Default none |
| `PRINTS_SPOOLMAN_URL` | the Spoolman address to start with, until one is saved on the Setup page. Empty: off |
| `PRINTS_MAX_MODEL_MB` | the biggest model upload, in MB (default `400`) |
| `PRINTS_MAX_READ_FACES` | the most triangles a model file may have to open in the viewer (default `8000000`) |
| `PRINTS_MAX_XML_MB` | the biggest 3MF XML may be, in MB (default `400`) |
| `PRINTS_MAX_FACES` | the most triangles a preview mesh may have (default `1500000`) |
| `PRINTS_AR_FACES` | the most triangles the AR view of one model may have (default `250000`) |
| `PRINTS_AR_SCENE_FACES` | the most triangles an AR scene of several models may have (default `400000`) |
| `PRINTS_MESH_CACHE_MB` | how much the converted meshes in the cache folder may take, in MB; the oldest go when it is over (default `4000`) |
| `PRINTS_MESH_MEM_MB` | the memory a preview (viewer mesh, thumbnail, AR) of a big model may use (default `1200`) |
| `PRINTS_HEAVY_MB` | the memory estimates and Send to printer share while they read a whole model (default `1400`) |
| `PRINTS_WARM` | default `1`: covers and thumbnails are pre-rendered in the background after the site starts; `0` turns that off |
| `SPOOLDOG_VERSION` | this install's version, set when the image is built (default `dev`); shown in Setup and saved with backups |

## Setup page

Everything about your library's layout is set in the site and kept in `<PRINTS_DATA>/settings.json`.
A new install starts with nothing set: every top-level folder counts as a category.

| Section | What you set |
|---|---|
| This site | what the site is set up with (printer, build space, OrcaSlicer helper) and a button to start catalog rules from your folder names |
| Library scanning | pause or resume scanning, the quick shape check for big 3MF projects, drawing all pictures after a scan, and buttons to the Duplicates page and to files the scan could not read |
| Sources | the folders Spooldog reads models from: add extra read-only folders (a name and a path inside the container), switch one off, rename or remove it; Find duplicates looks in them too and never offers their files for the trash |
| Print presets (OrcaSlicer) | saved named presets (nozzle, layer, walls, infill, supports, notes); All settings… opens every OrcaSlicer option for one preset |
| Categories | folder, short label, whether it holds figures |
| Read-only libraries | folder, name, inbox for matching uploads, where its prints become projects, catalog page on or off; whether videos inside packs play on the site |
| Filing | file by itself when sure or always ask; rules learned from your choices; a box to try a file name; typed pattern rules under Advanced |
| This site's address | the address the codes on spool labels open |
| Spoolman | its address (empty = off and your filament list is used); whether your printer already tells Spoolman what it used; a Test button |
| Print costs | the currency sign shown beside amounts, and what an hour of printing costs in electricity (empty = not counted). Spool prices are typed on the Filaments page, or come from Spoolman |
| Shared filament list | on or off: the public list of filament facts (SpoolmanDB) that fills in a new spool; off by default |
| AI suggestions | on or off, the address, model name and key, how many requests a day, whether the picture is sent, and whether suggestions are accepted by themselves; a Test button. Off by default |
| Queue priorities | your own names for the four queue priorities |
| Wish page | on or off, and its address |
| Agents | name, permissions, token; whether its changes wait for you (Ask me first / Trusted) and which folders it can see |
| Integrations | paste an agent token and copy the setting that connects Claude Code, Codex or another MCP client to the site's /mcp address |
| Time-lapses | record every print or not, and how many to keep |
| Print messages | a Discord webhook or any other webhook address that gets one message with the time, grams and a camera photo when a print finishes, pauses or stops with an error; a Test button. Off until an address is saved. The address is never shown again and is in no backup |
| Backups | a schedule (off, every day, every week), how many to keep and whether they include print photos and time-lapses; back up now; restore from a file; download, restore or delete a saved one |
| File list | a spreadsheet (CSV) of every file, or of one folder |

### The shared filament list

Off until you switch it on (the New spool form offers the switch where it is useful). Switched on, Spooldog asks
for [SpoolmanDB](https://donkie.github.io/SpoolmanDB/) — a public list of filament facts by maker, material and
colour, under the MIT licence — from `https://donkie.github.io/SpoolmanDB/filaments.json`, in the background, and
asks again at most once a week while it stays on. Its copy lives in `<PRINTS_DATA>/filament-list.json`; a failed
request keeps the copy you already have. Switching it off stops all requests and keeps the copy until it is
switched on again. It is one plain public request: nothing about your install is sent.

It fills in a new spool — how much a full one holds and what temperatures its maker gives — and adds two columns
to `Filaments.md` when you save them: `Full (g)` and `Temps` (`210 / 60`, nozzle and bed). A spool added with a
full weight and no amount left starts full.

The catalog's own rules live in `<PRINTS_DATA>/catalog.json`.

## The wish page

A page of its own for others at home: they browse, ask for a print, pick a colour and follow it. Switch it on in
Setup. It listens on its own port, `PRINTS_WISH_PORT` (default 8081, `0` for none); publish that port beside the
site's. Set `PRINTS_WISH_URL` when its address is not this site's host with that port. The wish port answers only
the wish page's requests and refuses every other change. The main site has no password, so give others only the
wish page's address.
