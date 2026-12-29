# Nameplates and pet tags

**New in version 1.6.0:** icons, screw holes and the lanyard slot, the QR code, pockets for magnets and NFC
tags, letter boldness and flush letters.

## Make a tag for your pet

1. Press **Nameplate** at the top of the page (on a phone, under **⋯**). **Pet tag** is already chosen: a paw
   with a raised rim, pads in a second colour and the name across the big one.
2. Type the name. Under **Text on the back**, type a phone number.
3. Pick the size of the tag: cat or small dog, medium or large dog. The name is as large as the tag allows. When
   its capitals would be under 4 mm, the tag grows and the form says so.
4. Pick the shape, the font and the colours: a ready pair such as blue and white, or two of your spools.
5. Press **Save and queue**.

The tag stands beside the form (above it on a phone) in 3D and follows every key and slider at once. Drag it to turn
it, pinch or scroll to come closer, and press **Turn over** for the back. What you see is what is saved. Under it
are the outer size (press it to switch between mm and inches), the weight and, when your spools have a price, what
the filament costs.

![The nameplate form with a pet tag in 3D](screenshots/nameplate-form-desktop.webp)

Print the tag in PETG or TPU (PLA goes soft in a hot car), use a breakaway collar for a cat, and keep a cat's tag
under about 5 g.

![The finished tag in the 3D view](screenshots/nameplate-desktop.webp)

## Print it, or take the file with you

- **Save to library** puts a multi-colour 3MF in a folder called Nameplates, which you queue like any model.
- **Save and queue** does both in one press. With one head, the file asks the slicer for a filament change where
  the letters start, and the queued item's note says at what height.
- **Download** gives you the file without saving it:
  - **3MF, two colours**, for a slicer.
  - **STL, one piece**, for anything else.
  - **Press-in parts (ZIP)**: a plate with a recess and loose letters to print in another colour and press in. The
    recess is wider than the letters by the tolerance, 0.15 mm to start. These have square edges, and leave out the
    outline behind the letters, the rim and the inner field; turn a raised border off first.
  - **OpenSCAD**: the outlines, with the thicknesses as variables. The outer edge is square.

  The parts and OpenSCAD files are made for one nameplate at a time.

## Other things to make

**What are you making?** also offers a keychain, desk or door plate, badge and label. Each starts with sensible
sizes and shows the settings that matter for it; the rest are under **More settings**.

**Save as my style** keeps everything but the words, on that device, for **Use my style** next time. **Reset to
default** goes back to the starting values of what you are making.

## Make it yours

- **Font**: thirteen come with the site (plain, chunky, rounded, script, slab and handwritten), or use your own TTF
  or OTF file of up to 2 MB. Script letters are joined into one piece. A letter the font does not have is named,
  and nothing is built until you change the text or the font.
- **Letters are** raised, flush or cut in. Space between letters, a bigger first letter, and on a round plate a
  first line curved along the top.
- **Outline behind the letters**: a layer in a third colour under raised letters. With one head that is two
  filament swaps.
- **Text on the back**: up to four lines, cut in or flush, reading right when the tag is turned over. It goes
  beside a QR code or pocket when there is room; when there is not, the form says so.
- **Rim and inner field**: the design of a pet tag, and a tick away on the other kinds. The rim, name and base
  print in one colour and the field in the other, with two filament changes on one head. Letter heights follow the
  tag, and a single line of several words goes on two lines when that is bigger. Untick it for a plain plate. It
  is not used with flush or cut-in letters or with the outline that follows the letters.
- **Name in capitals**: on to start with for pet tags.
- **Shape**: rounded corners, oval, pill, circle, rectangle, bone, paw, heart, fish, cat's head, or an outline
  that follows the letters.
- **Size**: the plate fits itself to the name, or takes a pet tag height (cat and small dog, medium or large
  dog) or your own width and height. The letters shrink to fit, and the form says when they get too small.
  With a rim and inner field the height is the whole tag, ring tab and all. Without, on a bone, paw, heart, fish,
  cat's head or circle, it is the shape without its ring tab.
- **Hang it with**: a ring hole, two screw holes or a lanyard slot. **Where it fits best** puts the ring hole at the end
  of a plain plate, and in a round tab of its own on top of a bone, paw, heart, fish, cat's head or circle. Or pick the
  place, width and distance from the edge yourself.
- **Thickness, padding, corner radius**, a **rounded or bevelled outer edge** and a **raised border** in the
  letter or plate colour. A border needs the letters on top, and with one filament swap it prints in the
  letter colour.
- **Icon**: a built-in one (the waves say the tag has an NFC chip), or your own simple SVG logo, left, right, above or below the name.
- **QR on the back**: a link or a short note, printed into the back of the plate.
- **Pockets on the back**: room for magnets or a 25 mm NFC tag, up to two sizes. The plate grows when a pocket needs it.
- **Letter boldness**: thicker letters, for small text or a fine nozzle. The form says when letters come out too
  thin.


## Names for a whole class

Switch to **Many names** and type or paste one name per line, or choose a CSV file from a spreadsheet. A comma
starts the next line on the same plate. Words after `|` go on that plate's back (`Biscuit | 555-0142`); a CSV file
can also have columns headed **Name** and **Back**. The view shows the first name. Pick the printer, and **Show all plates**
lays them all out on as few beds as it can and says how many it takes.

## Two colours with one head

- **Swap filament where the letters start** asks the slicer for a filament change at that height. Untick it if
  your printer has more than one head.
- **Flush** letters (printed face down) sets the letters into the bottom of the plate, level with it. Both colours
  are then in the first layers, so this needs a printer that can print two colours in one layer.
