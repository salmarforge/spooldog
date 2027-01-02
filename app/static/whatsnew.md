# What's new

## 2027-01-02
### Improved
- **The queue fits more on a phone**: each card is shorter, with its buttons in two rows.
### Fixed
- **A queued plate shows its own picture**, in the queue and in the print history, instead of the whole file's.
- **Closing or deleting a collection no longer brings back the one you just left**, or the one you just deleted.
- **One queued or printed plate no longer passes for the whole project**: the card names the plate, its menu still adds the whole file, and a plate that is gone from a replaced file is said so.
- **The printed queue and print history show a plate's own picture** too, and say which plate it is.

## 2027-01-01
### New
- **Look at one plate of a 3MF project.** When a file has two or more plates, pick one above the model: you see only that plate, with its size, filament and estimate, and the link keeps the choice.
- **Queue and print one plate.** Each plate of a project can be its own print with its own colour and done mark, and Send to printer takes a one-colour plate.
### Fixed
- **A long folder name no longer pushes the folder path out of reach with a mouse**: it takes two lines, and the folders above it can be clicked.
- **On the Printer page, the left side scrolls by itself**, so the time-lapses are in reach without going to the end of a long print log.
- **Download with Many names on** offers only the files it can make, without the press-in parts and OpenSCAD.
- **On a tablet held sideways, Add files is no longer hidden** when a file's details are open, and the folder path stays in view.
- **Hide and Cancel for selected cards no longer sit under the details panel.**

## 2026-12-31
### Fixed
- **A designed tag with a QR code or pocket** that fits its text now grows until there is room, on every shape, and each change shows without the long wait.
- **Press-in parts say that flush text on the back has to be painted**, as it is cut into the plate and has no loose letters.
- **The toes of a small paw** no longer touch a raised border. Where the border leaves no room for them, they are left out.
- **A logo drawn with arcs or smooth curves** can now be used on a tag.
- **A logo whose colours are set by a style class** no longer turns an outline into a solid shape.
- **A logo file with no size written in it** has smooth curves.
- **Typing a name with your own logo on the tag** no longer sends the logo again at every key.
- **The public demo takes your own logo** for a tag; nothing of it is saved.
- **“Use my style” no longer puts a spool's link on a pet tag.**
- **When a QR code does not fit on a tag, the message now says what to change.**

## 2026-12-30
### Fixed
- **A tag no longer fails with "This shape could not be built"** for a long name in a script font, a long text on the back, or a ring hole at the left of a small designed tag.
- **Two top corners** now gives two separate holes that stay on the plate, also for a one-letter name or on a pill or oval.
- **The smiley picture** can be used on a tag.
- **Ring holes on a very wide oval tag** keep enough plate round them.
- **A strap slot no longer cuts into the toes of a paw or the top of a heart**, and a name no longer runs onto a paw's toes.
- **Magnet and NFC pockets and the text on the back** no longer break through the edge of a fish or heart.
- **With Padding at 0** the letters stop just short of the edge, so press-in parts can be made.
- **A pack swapped for another with the same date shows its new contents** without a restart.
- **Some SVG logos for a tag kept the site busy for ever.** A logo that cannot be read now says so at once.
- **A logo from Figma or Inkscape** no longer turns into a solid square or gets its holes filled, and small logos have smooth curves.
- **Typing a name with your own logo on the tag** no longer stops with "Too many requests".
- **A tag made from a name with half an emoji or a hidden mark in it**, as a pasted list can hold, can now be saved.
- **A long list of detailed tags** needs far less memory to make, and one that is too much for one go says so.
- **Two people using the same font file at the same moment** both get it.
- **A tag that cannot be saved says why:** the disk is full, a file is in the way of the folder, or the tag has to be made again.
- **What you typed for a tag survives a reload** of the page, also when a phone reloads it after you were in another app.
- **A spool's QR code stays off your pet tag** when you go from a spool's two-colour tag to Pet tag.
- **The QR code and pocket hints say when a tag grows:** with a set size it stays that big.
- **No dead Turn over button** in a browser that cannot show 3D.

## 2026-12-29
### New
- **Move the text on the back of a tag:** turn it over and drag the text where you want it. It stays on the tag and off the ring hole.
- **Pet tags that look like real tags:** a raised rim, a second-colour field or paw pads, a ring hole in its own tab, a name that fills the space, ready colour pairs and an NFC waves picture.
- **Download a nameplate or pet tag** as a two-colour 3MF, one STL, press-in parts or an OpenSCAD file.
- **Save and queue** a tag in one press, with the filament change height noted for a one-head printer.
- **Pet tags and nameplates in live 3D:** the tag changes with every key and slider. Turn it with your finger, or press Turn over for the back. What you see is what is saved.
- **A live preview for nameplates and pet tags:** front and back follow every change, with the size in mm or inches, grams and filament price.
- **Start from what you are making** (pet tag, keychain, door plate, badge or label), pick fonts and shapes by their looks, and save your own style.
- **Each pet's own back text** in Many names, after a | or in a CSV column headed Back.
- **Nameplate and tag lettering:** twelve more fonts or your own TTF or OTF file, letters raised, flush or cut in, with spacing, a bigger first letter, a curve on round tags and an outline in a third colour.
- **Text on the back** of a nameplate or tag, up to four lines, such as a phone number.
- **More icons for pet tags:** bone, fish, cat, dog, crown, bow, moon and lightning, also above or below the name.
### Improved
- **With a mouse all shapes and fonts of the tag maker are in sight at once**, with nothing to scroll sideways.
- **A pet tag in a few taps:** name, shape, size, colours, font and the back text are all in sight, shapes are shown as small pictures of the real designs, and everything else is under More. Letters too thin to print are thickened for you.
- **The ring hole of a bone, paw, heart, fish, cat's head or round tag** sits in its own tab instead of cutting through the shape, and the paw has toes.
- **The manual starts with making a tag for your pet**, with new pictures.
### Fixed
- **A queue file edited by hand into the wrong shape** no longer breaks the queue page; a copy of it is kept when the queue is next saved.
- **A sliced file with a blank filament colour** now shows the other colours on the right slots.
- **Adding a file to the queue just after it was moved** now says where it went.
- **Comparing models:** one that fails to load after you have moved on no longer hides the next model's loading bar.
- **Back over a spool's form** now closes only the label box, and what you typed in the form stays. A question such as removing a spool no longer stays on screen after Back.
- **A tap beside the Tags box** saves a tag or description you had typed instead of throwing it away.
- **A very large plate that follows the letters builds faster** and needs far less memory.
- **A restore can be taken back whole:** the backup made just before it also holds the time-lapses and pictures it writes over.
- **Backups keep what you set aside** ("Not a catalog", ignored scan issues) for folders whose name ends in Token or Secret.
- **A backup file damaged in the middle says so** instead of "Something went wrong".
- **Convert works for a file with a very long name**, by shortening the name of the copy.
- **The look-only demo names the spool for each colour of a file** in the 3D view again.

