# OrcaSlicer and print profiles

**New after version 1.5.0:** sending an STL between about 115 and 300 MB.
The [nightly version](configuration.md#versions) has them first; the stable version gets them with its next release.

Spooldog is not a slicer of its own: it reads grams, print time and thumbnails straight from files you have
already sliced (G-code and sliced 3MF files). When you want estimates for unsliced STL/OBJ/3MF models—or
one-click **Send to printer**—Spooldog routes every slice and profile override through your connected
**OrcaSlicer**.

## Connecting OrcaSlicer (local or self-hosted web server)

Spooldog talks to OrcaSlicer through a small watcher script (`orca/prints-estimate.py`) and one shared folder
(`PRINTS_ESTIMATE=/estimate`). You can run OrcaSlicer in either of two ways:

### Option A: Self-hosted OrcaSlicer container / web server
1. Run an OrcaSlicer container (for example a browser-accessible OrcaSlicer Docker image on your home server)
   alongside Spooldog.
2. Mount the same shared folder into both containers (such as `/config/prints-estimate` in the Orca container
   and `/estimate` in Spooldog, with `PRINTS_ESTIMATE=/estimate`).
3. Build your base profiles once inside the Orca container with
   `python3 prints-estimate.py --build-profiles base.3mf`, then run `python3 prints-estimate.py` at startup.

### Option B: Local OrcaSlicer on the same machine
1. Install OrcaSlicer locally and pick a shared folder that both Spooldog (`PRINTS_ESTIMATE=/path/to/estimate`)
   and the watcher can read and write.
2. Point the watcher at your local binary and folders via environment variables:
   ```sh
   PRINTS_ESTIMATE_ROOT=/path/to/estimate \
   PRINTS_ROOT=/path/to/models \
   ORCA_BIN=/path/to/orca-slicer \
   python3 orca/prints-estimate.py
   ```
   (`ORCA_BIN` defaults to `/opt/orcaslicer/AppRun` and falls back to `orca-slicer` on `PATH`.)

Send to printer takes one-colour models, up to 300 MB for an STL. For a project made for another printer, see
[Convert a project](converter.md).

To keep Orca estimates active while turning Send to printer off (for example on a test copy of Spooldog), set
`PRINTS_SEND=0`. See [the slicer helper notes](development.md#the-slicer-helper-advanced) for details.

### Pictures in sliced G-code

OrcaSlicer run from the command line puts no pictures into the G-code, so whatever adds them afterwards may draw a
multicolour print in one colour. `app/gcode_thumbs.py` fixes that after the slice: it swaps every
`; thumbnail begin WxH …` block in the header for the same size cut from the project's own plate picture
(`Metadata/plate_1.png` in the sliced 3MF, drawn in the filament colours), or from Spooldog's multicolour render of
the model when the 3MF has none. Nothing else in the file changes, byte for byte; large files are streamed and the
file is replaced in one step.

```
python3 -m app.gcode_thumbs FILE.gcode --from PROJECT.3mf [--plate N] [--out OUT.gcode]
```

It prints what it did as JSON and exits 0 (also when the file has no pictures to replace), or 1 when the picture or
the file could not be used; the G-code is then left as it was. It needs Pillow, and numpy only for the render.

## Universal profiles and full OrcaSlicer tuning

Instead of juggling dozens of rigid printer/nozzle/layer presets, Spooldog gives you **four universal profiles**
that adapt automatically across printers, nozzle diameters and layer heights:

| Profile | Default layer (of nozzle) | Walls | Infill | Supports | Best for |
|---|---:|---:|---:|---|---|
| **Draft** | 70% (`0.28 mm` @ 0.4) | 2 | 10% | Off | Quick test fits and prototypes |
| **Everyday** | 50% (`0.20 mm` @ 0.4) | 2 | 15% | Off | Daily prints, balanced speed and strength |
| **Strong** | 50% (`0.20 mm` @ 0.4) | 4 | 25% | Off | Functional and load-bearing parts |
| **Fine detail** | 30% (`0.12 mm` @ 0.4, `0.08 mm` @ 0.2) | 3 | 15% | Tree (organic) | Figures and detailed models |

- **Quick Tune**: Open **Tune** next to the profile picker in the viewer to adjust the five settings most people
  care about—**nozzle**, **layer height**, **infill**, **walls** and **supports**. Predictable math-driven
  values (line widths, first-layer height, support Z distances) are calculated automatically and marked `✦`.
- **All OrcaSlicer settings**: Click **All OrcaSlicer settings…** (in the viewer or under **Setup → Print presets**)
  to open a full-screen, searchable 6-tab editor (**Quality**, **Strength**, **Speed**, **Support**,
  **Multimaterial**, **Others**) covering over 120 OrcaSlicer parameters—scarf seams, Arachne walls, ironing,
  infill patterns, overhang speeds, accelerations, tree-support geometry, prime towers, cooling, retraction,
  fuzzy skin, plus custom `key=value` Orca overrides and preset notes. Every override is sent straight to
  your connected OrcaSlicer.

## Let an AI assistant build and tune presets for you

You do not have to dial in OrcaSlicer settings by hand. Connect an AI assistant (such as Claude) under
**Setup → Agents** (with the `ask` and `lists` permissions):

- After a print finishes, Spooldog keeps your notes and finish photos on the item.
- Your assistant can read those photos and notes, then create or iteratively refine named OrcaSlicer presets
  for you through `/api/presets`:
  - `GET /api/presets` — list the four universal profiles, saved presets and choices (pass `?resolve=<id>` to
    inspect every resolved OrcaSlicer setting).
  - `POST /api/presets` — create a new saved preset (`name`, `base`, any structured fields, `extra` Orca keys
    and `notes`).
  - `PATCH /api/presets/<id>` — partially update an existing preset (merges fields and `extra` overrides).
  - `DELETE /api/presets/<id>` — delete a saved preset.
