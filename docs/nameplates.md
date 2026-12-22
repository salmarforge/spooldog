# Nameplates

**New after version 1.5.0:** icons, screw holes and the lanyard slot, the QR code, pockets for magnets and NFC
tags, letter boldness and flush letters. The [nightly version](configuration.md#versions) has them first; the stable
version gets them with its next release.

Press **Nameplate** at the top of the page (on a phone, under **⋯**). Type up to three lines, pick two colours
from your spools and press **Preview** to see it in 3D. **Save to library** puts it in a folder called
Nameplates as a two-colour 3MF, which you queue like any model.

![The nameplate form: text, shape, how it hangs, icon and colours](screenshots/nameplate-form-desktop.webp)

## Make it yours

- **Shape** and **Hang it with**: rounded or oval, with a keyring hole, two screw holes or a lanyard slot.
- **Icon**: a built-in one, or your own simple SVG logo, left or right of the name.
- **QR on the back**: a link or a short note, printed into the back of the plate.
- **Pockets on the back**: room for magnets or a 25 mm NFC tag, up to two sizes. The plate grows when a pocket needs it.
- **Letter boldness**: thicker letters, for small text or a fine nozzle. Preview says when letters come out too
  thin.

![The finished plate in the 3D view](screenshots/nameplate-desktop.webp)

## Names for a whole class

Switch to **Many names** and type or paste one name per line, or choose a CSV file from a spreadsheet. A comma
starts the next line on the same plate. Pick the printer, and Preview lays them all out on as few beds as it can
and says how many it takes.

## Two colours with one head

- **Swap filament where the letters start** asks the slicer for a filament change at that height. Untick it if
  your printer has more than one head.
- **Flush letters (print face down)** sets the letters into the bottom of the plate, level with it. Both colours
  are then in the first layers, so this needs a printer that can print two colours in one layer.