## 2026-12-28
### New
- **Pet tags:** nameplates can be a bone, paw, heart, fish, cat's head, pill, circle or follow the letters, in a pet size or your own, with the ring hole where you want it, a raised border and a rounded or bevelled edge.
### Fixed
- **A damaged queue or collections file is kept beside the new one** instead of being written over by your next change.
- **A full disk no longer empties the filament list**, and the site says the disk is full.
- **A filament list saved by a Windows editor shows its spools** instead of an empty or broken page.
- **A data folder that can't be written still shows your saved queue**, not an empty one.
- **An empty or mistyped number setting no longer stops the site from starting.**
- **The arrow keys and buttons in the 3D view step on while a model is still loading**, and past one that would not load.
- **Measure is off again when you go to another model.**
- **The list of keyboard shortcuts keeps the arrow keys** from changing the model behind it.
- **A right click while measuring places no point.**
- **Clearing the compare search no longer brings the old matches back.**
- **A 3MF saved in inches or another unit gets a fresh print estimate**, not the far too small one worked out before.
- **AR of a model whose triangles are all flat says what is wrong with the file.**
- **A message address with a mistyped host name says it could not be reached.**
- **A wrong address under `/api/` answers “not found”** instead of the page.
- **A very long file name stays inside messages and boxes** instead of running off the side.
- **With the server out of reach, Catalogs and Approvals say they could not be loaded**, not that they are still being indexed or that nothing is waiting.
- **Messages and photo notes use the width of a phone**, not half of it.
- **A lost connection says the server did not answer**, not "Failed to fetch".
- **A photo that will not load says so**, with its note shown once.

