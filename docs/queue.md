# The print queue

**New in version 1.6.0:** Can I print this now, the check before you print, the PDF sheets, costs, the Print
again sheet and the wish page.

The queue is your list of what to print next: which model, how big, how many, in which colours. It never starts
a print. You do that at the printer.

![The queue: what prints now, and what is next with time, grams and cost](screenshots/queue-desktop.webp)

## Put something in it

Open a model, set its colour and size, and press **Queue**. One tap adds it. Press **Queue** again for copies, a
note and the print profile. On the Queue page you can drag items into order, give them a priority, and make more
lists, each with a due date; a list says when it will be ready.

When a print is over, press **How did it end?** and choose Printed, Failed or Cancelled. Only Printed counts as
a copy done. **+1** and setting an item to Printed also take the print's grams off its spool; **−** or
setting it back gives them back. With a [printer connected](printers.md) this happens by itself.

## A project with several plates

Each plate of a 3MF project can be a print of its own, with its own colour, size, time, filament and done mark.

- [Choose a plate](viewer.md#one-plate-of-a-project) and press **Queue**: only that plate is added.
- With **All** chosen, **Queue** asks once: each plate as its own print, or the whole project as one.

**Send to printer** slices only the item's plate, so a plate in one colour can be sent even when the project has
several. **Convert for my printer**, opened from a plate, has only that plate ticked.

![Two plates of one project in the queue](screenshots/plates-queue-phone.webp)

## Can I print this now?

Every model says in its 3D view whether the loaded spools will do, whether a spool on your shelf will, or which
colour is missing and how many grams. To ask it for a whole folder, open **Filters** and choose
**With what's loaded**, **With spools I have** or **Missing something**. Grams marked "estimate" are worked out
from the shape; a sliced file gives the real figure, and so does the queue for a model that is in it. With several
colours the line says when the filament wasted on colour changes is not counted.

![A folder filtered to what the loaded spools can print](screenshots/canprint-desktop.webp)

## A check before you print

The Queue pane says in a line when something looks wrong: too big for the printer, loose pieces floating in the
air, walls too thin for the nozzle, a size that looks like inches or metres, or very little touching the bed.
Tap a line to see where. It only warns. Nothing is changed or held back.

![Three floating pieces marked on a model](screenshots/check-desktop.webp)

## Take the list to the printer

Each list has **CSV** and **PDF** at the top. The PDF is a sheet to print: the models with their pictures,
copies done and left, time and grams still to go, and the due date. **Printed → History by day** offers the same
for the last 30 days.

Names in Latin, Greek and Cyrillic letters print as written (a few Latin accents are left off). Other alphabets,
such as Chinese, show as [...] with a note at the foot of the page.

## Print it again

The **Printed** page keeps each finished model with its settings, photos and notes. **Print again** shows how it
went last time and what is left on the spool, before you queue it.

![The Printed page: each print with its photos, note and cost](screenshots/printed-desktop.webp)

## Wishes from others at home

A page of its own where others browse, tap a model, pick a colour, add their name and press
**Please print this**. Each wish waits at the top of your queue until you press **OK, queue it** or **No**. They
follow it on the same page: asked, in line, printing, done. They can change nothing else.

| They ask | They follow it | You decide |
|:-:|:-:|:-:|
| ![Asking for a gnome in green](screenshots/wish-ask-phone.webp) | ![The wish page with one wish asked](screenshots/wish-page-phone.webp) | ![The wish at the top of the queue](screenshots/wish-queue-phone.webp) |

Switch it on under **Setup → Wish page**, which also shows its address. It uses a port of its own, 8081, so
publish that beside the site's: `-p 8081:8081`, or a line under `ports:` in your Compose file
([details](configuration.md#the-wish-page)). Give others only that address: the main site has no password.
