# While it prints

**New after version 1.5.0:** print messages, time-lapses and the care reminders.
The [nightly version](configuration.md#versions) has them first; the stable version gets them with its next release.

With a [printer connected](printers.md), the Printer page shows the camera, the running print and how long it
still takes. A line on Home does the same in short. Spooldog only looks: it never starts, pauses or stops a
print.

![The Printer page: camera, progress, care reminders and the print log](screenshots/printer-desktop.webp)

## Get a message

**Setup → Print messages** sends one message when a print finishes, pauses or stops with an error, with the
time, the grams and a camera photo.

1. In Discord, open the channel's settings, then **Integrations → Webhooks**, and copy the webhook's URL.
2. Paste it under **Webhook address** and press **Test**.
3. Press **Save**. Messages start with the next print.

Any other webhook works too. It gets a JSON POST with `event` (`finished`, `paused`, `failed` or `test`),
`title`, `text`, `file`, `seconds`, `grams`, `reason`, `time` and `photo_base64`. The address is not shown again
after you save it, and is in no backup.

## Watch the time-lapse

While a print runs, Spooldog keeps a camera picture about every minute. Play it from the Printer page, from
**Printed** or from the history, and press **Save as a file** to keep or share it (an animated WebP).
**Setup → Time-lapses** says how many to keep: the oldest go first, but one marked **Keep** stays.

## Look after the printer

The Printer page adds up the hours of your finished prints and says when it is time to clean the plate, grease
the rods or check the nozzle. Open the line to press **Done**, change the hours or add a reminder of your own.
Home shows one line when something is due.

| The time-lapse of a print | Printing it again |
|:-:|:-:|
| ![Playing a time-lapse](screenshots/timelapse-phone.webp) | ![The sheet with how it went last time](screenshots/again-phone.webp) |