## 2026-12-24
### Fixed
- **One oddly filled spool in Spoolman no longer drops the page to your filament list.**
- **A send that the slicer helper loses says within about half a minute that it did not go out**, and can be sent again.
- **Adding a tag to a file that has 40 already says why it was not added.**
- **A layer height the nozzle can't print changes to the one that is used** in the OrcaSlicer settings.
- **A cut-off STL says part of the model is missing.**
- **A file with no model in it says just that**, when opened and in the duplicate search.
- **Back from a folder to your search results lands where you were**, not at the top.
- **An added folder whose drive is gone says the drive or share is not there**, not that it was moved or renamed.
- **A G-code file that says nothing about its print says so**, beside its size.
- **“Keep what the files say” no longer claims to have saved** when nothing changed.
- **A job with no color and no listed spool reads “head 1” once**, and its file is no longer named after the head.
- **A time-lapse that breaks off is closed where it stopped.** After a power cut it could gain a picture hours later, or run on into the next print of the same file.
- **A tag you typed is kept when you press Done.** It was dropped unless you pressed Add first.
- **The same wish sent twice is one wish.**
- **The wish page says when there is no connection**, and loads the models once it is back.
- **A catalog shows a file once**, even when it was listed twice.
- **A 3MF saved in inches or another unit shows its real size.** It was read as millimetres, so size, estimate and AR were far too small.
- **A mirrored copy is named “Mirrored” among duplicates** where the shape shows it, not as a turned one. The next search reads every model once more.
- **A size past the limits shows what was used.** The box kept the typed number while the model was held at 1 % or 2000 %.
- **An OBJ file written with tabs or indents opens** and can be compared, not “no faces”.
- **Empty files are no longer listed as copies of each other.** The duplicate search names them as empty.
- **AR works for very large models.** A model with millions of triangles opened in the viewer but could not be made into an AR file.
- **The print log no longer looks empty while the printer is silent.** It keeps what it had, or says it could not be read, and fills in when the printer answers again.
- **A stopped print no longer shows the whole file’s grams** in the history when the printer did not say how much it used.
- **Large phone pictures can be a model’s own picture**, and one that is still too large now says so.
- **A see-through picture added as a reference photo** gets a white background instead of a black one.
- **A file that cannot be drawn shows no tools.** The panel kept the last model's size and spools.
- **Comparing two models, the spool line follows the one you pick.** It stayed on the first. Back on a file opened from your device, its own name and download show again.
- **The ⋯ menu in the 3D view closes when you press elsewhere.** It stayed open over panels and the next model.
- **An assistant can no longer empty a note by leaving it out**, and copies of 0 or 2.7 and other wrong values get a plain answer.
- **A folder cannot be queued as a print job.** An assistant could add one that nothing could print.
- **A job you mark printed while it is being sent stays printed.** It went back to “On the printer”.
- **Filing the same upload twice at once no longer says something went wrong.**
- **Naming a preset can be cancelled without losing your settings.** Escape in the name box also closed all the OrcaSlicer settings.
- **Back closes the OrcaSlicer settings.** They stayed open over the page.
- **A folder just added shows its files.** Setup said “0 files” and “Up to date” before it had read it.
- **A broken AMF file says it may be damaged**, not where the reader stumbled.
- **A folder or a search no longer waits for the pictures of the page before.** While pictures were being drawn for the first time, the next page could show grey boxes for many seconds.
- **The history's rows add up to their day.** Several copies of a print showed the time and grams of one beside the cost of all; the Printed page now says “each”, and the PDF shows the same cents as the site.
- **“Done about” in the queue counts the copies still to print**, not the ones already done.
- **Setup keeps what you typed when you leave and come back**, also in the other agents when you save one. If its lists changed on another page meanwhile, it shows those.
- **“Back up now” does what is ticked.** Ticking “With time-lapses” without saving first was undone by the button. The restore window also says that time-lapses here now stay.
- **A long folder whose next part does not load asks again when you scroll**, not without end.
- **Inch and foot marks print on list and history PDFs.**
- **A file that is gone offers nothing to queue.** Its 3D view kept the buttons and the star.
- **The details panel keeps its picture.** With much to show, it was squashed to nothing.
- **A second upload of the same name is named as saved.** The message gave the old file's name.
- **Head spool, picture, text and video boxes close with their page.** After Back they stayed open over the page before.
- **A print you marked keeps what you said.** One changed to failed stays failed when the printer's job is read, and one noted with “How did it end?” is counted once.
- **A spool cannot hold more than its size.** The spool form says so and saves nothing until the grams left or the size is corrected.
- **The Source link box looks like the others**, and a folder's catalog suggestion reads more clearly.
- **Greek and Cyrillic names print on spool labels.** They came out as empty boxes; a letter no font has now shows as “?”, and the dialog says so.
- **Setup keeps the other cards.** Saving one threw away what you had typed and not yet saved in another.
- **Setup names a category it cannot save.** One typed twice or with a “/” no longer goes unsaved under “Categories saved”.
- **An empty Printed page without a printer** no longer promises camera photos.
- **Back from a spool returns to your filament list.** From the spool form or the shopping list it left Filaments.
- **Tag, creator and catalog boxes close with their page.** After Back they stayed open over the page before.
- **A search with tags says when the words found nothing.** It blamed the tags.
- **Round card buttons and catalog filters look right on touch.** The + and × were stretched into ovals, and the words in the filters sat at the top.
- **A copy marked with +1 is not counted again when the printer's job is read.** It added a second copy and took the grams off the spool twice.
- **A replaced file gets a new estimate.** A queued job kept the old file's time, grams and cost.
- **Search results have no folder buttons.** Rename, Move and Delete of the folder behind them stayed in the header.
- **Letters stay on an oval plate with a lanyard slot.** On that nameplate they could run off both ends.
- **A long list name fits its PDF.** The title ran off the right edge of the page.
- **Duplicates buttons work after a move.** After files went to the trash, the other Keep and Move buttons stayed greyed out until you reloaded.
- **Back closes a question with its page.** A restore or delete question stayed open over the page you went back to.
- **Setup keeps what you typed.** A preset without a name, or a library without a folder, vanished under a “saved” message, and a half-typed electricity price took the old one away.
- **The shortcuts box closes when the page changes.** It stayed up over the next page and took your clicks.
- **One folder reads right in the welcome.** It said “1 folder is now categories”.
- **A found file shows its format and size.** Its details, opened from a search, gave the folder as the format and no file size.
- **Ticked files that left the page are counted.** After a new search the selection bar said how many were ticked, but not that some were no longer listed.
- **A missing folder has no folder buttons.** The page for a moved or renamed folder still offered Rename, Move and Delete.
- **Folders stay in name order.** In a folder's grid, one holding only a zip or pictures could drop to the end.
- **History counts every copy.** When one copy was marked with "How did it end?" and the rest with +1, the queue said 3 of 3 and History counted 1.
- **The estimate for several copies reads right.** "Each" stood after the finish time, which is for all of them.
- **The queue fits a phone with several lists.** The List menu ran off the card, and a long note showed half of a fifth line.
- **History by day reads in order on a wide screen.** A month's heading sat beside the days of another column; it now runs across the page.
- **Back closes the Convert sheet and a G-code file's sheet with the page.** They stayed open over the page you went back to.
- **The measure hint starts over.** After a cut, another model or a second model removed, it still said to tap again for a new measurement.
- **Zooming while you measure adds no point.** Two fingers on the model could set one by mistake.
- **Comparing on a phone keeps its close button.** With two names side by side, the ✕ slid off the screen.
- **Folder counts are right at once.** For a few seconds after you moved or deleted files, a folder's count and its sorted or flat view still showed them.
- **Backup times are in your own time.** When the server's clock was in another time zone, the times of your backups were off.
- **+1 and the status menu take filament off the spool.** They marked a copy printed and left the spool as it was. Taking the mark back gives the grams back.
- **A double tap on Done records printer care once.**
- **A missing colour is named in words.** "No spool near this colour" showed a code.
- **Long spool names read whole in the 3D view's colours.**
- **A red model is queued with your red spool.** A file painted in pure red was listed as "file colour" when you added it to the print queue, although an ordinary red spool was there.
- **Code words read right.** What's new and Help showed the marks around some of them.
- **Sorting a folder keeps everything in it.** With any sort but Name A-Z, zips without models, pictures and other files vanished, and a folder with only a zip said it had no models. Flat view in such a folder shows them too.
- **The selection bar reads right.** On a phone its button names spilled over each other; on a desktop the number selected was cut to a single character.
- **An empty library keeps its Add button.** After "Not now" on the welcome card, Home stayed blank until you reloaded it.
- **Try asks for a name.** In Setup, pressing Try with the box empty did nothing.
- **A wrong names file is refused.** A spreadsheet renamed to .csv filled a nameplate list with gibberish. It now says it is not a text file. A project with a cut-off settings part also says it is damaged, without the programmer's message.
- **Fine models open in the layer view on a phone.** A sliced file made almost wholly of very short lines was refused as having too many. Its curves are now simplified until it fits.
- **A model too big for the printer says so.** "Can I print this" called it ready or on the shelf and only the queue warned.
- **Wish colours are ones you have.** The wish page also offered spools that are only on the wishlist.
- **The label sheet closes with its page.** After Back it stayed open over another page.
- **A long colour name is whole on the wish page.** It stopped mid-word and squeezed its colour dot.
- **Greek and Cyrillic names on PDF sheets.** A list or model named in these letters printed as question marks. It now reads right. Letters the sheet still cannot draw, such as Chinese, show as [...] with a line at the foot of the page saying so.
- **Many names swap filament on every plate.** A list of nameplates that took more than one plate had the filament change on the first plate only, so the others came out in one colour. If you saved such a list before, open Nameplate and save it again.
- **A QR code fits behind a short name.** "Sam" with a link or with a magnet pocket beside the code was often refused for lack of room. The plate now gets as big as the code needs, and a keyring or screw hole stays at the end of the plate.
- **Back from a nameplate preview.** The Back button of the browser or the phone returns to the form you were filling in, not to Home.
- **Links in Help go to the right part.** A link to one part of a page, such as the wish page in Install and configure, opens there and not at the top.
- **List names keep their letters.** A list's PDF no longer shows ł, đ or ı as a question mark, and its PDF and CSV files are saved under the list's own name in any alphabet.
- **A new library takes its first spool.** "Add spool" answered "Could not read Filaments.md" when there was no spool list yet, or after your only spool was removed. The first spool now starts the list.
- **One odd number can't break the queue.** An estimate with something other than a number in it, sent by a helper or a script, stopped the Queue and the history from loading. Such a figure is now left out.
- **No broken picture while printing.** With a printer whose camera gives no picture, the line on Home shows the print without one.
- **Long spool names wrap.** On a phone they ran under the Weigh button.
- **Convert says when a pause or colour change is left out.** Pauses, colour changes and custom G-code set at a height don't come along in a converted copy. The list now names each one with its height, so you can add it again in the slicer and don't miss the magnet or nut that goes in there.
- **Your spool choice stays when you choose plates.** In Convert for my printer, ticking a plate or picking another printer put back the suggested spools. What you picked now stays.
- **More files open straight from your device.** 3MF files from some CAD programs were called too big, a slicer's modifiers and support shapes showed up as part of the model, and an STL with a wrong number in its header didn't open.
- **The layer view starts with the whole print in view.** On a phone the first print you opened was cut off at the sides until you pressed Reset view.
- **A damaged file says it is damaged.** The 3D view and the converter showed a programmer's message instead, and a model with a few broken faces now opens without them.
- **A restored backup brings back your extra library folders.** They stayed away until the site was restarted, and changing them in Setup before that lost them for good. The same goes for a paused scan and the scan issues you ignored.
- **A restore keeps the key of your AI address.** Restoring a backup threw it away, so suggestions stopped until you typed it again.
- **One file with a damaged name can't close a folder.** A file name from an old computer with letters the site can't read made its whole folder fail to open. The file is now left out and listed under scan issues, and such files inside a pack open as usual.
- **Search finds accents in names from a Mac.** "étui" did not find a file called étui when a Mac had written the name.
- **A damaged pack says so in plain words** when you open it.

