# Slicers and print profiles

Spooldog reads grams, print time and thumbnails straight from files you have already sliced (G-code and sliced
3MF files), with no slicer needed. Connect a slicer to also estimate unsliced STL/OBJ/3MF models from the
browser and, with the OrcaSlicer helper, send single-colour jobs to the printer without starting them.

## Option 1: OrcaSlicer helper (default)

OrcaSlicer is Spooldog's default slicer and the only one that handles automatic queue estimates and
**Send to printer**.

1. Run OrcaSlicer in a container (or on the host) next to `orca/prints-estimate.py`.
2. Mount one shared folder into both containers and point Spooldog at it with `PRINTS_ESTIMATE=/estimate`.
3. Build your base profiles once with `python3 prints-estimate.py --build-profiles base.3mf`, then start
   the watcher (`python3 prints-estimate.py`).

See [the slicer helper notes](development.md#the-slicer-helper-advanced) for how the folder queue works.

## Option 2: PancakeSlicer (extra slicer, or standalone estimates)

You can connect a self-hosted [PancakeSlicer](https://github.com/ZimengXiong/PancakeSlicer) container over
HTTP (`port 6868`) for browser-side estimates:

```yaml
services:
  pancakeslicer:
    image: zimengxiong/pancakeslicer:latest
    restart: unless-stopped
    ports: ["6868:6868"]
    environment:
      ORCA_WEB_PRINTER_NETWORK: lan
      # ORCA_WEB_BEARER_TOKEN: change-me
    volumes:
      - pancakeslicer-data:/data
```

Then set `PRINTS_SLICER_URL=http://slicer.lan:6868` on Spooldog (and optionally `PRINTS_SLICER_TOKEN` with a
`slice`-scoped token, plus `PRINTS_SLICER_PRINTER` such as a model name or saved library printer):

- **With the Orca helper also set up:** Orca stays the default for every estimate, automatic queue estimates
  and Send to printer. The viewer adds an **Also with PancakeSlicer** button to compare estimates side by side.
- **Without the Orca helper:** PancakeSlicer provides estimates for unsliced models. Send to printer stays off.

All PancakeSlicer environment variables are listed in [Installing and configuring](configuration.md#environment).

## Universal profiles and saved presets

Instead of juggling dozens of rigid printer/nozzle/layer presets, Spooldog gives you **four universal profiles**
that adapt automatically across printers, nozzle diameters and layer heights:

| Profile | Default layer (of nozzle) | Walls | Infill | Supports | Best for |
|---|---:|---:|---:|---|---|
| **Draft** | 70% (`0.28 mm` @ 0.4) | 2 | 10% | Off | Quick test fits and prototypes |
| **Everyday** | 50% (`0.20 mm` @ 0.4) | 2 | 15% | Off | Daily prints, balanced speed and strength |
| **Strong** | 50% (`0.20 mm` @ 0.4) | 4 | 25% | Off | Functional and load-bearing parts |
| **Fine detail** | 30% (`0.12 mm` @ 0.4, `0.08 mm` @ 0.2) | 3 | 15% | Tree | Figures and detailed models |

Open **Tune** next to the profile picker in the viewer to adjust the settings you actually care about:
**nozzle diameter**, **layer height**, **infill**, **walls** and **supports**. Spooldog calculates the
predictable math-driven settings automatically—line widths (`1.125 × nozzle`, outer wall `1.0 × nozzle`,
first layer `1.25 × nozzle`), first-layer height and support Z distances—and passes them to both OrcaSlicer
and PancakeSlicer.

Click **Save as preset** in the viewer (or edit presets under **Setup → Print presets**) to keep named
presets for combinations you reuse often.
