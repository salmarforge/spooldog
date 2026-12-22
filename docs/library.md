# The library

**New after version 1.5.0:** moving files and folders, Find duplicates, similar models, choosing the picture of
a card, descriptions, versions, Delete and go to next, opening a dropped file first, and new files showing up by
themselves. The [nightly version](configuration.md#versions) has them first; the stable version gets them with its next
release.

Your library is a plain folder. A top-level folder is a category, a folder in it is a project, and what you see
in Spooldog is what is on disk. Tags, collections and pictures you choose are kept in Spooldog's own data
folder, never in your files.

![A category: its catalogs and projects as cards](screenshots/library-desktop.webp)

## Add files

Press **Add files** (**+** on a phone), or copy files into the folder yourself: a new file shows up within about
a minute. An upload waits on Home under **New uploads** with the place it seems to belong. With automatic filing
on it moves there by itself when the match is clear, and Undo takes it back ([Setup](setup.md)).

A single model dropped on the page opens in the 3D view first, without uploading it. **Add to library** keeps
it.

## Find a model

- **Search** looks at names, folders, tags and descriptions, and inside packs. It also knows `tag:easy`,
  `creator:maple`, `licence:cc-by` and `sell:yes`.
- Above a folder you can sort, show **printed**, **never printed** or **failed** models only, and use
  **Flat view** to see everything under the folder at once.
- **Filters** narrows by file format, and by [what you can print now](queue.md#can-i-print-this-now).

## The menu of a card

Press and hold a card, or right-click it on a computer. **Select** picks several cards to change together.

- **Tags…** gives a model, a folder or a pack its own words. A folder's tags count for everything in it. The
  same box holds a model's description.
- **Creator and licence…** notes who made it, under which licence, and whether prints may be sold.
- **Hide** takes it out of sight without touching the file. The eye button at the top shows hidden things again.
- **Change picture…** picks what the card shows: one of the model's pictures, a photo of your print, or a
  picture from your device. On a computer you can also drop a picture on the card.

## Move files and folders

Choose **Move to…** on a card, on a selection or in the 3D view, and pick a folder. The likely places come
first, and **New folder here** makes one. Tags, collections, the queue and the print history go along. **Undo**
puts it back.

![The Move to box with likely folders first](screenshots/move-desktop.webp)

## Delete

A deleted file goes to the library's `.trash` folder and stays there for 30 days. Undo is offered right away;
after that you can still take it out of that folder yourself. **Delete and go to next** in the 3D view's menu
clears out a folder quickly. A file that is in the print queue is not deleted: Spooldog tells you so first.

## Collections and catalogs

- A **collection** is a list of favourites across folders. Press the star in the 3D view, or
  **Add to a collection…** in a card's menu. Collections can hold other collections.
- A **smart collection** fills itself: set Filters the way you want and choose **Save as smart collection…**
- A **catalog** shows a model made of several files as one card, with its parts, notes and print history on one
  page. Packs with two or more models are catalogs by themselves.

## An original and its versions

A converted copy, a new version you add and a nameplate saved again under the same name are linked to the file
they came from. The original's card counts its versions, and a version says what it was made from. For other
files choose **Made from…** in the card's menu and pick the original.

## Find duplicates

**Setup → Library scanning → Find duplicates**, then **Analyze**. Nothing is moved or deleted until you ask.

![The Duplicates page with a pair to review](screenshots/duplicates-desktop.webp)

- **Exact copies** and the same model saved as another file are listed with a suggestion which one to keep.
  **Keep recommended** moves the others to the trash in one go, with Undo.
- **Needs review** shows look-alikes one pair at a time: a model that was turned, scaled or moved on the bed.
  These are never picked for you. Say which to keep, **Skip**, **Not duplicates**, or **Link as versions** to
  keep both.
- Whole folders and packs are compared too: two folders with the same models, or a pack beside its own unpacked
  folder.
- Copies in extra, read-only folders are listed, never offered for the trash.

## Similar models

Once Find duplicates has run, **Similar** in the 3D view shows the closest models by shape, and a project's page
ends with a row of them. The comparing happens on your own server.