## 2026-12-23
### Fixed
- **A tree stands the way it prints.** Send used to turn a cone-shaped tree onto its tip, standing it upside down and balanced on a point. It now keeps it standing on its trunk and puts tree supports under the branch undersides. Anything that does need turning still turns, onto a side that really touches the bed.
- **A folder's picture shows the model.** A folder or category cover taken from a slicer's picture of a whole bed is now cut around the model it shows, at the size of the tile, instead of a model too small to see. A cover made the old way is replaced.
- **Card names end at a whole line.** A long name in a card stops at the end of a line instead of cutting a line in half.
- **A multicolour model's grams no longer read as the whole need.** "Can I print this now?" uses the queue's figure when there is one, at any size, and says when colour-change waste is not counted.
- **A red model finds your red spool.** "Can I print this now?" could say red was missing when a file painted in pure red met an ordinary red spool.
- **A renamed or removed file no longer leaves a failed picture behind.** Recently printed, the list of filed uploads and other places that still name it show the plain model icon.
- **One count for the queue.** The Queue tab, Up next on Home and the folder cards now all count what is still to print, including the one on the printer; printed and parked items no longer add to a folder's number.
- **A first upload reads right.** The welcome card no longer says your library is empty beside the files you just added, it names the + button you see on a phone, and the message after an upload only asks you to pick a place when there is one.
- **Times read the same way everywhere.** The queue, the printer, the history and messages now use your browser's 12- or 24-hour clock, and say today, tomorrow or the weekday in the same way.

## 2026-12-22
### New
- **Magnets and NFC tags in a nameplate.** Under Pockets on the back, pick round or block magnets or a 25 mm NFC tag, up to two sizes. The preview shows them on the back, clear of the name, the holes and the QR code, and the plate gets bigger or thicker when a pocket needs the room.
- **Convert PrusaSlicer projects, and choose which plates come along.** "Convert for my printer" now takes PrusaSlicer projects too, with their places on the bed, several beds, parts, modifiers, colours and painting. In any project with several plates you can leave some behind. What can't be carried over is listed, and the original is never changed.
- **An original and its versions know each other.** A converted copy, a new version, a nameplate saved again under the same name and a file an assistant makes are linked by themselves; for the rest pick "Made from..." in a card's menu or the 3D view, or "Link as versions" in Find duplicates. Cards, search and the 3D view lead from one to the other, across folders and read-only libraries, with Undo.
- **Spooldog as an app.** Install it from Chrome or Edge and it can open STL, 3MF, OBJ, STEP and G-code files from your computer or Android's share menu in the 3D view, without uploading them. A single model dropped on the page opens the same way, with Add to library.
- **AI helps file an upload nobody could place.** With AI suggestions on, a new upload that filing can't place gets a suggested folder or new project and a few words why, on Home and in Approvals. Approve or deny it, and Undo takes it back.
- **Spools keep count of what a print really used.** A print that stops part-way now takes off only what it used, and a print in several colours takes each colour off its own spool, the one you said is on that head first. The log says it: "Stopped at layer 48 of 120: 31 g off matte black, 4 g off white". When it can't be known, the log says so and you can weigh the spool. A finished print you mark as failed keeps its grams off, because the filament was used.
- **Can I print this now?** Every model says, in its 3D view and in the side panel, whether the loaded spools will do, which spools on your shelf will, or what is missing (colour and grams). Filters has the same question for the whole library. Grams come from a sliced file when there is one, else they are marked as an estimate.
- **Similar models.** "Similar" in the 3D view shows the closest models by shape, and a project's page ends with a row of them. It uses what Find duplicates reads, so run that once; nothing leaves your site.
- **See what a print costs.** Type what you paid on a spool once (or keep prices in Spoolman) and prints, queue lists and each month in the history show the cost, with failed prints counted apart. Electricity can be added in Setup > Print costs. Where no price is known, nothing is shown.
- **A check before you print.** The Queue pane in the 3D view and each queued item say in a line if a model is too big at that size, has loose floating pieces or walls too thin for the nozzle, looks saved in inches or metres, or barely touches the bed. Tap a line to see where. It only warns: nothing that is sent changes.
- **AI suggestions for tags and descriptions.** Switch them on in Setup with any OpenAI-compatible address (off until you do), use Suggest tags on a model or Suggest for all, and approve what you like. Descriptions can be edited and are found by search.
- **A wish page for others at home.** Switch it on in Setup: on its own address they browse, tap "Please print this", pick a colour and add their name. Each wish waits for your OK in the Queue, and they see asked, OK, printing and done with the photo. Nothing else can be changed from there.
- **Fill in a new spool from a shared list.** In Add a spool, turn on the shared filament list (the public SpoolmanDB list, downloaded and kept here, off until you say so), type a maker, material or colour and tap your spool: its colour, weight and the maker's temperatures are filled in. The switch is in Setup too.
- **A label with a code for every spool.** Open a spool and pick Print a label: a PDF or picture with its colour, name and a QR code, in common label sizes, or a two-colour tag from the nameplate maker. Scanning the code opens that spool on your phone, ready to weigh it or say which head it is on.
- **Choose the picture a model shows.** "Change picture..." in a card's menu or the 3D view takes one of its pictures, a photo of your print or one from your device, with Undo; on a computer you can also drop a picture on a card. Setup can draw all pictures after a scan.
- **A message when a print finishes, pauses or fails.** Setup > Print messages takes a Discord webhook or any other webhook address and sends one message with the model, time, grams and a camera photo. Off until you save an address; Test tries it right away.
- **STEP files open in the 3D view.** They are listed, searched and counted with your models and marked STEP, with the file's own colours and parts, section cut, X-ray and measuring. They are for looking at: to print one, export it as 3MF or STL from your CAD program.
- **Find duplicates looks in your extra folders too.** Copies in the read-only folders added under Setup > Sources are listed beside the ones in your library and never offered for the trash. The copy to keep says where it is, and when that is an extra folder, Keep recommended leaves your own copy alone until you choose.
- **A sheet to take to the printer.** Beside a list's CSV, and above the history's, a PDF now prints the same rows on paper: the models with their pictures, copies done and left, the time and grams still to print and the due date; for the last 30 days of history, each print on its day and month with its photo.
- **Reminders to look after the printer.** The Printer page adds up the hours of your finished prints and says when to clean the plate, grease the rods or check the nozzle. Change the hours, add your own, tap Done and see when you did it before. Home shows one quiet line when something is due. It only reminds and never touches the printer.
- **A demo you can let strangers look at.** Set `SPOOLDOG_DEMO` and `SPOOLDOG_DEMO_READONLY` and the made-up library is safe to put behind a public address: every change a visitor tries is answered with "This is the public demo: nothing is saved here", nothing is written, and nothing is asked of anything outside the site.

