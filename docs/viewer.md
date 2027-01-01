# The 3D view and AR

**New in version 1.6.0:** the layers of a sliced file, STEP files, and opening a file without adding it.

Tap a model to open it. STL, 3MF, OBJ and AMF files open in the browser, on a phone or a computer, also from
inside a zip, 7z or rar pack. Drag to turn it, pinch or scroll to zoom. The bar at the bottom has the rest.

![A model in the 3D view, with the Colour pane listing the spools on the shelf](screenshots/viewer-desktop.webp)

## One plate of a project

A 3MF with two or more plates shows **All**, **1**, **2** and so on above the model, with the slicer's picture of each
plate when the file has one. Choose a plate to see only what is on it. The size, the filament line and the estimate are
then that plate's, and Colour, Size and AR work on it. Colours you picked stay when you change plates, and the link
opens the same plate again. **Queue** takes the
plate you see; see [the queue](queue.md#a-project-with-several-plates).

## Paint it with your own spools

Press **Colour** and tap a spool: the model takes its colour. A model with several colours has one tab for each.
**File** puts back the colour the file came with. The colours go along when you add the model to the queue.

## Check the size

**Size** shows the model in millimetres and says whether it fits the printer's bed. Change the percentage or
type the height you want. **Next to** puts a familiar thing beside it, such as a credit card or a soda can, and
**Another model…** compares two of your own.

| In a spool you own | Size and bed fit | AR at real size |
|:-:|:-:|:-:|
| ![A model on a phone with a picker for each of its colours](screenshots/viewer-spools-phone.webp) | ![The Size pane: percentage, height in mm and whether it fits the bed](screenshots/viewer-size-phone.webp) | ![The AR sheet, with the files for iPhone and Android](screenshots/viewer-ar-phone.webp) |

## Stand it in your room

Press **AR** on an iPhone, an iPad or an Android phone. The model is made ready at the size and in the colours
you chose, then opens in the phone's own AR viewer, so you can stand it on your desk before you print it. A
model you put beside it under Size comes along. On a computer, AR offers the two files to download instead.

## Look inside

The **⋯** menu has more tools:

- **Section cut** slices the model along X, Y or Z. Drag the slider to move the cut.
- **X-ray** shows hollows and pockets through the walls.
- **Measure**: tap two points to read the distance, also on a cut face.
- **Front, Back, Left, Right, Top, Bottom** and **Iso** turn the model to that side.

![A planter cut in half, showing how thick its wall is](screenshots/viewer-cut-desktop.webp)

## Look through a sliced file, layer by layer

Tap a G-code file to see its print time, grams per filament, layer height and printer. **Layers** draws the
print itself: slide through it, use **Check first layer** to see what touches the bed, and
**Highlight supports** to see where supports go. Colours show the kind of line, or the filament.

![The layers of a sliced file, with its supports in pink](screenshots/layers-desktop.webp)

## STEP files

STEP files from a CAD program open too, with their own colours and parts, and with section cut, X-ray and
measuring. They are for looking at: to print one, export it from your CAD program as 3MF or STL.

![A STEP file with two parts in two colours](screenshots/step-desktop.webp)

## Open a file without adding it

Drop a model from your computer on the page and it opens here, straight from your device. Nothing is uploaded
until you press **Add to library**. [Installed as an app](first-run.md#5-install-it-as-an-app), Spooldog opens
files with a double-click or from Android's share menu.

## From the keyboard

| Key | What it does |
|---|---|
| `C` | section cut; again for the next direction |
| `X`, `M`, `S` | X-ray, measure, spin |
| `R`, `F` | reset the view, fit to the screen |
| `1` to `7` | front, back, left, right, top, bottom, isometric |
| `←` `→` | previous or next model in the folder |
| `Esc` | close the open tool, then the view |
| `?` | show these keys |
