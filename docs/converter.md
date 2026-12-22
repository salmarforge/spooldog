# Convert a project for your printer

**New after version 1.5.0:** PrusaSlicer projects, choosing which plates come along, and the grouped list of
what was left out. The [nightly version](configuration.md#versions) has them first; the stable version gets them with its
next release.

A 3MF project from someone else is set up for their printer and their colours. **Convert for my printer** makes
a copy for yours. The original stays as it is.

![Each colour of the project with the spool it will get](screenshots/convert-desktop.webp){ .narrow }

1. Open the 3MF, press **Queue** and then **Convert for my printer**. (The first tap on Queue adds the model to
   the queue; the second opens the pane.)
2. Look at each colour. Spooldog suggests an open spool of the same material, by colour and finish. Pick another
   one, or **Keep the original colour**.
3. Press **Convert**, then **Open the copy**. It is saved beside the original, with your printer's name in its
   name.

Anything that could not be carried over is listed after converting, with the reason and the old value, so you
know what to look at in your slicer.

The colours are put on your printer's heads in order, and colours no object uses are left out, so a project made
for a printer with eight colours can fit one with four heads. If it uses more colours than you have heads, a
note says so and your slicer asks you to merge some.

**What it reads.** Projects from OrcaSlicer and the slicers built on the same format, such as Bambu
Studio, and from PrusaSlicer. When a project has several plates, you can leave some behind.

**What it needs.** The printer's own settings come from the profiles of the [OrcaSlicer helper](slicer.md).
Without it the colours are still changed, and each one says to pick a profile in your slicer and check the
temperatures.
