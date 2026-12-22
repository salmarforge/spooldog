# Filaments

**New after version 1.5.0:** the shared list, weighing, the Used up shelf, labels, costs, and exact grams for a
print that stopped part-way or had several colours. The [nightly version](configuration.md#versions) has them first; the
stable version gets them with its next release.

The Filaments page is your shelf: every spool with its colour, material and what is left. The list is a small
text file in your library, `Filaments.md`.

![The Filaments page: what is on each head, then the spools by material](screenshots/filaments-desktop.webp)

## Add a spool

Press **Add spool** and fill in what you know. Two shortcuts:

- **The shared list.** Turn it on in the form, type a maker, material or colour, and tap your spool: its colour,
  weight and temperatures are filled in. It is a public list, downloaded to your server, and off until you turn
  it on ([what it asks for](configuration.md#the-shared-filament-list)).
- **Another** on a spool starts a new one just like it.

## Know what is left

Give a spool its grams, and prints take theirs off by themselves. With a printer connected, a print that stopped
part-way takes off only what it really used, and a print in several colours takes each off its own spool. When
that can't be known, the print's log says so.

To set it straight, put the spool on a kitchen scale and press **Weigh**. Type what the scale reads: you see
what is left and how far off the count was.

Spools that are used up or running low are on the **Shopping list**. Used-up ones fold away under **Used up**,
with how long they lasted and **Buy this again**.

## Say which spool is on which head

With a printer that reports its filament, the page shows what is loaded and the spool it thinks that is. If it
is a guess, press **Change** and pick the right one. Spooldog remembers it until you change the spool.

## Label a spool with a code

Open a spool and press **Print a label**. You get a PDF or a picture with the colour, the name and a QR code, in
common label sizes or on paper to cut out. Scan the code with your phone and that spool opens, ready to weigh or
to put on a head. **As a two-colour tag** makes one to print in plastic.

The code opens the address shown in the box, so make sure it is the one your phone uses.

| Weigh it | Pick the spool on a head | Label it |
|:-:|:-:|:-:|
| ![The box to weigh a spool](screenshots/weigh-phone.webp) | ![Choosing which spool is on head 1](screenshots/head-phone.webp) | ![A label with a QR code](screenshots/label-phone.webp) |

## What a print costs

Type what you paid on a spool, and prints, queue lists and each month in the history show their cost, with
failed prints counted apart. Electricity and the currency sign are under **Setup → Print costs**. Where no price
is known, none is shown.

## With Spoolman

If you keep your spools in [Spoolman](https://github.com/Donkie/Spoolman), give its address under
**Setup → Spoolman**. The page then shows your spools from there. Prints and weighing are written back to
Spoolman, and marking a spool used up archives it there. If your printer already tells Spoolman what it used,
tick that box, so nothing is counted twice.
