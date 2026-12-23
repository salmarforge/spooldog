# Your first ten minutes with Spooldog

**New after version 1.5.0:** installing it as an app. The [nightly version](configuration.md#versions) has them first;
the stable version gets them with its next release.

Plain steps, in the order most people take them. Nothing here needs a printer.

## 1. Look around with the demo (two minutes)

Start Spooldog with `SPOOLDOG_DEMO=1` and no models folder (see the [quickstart](index.md#quickstart)). It builds a
made-up library inside its own cache folder and puts a small "Demo" label in the page header.

![Home page of the demo library](screenshots/home-phone.webp){ .phone }

- **Home** shows your categories, what was added this week and any loose files.
- Tap a category, then a project. A project is a folder with the models, pictures and notes for one thing.
- Tap a model to open the viewer: drag to turn it, pinch or scroll to zoom. The coloured 3MF in the Toys & Games
  category (Rainbow Stacker) shows how painted files look.
- **Queue** and **Printed** already hold a couple of made-up entries, so you can see how they look.
- The **catalog** page in the menu shows a big collection as cards with filters.

Nothing in the demo touches your own files, and it goes away when you stop using the demo setting.

## 2. Start with your own folder (three minutes)

Point Spooldog at a folder of models (`/models` in the Docker command). The first time you open the site, a
**welcome card** lists the top-level folders it found, with how many models and projects each holds.

![The welcome card on a new folder](screenshots/welcome-phone.webp){ .phone }

- **Use these folders as categories** turns each of them into a category in one tap.
- **Not now** hides the card for this visit; **Don't show again** hides it for good.
- Whatever you pick can be changed later in Setup.

Models that sit directly in the top level of your folder (not inside a folder) show under "New uploads" on Home until you file them into a category. Other loose files, such as a notes file, show under "Other files".

## 3. Setup: printer line and catalog starter (two minutes)

Open **Setup** (More, then Setup, on a phone).

![Setup](screenshots/setup-phone.webp){ .phone }

- The top card says what this install is set up with. The **Printer** line tells you whether a printer address
  is set. With none, it says so, and that is fine.
- **Suggest catalog rules from my folders** makes a first catalog: groups from your first folder level and
  subgroups from the second. Edit it afterwards; nothing in your library is moved or renamed.
- Below that you can rename categories, give them short labels and mark one as the place for figures.

## 4. Add files (two minutes)

Use the **+** button (Add files) and pick one or more models, or drop files into your models folder and refresh.
STL, 3MF and OBJ work, loose or inside zip, 7z and rar packs.

New uploads wait on Home under **New uploads**. To sort them, first make a category: **Setup**, then
**Categories**, **Add a category**, **Save categories**. Each upload then offers it as a button.

With `PRINTS_FILER=1` (set in the [Compose file](https://github.com/salmarforge/spooldog/blob/main/docker-compose.example.yml),
not in the quickstart command), an upload whose place is clear is filed by itself under a clean name, and the move
can be undone.

If you mounted the folder read-only, Spooldog only looks and never moves anything.

## 5. Install it as an app

In Chrome or Edge, use the install button in the address bar (on Android: menu, then Add to home screen). The app can
then open STL, 3MF, OBJ, STEP and G-code files with a double-click, or take them from Android's share menu, without
uploading them. Installing needs the site on **HTTPS**; on a plain http address the browser does not offer it.

## 6. With no printer

Leave the printer address empty. Then:

- The printer, camera and "send to printer" parts say plainly that no printer is set up, or stay hidden.
- Everything else works: browsing, search, the viewer, size and colour, collections, the catalog, the queue
  (as a to-print list with notes) and the Printed log.
- When you do get a printer, set `PRINTS_PRINTER_URL` to its address and the printer pages
  light up. Spooldog still never starts, pauses or stops a print; that button stays on the printer.

## 7. Where to go from here

- [The 3D view and AR](viewer.md): colours, size, looking inside a model.
- [The library](library.md): tags, moving, duplicates.
- [The queue](queue.md) and [filaments](filaments.md): what to print next, and whether you have the filament.

For the server side: [installing and configuring](configuration.md) covers filing rules, agents and every setting; [printers and cameras](printers.md) and [security](security.md) have their own pages.