### Improved
- **Quick with a big library.** Folders with thousands of files and the Home page open many times faster, and after a restart the library is there within a second or so, while the site looks for changes in the background.
- **A manual for everything.** Help now has a page with pictures for each part of the site: the 3D view and AR, the library, the queue, filaments, nameplates, converting, AI, and backup and updating.
- **The site opens faster, most of all on a slow connection.** A first visit loads about half as much before the page shows, later visits keep the page's files and load almost nothing, and the 3D viewer comes when you need it. A page left open takes up a new version by itself when nothing would be lost, or offers Reload.
- **A converted copy that is easier to check.** What could not be carried over to your printer is now listed in groups, each with a line saying why and the old value of every setting. Spools are suggested with their own matte or silk finish, a close colour comes before a matching finish on a far one, and the line under a spool says when you have no such finish.
- **A tidier look.** The Home title sits where it should, spools on a tablet have room to read, the empty Catalogs page and the Setup page use plainer words, and the collections tip no longer looks like a link.
- **Made for a tablet.** On a touch screen every button and field is big enough for a finger. Held sideways, the 3D view's panel stands beside the model, spools sit two to a row and the running print stays beside the queue.
- **Send to printer takes big single parts again.** A plain part over about 115 MB was turned away with the advice to slice it yourself; now STL files up to 300 MB go from the site. Which side goes on the bed is chosen exactly as before.
- **Use the whole site from the keyboard.** Arrow keys move between cards, Enter opens one and the Menu key shows its menu; pages, the 3D view and photos take the focus, close with Escape and put you back where you were, and Help lists the keys.
- **Better on a phone with a weak signal.** Pages load with much less to send. Queue, Printer and Filaments keep what was last read, say since when, and refresh when the connection is back. Nothing waits for ever, and a tap on the queue counts once.
- **Kinder to screen readers.** Buttons, switches and pictures say what they are and whether they are on, and a print's progress is read out quietly.
- **More room for the layers on a phone.** The buttons under the G-code layer view stay on one line you can swipe, so the print is bigger.

### Fixed
- **A clearer queue estimate.** A queued item now says "if it starts now, done about", so it no longer reads as if the print had already started.
- **One count in search.** The heading over the results says what it counts, such as "4 models, 2 folders", instead of two numbers that differ.
- **One clock for late warnings.** A list's due date and its "ready by" are now both read on your own clock, so the late warning agrees with the times beside it in any time zone.
- **Small faults.** The dog on the welcome card no longer covers text on a phone, the More page is no longer empty on a wide screen, a test site says before Send that nothing reaches the printer, and a picture in the queue no longer gives an error when opened.
- **Backups keep folders called Secret, Token or Password.** A folder or file whose name ends in one of those words no longer loses its tags, own picture and description in a backup.
- **Deleting a queued file says so at once.** Instead of asking first and then refusing, the site tells you it is in the print queue and offers to open it there.
- **Undo after moving into a new folder** takes you back to where the files were, not to "That folder is not here".
- **Category names on Home line up.** A category with something printed in it no longer shows its name higher than the others.
- **Help's back button works.**
- **A damaged file no longer costs its folder its picture.** A folder's card is drawn from the next file that can be drawn, and only the damaged file is listed under Setup > Scan issues, not the folder as well.
- **Duplicates keep the copy a project would miss.** A copy sitting inside another project's pack is no longer the copy to keep: the copy filed in the project is kept instead, so a project is never left without its only model. When nothing else in the group could be moved to the trash one by one, the group is shown without a recommendation and Keep recommended leaves it alone.
- **The backup list names every store in words.** What a backup holds is listed by what it is ("Creator and licence notes", "Duplicate files found"), never by a file name or an id, and the nameplate drafts are one counted line.
- **One finish time in the queue.** "Ready by" now shows your own clock, like "done about", when the server is set to another time zone.

## 2026-12-21
- **Duplicates: review similar models, duplicate folders and packs.** On the Duplicates sheet, moved or reshaped matches appear one pair at a time under Needs review, duplicate folders and packs show side by side with extra files noted, a switch hides packs sitting beside their own folder, you can tick several groups for Not duplicates at once, and Setup > Library scanning has a Quick shape check switch for big 3MF projects.
- **Find duplicate models.** Setup > Library scanning > Find duplicates lists exact copies and the same model saved as another file, suggests which copy to keep and moves the others to the trash (undo for 30 days).
- The duplicate finder also spots likely copies: a model turned, scaled or re-meshed ("Same shape"), and a slicer project that only moved the model on the bed ("Same triangles, moved"). These are only shown, never picked by Keep recommended.
- **Whole filing cases in Find duplicates.** The duplicate finder now groups entire filing mistakes: two project folders holding the same models, a pack beside its own unpacked folder, a pack that is only part of the folder next to it, and one small model filed in five or more projects. It suggests a whole pack or a filed copy when it is sure, and leaves a bigger-bundle case for you to decide.
- **Whole packs can be tidied away.** A pack inside a project folder can be moved to the trash when the same models are unpacked beside it. If something inside that pack is in the print queue, it says so and leaves the pack alone.
- **A pack inside another pack says so.** A zip or 3MF left inside another pack is listed under “could not read” instead of being treated as if the site opened it.

- **Nameplate icons sit on the plate.** An icon or logo beside the name is now centred with the name instead of hanging over one edge of the plate and leaving a wide empty gap on the other.

### New
- **Move files and folders.** Choose Move to… on a card, a folder, a selection or in the 3D view, pick the folder (or make a new one there), and Undo if it was the wrong one.
- **A time-lapse of every print.** While a print runs, the camera takes a picture a minute. Play it on the Printed page, in the History or on the Printer page, save it as a file, and choose in Setup how many to keep.
- **Delete and go to next.** In the 3D view's menu, delete a file and carry straight on to the next one in the folder; the question can be switched off for the visit. Pictures can be deleted from their preview the same way.
- **Weigh a spool, and a shelf for used-up ones.** Tap Weigh on a spool, type what the scale reads and see what is left and how far the count was off. Used-up spools fold away under Used up with how long each lasted, and Buy this again fills in a new one.
- **See a sliced file layer by layer.** A G-code file now has a Layers view (from its sheet or its card menu): slide through the print, supports in bright pink, a one-tap first-layer check, and colours by line type or by filament.
- **Weighing and used-up spools work with Spoolman too.** With Spoolman set, weighing a spool writes the amount left into Spoolman and marking one used up archives it there; its archived spools come back onto the list as used up, with how long they lasted.

### Improved
- **Print again shows how it went last time.** The button now opens a short sheet with the size, the number of copies, what is left on the spools, and last time's result, photo and note. It is in the History list too, and the new queue card keeps last time's photo and note until it is printed.
- **Long queue notes stay short.** A long note shows four lines; tap it to read the rest.
- **A folder counts its own models.** The number above a folder's files is for that folder, not the whole library.
- **A read-only library hides what it can't do.** Add, rename and delete are not shown when Spooldog may only read the folder.

### Fixed
- **A nameplate too big for the printer says so.** One plate now warns on Preview and Save when the plate will not fit the printer's bed, and says how to shrink it.
- **The nameplate's QR code can be scanned in the preview.** It opens looking straight at the back, without grid lines, with the code drawn dark on light. The file to print is unchanged.
- **A project's name shows on a phone.** The top bar ends on the project's name instead of “source”, and rename, delete, select, hidden items and nameplate are under one ⋯ button. Rename and delete also keep acting on the whole project after a reload.
- **Update preset keeps your preset.** It deleted the saved print preset instead of updating it.
- **Add a print preset in Setup.** The button showed program code and did nothing; it adds a preset again.
- **Long file names.** A model with a very long name, or a long Chinese or emoji name, can be added, filed and renamed.
- **Names from a spreadsheet.** A nameplate list saved by Excel keeps its accents, and semicolons between cells work.
- **What's new is easier to read.** Titles are bold instead of showing stars, and each day is grouped.
- **Plainer messages.** A model that is gone, a nameplate with letters the lettering lacks, and a wrong file added as a new version each say what is the matter.
- **Converted file names.** No more brackets inside brackets when the printer's name has its own.
- **A damaged model can be deleted.** A file that will not load now still offers Delete in its menu.

