# Slicers and print profiles

Spooldog reads grams, print time and thumbnails straight from files you have already sliced (G-code and sliced
3MF files), with no slicer needed. Connect the **OrcaSlicer helper** to also estimate unsliced STL/OBJ/3MF
models from the browser and send single-colour jobs to the printer without starting them.

## Setting up the OrcaSlicer helper

1. Run OrcaSlicer in a container (or on the host) next to `orca/prints-estimate.py`.
2. Mount one shared folder into both containers and point Spooldog at it with `PRINTS_ESTIMATE=/estimate`.
3. Build your base profiles once with `python3 prints-estimate.py --build-profiles base.3mf`, then start
   the watcher (`python3 prints-estimate.py`).
4. To keep estimates on while disabling Send to printer (for example on a test copy), set `PRINTS_SEND=0`.

See [the slicer helper notes](development.md#the-slicer-helper-advanced) for how the folder queue works.

## Universal profiles and dynamic tuning

Instead of juggling dozens of rigid printer/nozzle/layer presets, Spooldog gives you **four universal profiles**
that adapt automatically across printers, nozzle diameters and layer heights:

| Profile | Default layer (of nozzle) | Walls | Infill | Supports | Best for |
|---|---:|---:|---:|---|---|
| **Draft** | 70% (`0.28 mm` @ 0.4) | 2 | 10% | Off | Quick test fits and prototypes |
| **Everyday** | 50% (`0.20 mm` @ 0.4) | 2 | 15% | Off | Daily prints, balanced speed and strength |
| **Strong** | 50% (`0.20 mm` @ 0.4) | 4 | 25% | Off | Functional and load-bearing parts |
| **Fine detail** | 30% (`0.12 mm` @ 0.4, `0.08 mm` @ 0.2) | 3 | 15% | Tree (organic) | Figures and detailed models |

Open **Tune** next to the profile picker in the viewer to adjust **nozzle diameter**, **layer height**,
**infill**, **walls** and **supports**. Spooldog calculates predictable math-driven settings automatically—line
widths (`1.125 × nozzle`, outer wall `1.0 × nozzle`, first layer `1.25 × nozzle`), first-layer height and
support Z distances.

Open **More settings** for tabbed OrcaSlicer controls (**Quality**, **Strength**, **Speed**, **Support**,
**Other**): wall generator (Classic/Arachne), wall order, seam position, ironing, elephant foot compensation,
top/bottom layers, infill pattern, speeds, support style/overhang angle/Z distances, brim, flow ratio,
temperatures, free-text notes and arbitrary `key=value` Orca overrides.

## Saved presets (and AI assistant API)

Click **Save as preset** (or **Update preset**) in the viewer's Tune panel, or manage saved presets under
**Setup → Print presets**.

Presets are also available over HTTP at `/api/presets` so an AI assistant with the `lists` permission can
build and refine presets from your print photos and notes:

- `GET /api/presets` — list the four universal profiles, saved presets, and allowed choices (pass `?resolve=<id>` to see the exact resolved OrcaSlicer settings dict).
- `POST /api/presets` — create a new preset (JSON body with `name`, `base`, any tuned fields, `extra`, and `notes`).
- `PATCH /api/presets/<id>` — partially update an existing preset (merges fields and `extra` overrides).
- `DELETE /api/presets/<id>` — remove a saved preset.