## 2026-12-20
- **A QR code on the back of a nameplate.** Type a link or a short note and it is printed into the back of the plate.
- Icons and SVG logos on nameplates: pick a built-in icon or upload a simple SVG logo, put it left or right of the name, and size it against the letters.
- **Screw holes or a lanyard slot on nameplates.** Pick how a plate hangs: a keyring hole, two screw holes for a door or a lanyard slot for a badge.
- **More than one library folder.** Mount a second drive or NAS share into the container and add it under Setup › Sources: each one shows as its own top-level folder, is only read (never written), is read one at a time, and can be switched off, renamed or removed without touching the files on disk.
- **Library scanning on Setup.** See when the library was last read, pause it, rescan one folder from its menu, and see which files could not be read and why.
- **New files show up by themselves.** A model copied into the library appears within about a minute; files the scan could not read (a damaged zip or 3MF, a file it may not open, a model whose picture could not be made) are kept in a list with the reason.
- **An open folder shows new files by itself.** A model copied into the library now appears on the page you have open, without a reload.
- Flush letters on the Nameplate page: tick "Flush letters (print face down)" and the nameplate is built the other way round — the letters are set into the bottom face of the plate, side by side with the plate itself, instead of standing on top of it — so the letters come out level with the plate. Both colours are printed in the first layers, so there is no filament swap to wait for, and it works for Many names too.

## 2026-12-19
- Thicker letters when you need them: the Nameplate page has a Letter boldness slider (Off up to +0.5 mm). When the letters come out thinner than your printer's nozzle can print cleanly, Preview says so and suggests bigger text or more boldness — the plate still builds, and a long list says how many nameplates are affected.
- Nameplate batches pack tighter on the print bed: the plates are nested close together, and turned 90° where that fits more, so a whole list often takes fewer plates than before.
- Nameplates for a whole list: on the Nameplate page switch to Many names, paste one name per line or choose a CSV file (a comma starts the next line on the same plate), pick the printer, and Preview lays them all out on as many plates as its bed needs, in one file, and says how many plates it takes. Save and queue it like any model.
- Nameplates for one-head printers: a saved nameplate now asks the slicer to swap filament where the letters start, so the plate prints in one colour and the letters in the other. Untick "Swap filament where the letters start" if your printer has more than one head.
- Make a nameplate: tap Nameplate at the top, type up to three lines (each with its own size), pick a rounded or oval plate, a keyring hole and two colours from your filaments, then Preview to see it in the 3D view. Save to library puts it in a Nameplates folder as a two-colour 3MF that you queue like any model.

## 2026-12-18
- Head cards show they can be tapped to pick the spool; colour names no longer say silk twice.
- Convert for my printer now prefers a spool with the same finish (silk, matte...).
- Convert a slicer project for your printer: open a 3MF, tap Convert for my printer, check which spool each colour gets, and a copy is saved beside the original. Slots no object uses are folded away, and a colour whose material has no profile for your printer says so. Colours are moved onto your printer's heads in order, so a project made for an 8-colour printer fits a 4-head one.
- Tell the site which spool is on a head; it remembers until you change the spool. Tap a head card on the Filaments page, pick the spool from the list (best matches first, with a search box), and the card says "chosen by you". When the printer reports another material, finish or colour on that head, the card asks again. Prints sent from the site take their grams off the spool you chose, and a print sent from elsewhere only takes grams off a spool of its own material (a PETG print no longer empties a PLA spool of the same colour).
- Head cards say when they aren't sure which spool is loaded. On the Filaments page, a head whose spool could be one of a few close ones reads "maybe" and lists them ("Not sure which spool: matte black or high speed black"), with the reason; the spool list tags those "maybe on head 2" instead of "on head 2". A matte or silk head now shows your matte or silk spool rather than the nearest plain one.
- Loaded spools are matched by finish and by which spools are open, not only by colour, so prints are taken off the right spool. A matte white head now finds your open matte white, not a sealed plain white beside it; a print sent from the site takes its grams off that spool, and one printed from elsewhere takes them off an open spool before a sealed one of the same colour.

## 2026-12-17
- Queued jobs keep the right colours. When a job is moved to another file (a prepared project that numbers its filaments differently), its colours now follow the new file, filament by filament, and a spool you picked stays when the new file uses the same colour. Opening a queued job in the 3D view shows its colours in the Queue panel and the Colour pane, and saving a change there (copies, a note) no longer wipes them.
- Packs, small fixes: a picture in a readme that comes from the internet now shows as a link ("Picture: …") instead of loading, so opening a pack fetches nothing from outside your server; pictures inside the pack still show. On a phone, a long file name in a pack's file list now uses the whole row, with what it is and its size under it. In Save to collection, the number beside a collection changes as soon as you tick or untick it.
- **Inside a pack:** the guide, the readme and the pictures open right there. A pack's readme shows on top of it (folded, with Show all), a PDF guide opens in your browser in a new tab, a text file opens in a sheet (long text is cut at 1 MB), and pictures open full size and swipe to the next one (left and right keys on a computer). Hold or right-click a model, inside a pack or anywhere, to add it to a collection or to the queue without opening it. Videos inside packs can be turned on in Setup, under Read-only libraries; they are off at first because they can be large.
- Collections, small fixes: the Collections page has its own eye at the top right to show hidden collections, without going back to Home. A collection that holds others now says what is inside them too ("0 · 3 inside"), so it no longer looks empty. Cards on a collection page show the project's name under the file instead of "source". A smart collection's page no longer offers New collection (nothing can go inside one), and the "Saved … Open" note goes away once you open the new smart collection.
- The Queue panel in the 3D view now says whether your spools have enough filament for the list, as the Queue page does: green "Enough filament", or amber with what you are short of. It is the list the model is on (or goes to), and it updates after you add or change a job. The demo's spools now have grams left, so you can try it there.

## 2026-12-16
- Spoolman, the free spool tracker: Setup has a Spoolman section where you type its address, press Test to check it answers, and tick "My printer already tells Spoolman what it used" if your printer does that itself. With an address set, the Filaments page shows your spools from Spoolman (change them there), and says so in an amber line when Spoolman doesn't answer while it shows your own list. Each queue list now says whether your spools have enough filament for what is left on it, or what you are short of.
- With Spoolman set up, a printed job takes its grams off the nearest-coloured spool in Spoolman instead of your filament list, and gives them back if you change the outcome to failed or cancelled. When your printer already tells Spoolman what it used, the site takes nothing off. The address can also be preset with PRINTS_SPOOLMAN_URL.
- Filing into a collection from the page: a new upload waiting on Home has an "Also add to" list under its places, with the suggested collection already picked, so one tap files it into a folder and a collection together (Undo takes it out of both). "Always put files like this here?" keeps that collection, a filed entry on Home says which collection it went into, and in Setup › Filing each learned choice and each word rule has its own "Also add to" list. "Try a file name" says which collection it would go into too.

## 2026-12-13
- Catalogs on a computer: the rows of groups and types now wrap onto more lines, so every chip can be seen and clicked without making the window bigger. A very long row shows two lines and a "+N more" chip; "Fewer" folds it again. On a phone the rows still swipe sideways as before.
- Collections can now hold collections: open one to see its own collections above its models, go back up with the path at the top (Collections › Terrain › Ruins), make a new one inside the one you are in, and rearrange them with Move into… (on the collection's page, or long-press or right-click it). Each shows how many models it has. In a folder or search, Filters → Save as smart collection keeps the filters in use (tags, format, folder, printed, words) as a collection that fills itself, also with models added later; it shows its rule in one line with Edit rule, and it is left out of Add to collection.
- Filing can now put a new upload into a collection too. A filing rule, or a choice the site learned from you, can name a collection: a file filed by itself goes into its folder and into that collection, and one that waits on Home shows the collection with its suggestion. Undo takes the file out of the collection again. Smart collections fill themselves, so they are never a target, and a collection you delete quietly drops out of the rule.

## 2026-12-12
- An estimate you already have opens at once, even for a big model: opening the same queue item again no longer reads the whole file again or makes other heavy work wait.
- A very large model can no longer make the site restart. Its preview is built on the side and, if it is too big, turned away with a plain message ("too big to preview here"); an estimate or Send of a model too big for the site's memory says so and points to OrcaSlicer, and when another big model is being read it asks you to try again in a minute.
- With the details panel open on a computer, the library toolbar no longer runs under it: the buttons show as icons, the counter reads in full, and the bar takes a second row when the grid is narrow, so Layouts and Filters can be clicked without closing the panel.
- On a wide screen (a computer), one click on a model in a folder or search now shows its details beside the grid: picture, size in mm, format, tags, creator and licence, catalog, what is queued and printed, and the card menu's actions; a double-click opens the viewer, and Enter, the arrow keys and Esc work there too. Phones and tablets open the viewer with a tap as before. Help in the menu shows the guide inside the site and, on a computer, the keyboard shortcuts; press ? in the library for its keys.
- Folders and search now have a toolbar: how many models there are and their size, Search (press / or Ctrl+F on a computer), Printed (any, printed, never printed, failed), Sort (name A-Z or Z-A, newest added, recently changed, largest), Flat view (every model under a folder as one grid, with the folders back when you turn it off), four layouts (Large, Medium, Compact and List, remembered in this browser) and a Filters menu for format and folder. Long lists load more as you scroll. On a phone the bar stays one row, with printed and layout under Filters. Home looks as before.

## 2026-12-11
- New uploads on Home now show the suggested place as the first button, with the reason written under it, so it is in view on a phone too; "Filed for you this week" says why each file went where it did. The timing now says what really happens: a clear upload is filed within about 3 minutes (filing waits until a file has stopped changing). When the server does not file by itself, Setup → Filing says so, and "Try a file name" says the file would wait on Home with its suggestion. The pattern rules stay open after you save them.
- Filing keeps its reason: each file filed by itself, or filed by hand where it was suggested, now remembers why it went there, so the "Filed for you" list can still say so after it has moved. A word rule's reason now says which word matched, such as "Your filing rule for Toys: the name has ring".
- Setup → Filing now reads as plain sentences: what the site does by itself, one choice between "File by itself when sure" and "Always ask me", what it learned from you, and a "Try a file name" box that says where a file would go and why before you upload it. The word rules you type yourself are still there and still come first, folded under "Advanced: match by pattern".
- Filing can now be told to always ask: with the setting on “ask”, nothing is filed by itself and every upload waits on Home with its suggestion first; “auto” (the default) files by itself when sure, as before. Setup can also try a file name and say where it would go and why, without moving anything. An upload that shares only its first word with a project's files (a “box_lid” beside “box_a”) is now only suggested, not filed there by itself, unless the project is named that way.
- AI assistants (Claude Code, Codex or any MCP app) can now be connected from Setup → Integrations, with a ready setting to copy. What they ask to change waits on the new Approvals page, where each change says in plain words what it does, who asked and why, with Approve and Deny; a number on its link shows how many are waiting. Under Setup → Agents you choose which folders an assistant sees and whether it asks first or is trusted. The guide in the docs also covers reaching the site from away with your own Tailscale or Cloudflare tunnel.
- Filing looks at your library: an upload named like files already in a project (a new numbered part, or the same leading word) is suggested into that project, with the reason, such as "3 files with this name are in Toys & Games › Stacking Rings". When the match is clear it files itself, with the usual Undo; when it is not, it waits on Home with that project offered first. Your own word rules and what filing learned from you still come first. Taking a learned suggestion by hand on Home now counts toward that rule's "filed" number too, and Undo after a pass that filed several uploads at once puts back the right one.
- Filing reads the upload itself: when a 3MF or a pack's readme names a designer whose files you already keep in one project, or a title that is one of your projects, Home suggests that place and says why ("The file says it is by …, like 4 files in Toys › Robots"). When one place clearly wins it is filed there by itself, with the usual Undo; when it is not clear it waits on Home for you. Your own rules still come first, and read-only libraries are never filed into.
- Assistants can now ask for changes over /mcp: tags, adding to a collection, queueing a model, a note, or a print preset. Each one waits for you to approve or deny it (the Approvals page comes soon); an agent you mark trusted has its changes made at once. Nothing an assistant asks for prints, deletes, moves or renames anything.
- Filing learns from you: after you pick a category for a new upload on Home, the site asks "Always put files like this here?" with the words it would look for (tap one to leave it out). Say yes and the next upload with those words is filed there by itself, with the usual Undo. Setup › Filing lists what it learned as plain sentences, with how many files each has filed and a Remove button; your own word rules still come first.
- Assistants: an MCP app (a coding assistant or a chat app) can now read your library at the site's /mcp address with an agent token from Setup → Agents: search, folders, packs and catalogs, a model's facts and picture, the queue, your filament and the print presets. It only reads, and an agent can be kept to some folders (the setting comes to the Setup page soon).
- Send to printer keeps a saved slicer project the way it was laid out: it no longer turns the parts onto another side or adds supports the project did not ask for, which could more than double the print time compared with the estimate. Plain model files are still turned onto their best side.

## 2026-12-10
- Filaments: fixing a spool's colour from a photo no longer empties its list of prints: the prints it already made stay on its form, and marking one of them failed later still puts its grams back on that spool.
- Filaments: a spool's form now shows the prints made with it, with their photos. "Fix the colour from a photo" lets you tap the spot of a print photo that shows the real colour, compare the old and new colour side by side, and save it; Undo puts the old colour back while the form is open. A two-colour spool asks which colour to fix.
- Filaments: a spool's form takes the grams left (leave it empty when you don't know), the list shows "about 80 g left" and a calm "running low" mark, and a Shopping list at the top of the page shows the spools that are used up or running low, with big colour swatches to read in a shop.
- Filaments: "Another" on a spool (and "Add another like this" on its form) starts a new spool with the same maker, material, finish and colour, so you only fill in what differs, such as the size. With a printer set up, each spool in the list shows which head it is on.
- Spools can now keep how many grams are left (a Left (g) column in the filament list, added the first time you save an amount; an empty cell means not known). A print marked printed, by hand or from the printer, takes its grams off the spool in its colour, a failed one takes nothing, and the queue warns when a job needs more than its spool has left.
- Catalogs: a model made of several files is now one card with its own page. Every pack (zip, 7z, rar) with two or more 3D files is a catalog by itself; a folder with loose 3D files offers "These files may be one printable model" (Review files makes a catalog that follows the folder, Not a catalog keeps them single); or select files anywhere and choose Catalog… to group them by hand. The page has the parts, attachments (pictures, PDFs, videos), a cover, notes, tags, favourite and collections, queue and print history with photos, and adds picked parts or all of them to the queue. The catalog rules now tag catalogs too, search finds a catalog by a part's name and says which part, and "Catalogs only" narrows search and the Catalogs view. Nothing on disk is moved or renamed, and every change has an Undo.
- Backups: Setup can now save everything Spooldog knows that is not in your files (tags, hidden list, collections, queue and history, catalog rules, print photos and Setup itself, never agent tokens) in one zip file, by hand or every day or week, keeping the last few. Download a backup, or restore one: you first see what it would replace, the present state is backed up before anything changes, and Undo takes a restore back. Setup also has a File list: a spreadsheet (CSV) of every file with its size, date, tags and how often you printed it, for everything or one folder (also in a folder's press-and-hold menu).
- Creator and licence: note who made a model, its licence, a source link and whether prints may be sold. Set it from a card's menu, on a whole folder or pack (everything inside follows), or on many cards at once with Select. Where a 3MF, a `[designer]` in a file name or a pack's readme already says it, the site suggests it. A small licence badge shows on cards and in the 3D view, and chips on Home and above search results filter by creator, licence and "may be sold" (or type `creator:name`, `licence:cc-by`, `sell:yes` in search).
- Home now leads with what is up next in your queue, packs categories cleanly on wide screens, shows New this week and Recently printed in a full wrapping grid on desktop (and a clear horizontal strip on phones), hides the internal Filaments.md data file from folder lists, and tucks other loose top-level files quietly at the bottom.
- Painted 3MF models with detailed brush work now open using a fraction of the memory instead of crashing the server, and oversized or broken models show a clear error instead of taking the site down.
- The 3D viewer now has a section cut (slice along X, Y or Z with a solid cap you can measure on), an X-ray view to inspect hollows and pockets, camera presets (`1`–`7`), and single-key shortcuts (press `?` to see them).
- Cleaner branding: the browser tab now shows the spool on its own so the site is easy to spot, and the logo in the menu, on the welcome card and on the home-screen icon is much larger.
- More printers: besides Klipper (Moonraker) the site can now read OctoPrint, PrusaLink and Bambu Lab printers (new, not yet tried on real machines), take its camera picture from any snapshot or MJPEG address, and check a model against your own printer's build space instead of a fixed 270 mm. A print you sliced yourself is now tied to its queue item by the model's name, so its photo is saved and it is ticked off. Setup shows which printer is connected.
- First-visit fixes: adding a file no longer promises it will be filed when automatic filing is off, opening a panel in the 3D view closes the AR sheet instead of hiding behind it, and the colour tray points to Filaments when you have no spools listed yet. The browser tab has its own icon.
- Without a slicer helper the site now says so: Setup has a Slicer helper line, Send to printer and the estimate button are hidden instead of failing, and the queue no longer waits for estimates that cannot come.
- A new look: the site's accent colour is now green (was amber), and Spooldog has a logo, on the home-screen icon and in the menu.
- Filaments: pick the maker and spool size from a list (or type your own), tap one of a maker's own named colours where the site knows them, and tick "dual colour" for a two-colour strand.
- Filaments: a new colour picker in the site's own style (type or paste a hex code, or pick a shade), and "In the printer now" chips that fill a new spool from what is loaded on a head.
- The queue is now a production planner: lists with due dates and a ready-by time, a priority on each item (Urgent, High, Normal, Low; rename them in Setup) to sort and filter by, and Won't print to park an item without removing it (Undo brings it back). Mark a print Printed, Failed or Cancelled from the queue, a card's menu or the ⋯ menu in the 3D view; only Printed counts as a copy done. Printed has a History by day tab with photos, and each list and the history download as a CSV spreadsheet.
- The queue now counts one copy per finished print: 4 copies of one file go 1/4, 2/4… instead of all turning Printed after the first. A print the printer cancelled or stopped with an error is noted on the item and not counted. A queue file that was already sliced (G-code or a sliced 3MF) gets its print time and grams straight from the file, without waiting for an estimate.
- Tags and Hide: press and hold a card on a phone (right-click on a computer) for Tags… and Hide. The Select button at the top picks several cards at once to tag or hide them together. Tags from a folder show on everything inside it, and Hide has an Undo. The ⋯ menu in the 3D view has Tags… too. Cards and the 3D view now show their tags, tag chips on Home and above search results narrow the list (pick two to see what has both), and the eye button at the top shows hidden things again, dimmed, with Unhide; it stays on until you turn it off.
- Sliced G-code files (from OrcaSlicer, Snapmaker Orca or Bambu Studio) now show as cards with the slicer's picture and their print time, grams, layer height and printer; tap one for the details per filament and a download. Painted 3MF files use the slicer's own plate picture as their card.
- AR now works on Android phones too (at real size, with your colours and size reference), and desktop browsers let you download both the iPhone and Android AR files.
- The welcome now ends on a model in 3D, with a short hint on what to try: turning it, colours from your spools, the printer bed, and AR at real size on a phone. The demo library shows the welcome too. The AR and Photos buttons say what they need when you point at them.
- AMF models (plain or zipped) now open, turn around and get a picture, with their colours; TAR, TGZ and TAR.GZ packs open like zip, 7z and rar.
- A zip file in the top of your folder is no longer counted as a folder, so the welcome's one-tap "use these folders as categories" works; if a save fails, it now says why.
- Home and the welcome now say plainly where loose models are (under "New uploads" and "Models") and that folders become categories; "Suggest catalog rules" waits until you have a folder with models.
- A first visit to a new folder now opens with a short welcome: what Spooldog found, one tap to turn your top-level folders into categories, and a pointer to Setup. It goes away once you have set things up or dismissed it.
- An empty library, search, queue, catalog and filament list now each say what to do next instead of showing a bare line.
- With no printer set, nothing says "not reachable" or waits for a camera any more; Setup says in one line whether a printer is set.
- Setup can suggest a first set of catalog rules from your folder names. Nothing is moved; you can edit them afterwards.
- A demo mode: start the image with `SPOOLDOG_DEMO=1` to click through a made-up library, labelled "demo" on the page.
- Opening a model now shows the whole of it with a margin, clear of the top bar and the bottom buttons; tall models are no longer cut off on a desktop screen.

## 2026-12-09
- Search no longer shows a project's inner folder as an extra result next to the project itself.
- A "What's new" page, here, under More: it lists what changed on the site, newest first, and marks itself when there is something you haven't read yet.
- The site is now named by one setting, so it can carry your own name instead of the default.
