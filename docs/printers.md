# Printers and cameras

The library, viewer, catalog, queue and print log work with any printer, or none. Connect a printer and
the site also shows what it is doing, keeps a camera photo when a print finishes or pauses, and ticks a
queue item off when its print is done. Spooldog only ever reads from a printer.

| Printer | Set | Status and progress | Camera | Loaded spools | How well tested |
|---|---|---|---|---|---|
| **Klipper with Moonraker** (Voron, Sovol, Qidi, Creality K series, Snapmaker U1, anything running Klipper) | `PRINTS_PRINTER_URL=http://printer.lan:7125` | yes, with layers | the webcams Moonraker lists | Snapmaker U1 | used daily on a Snapmaker U1; other Klipper printers against a simulated one |
| **OctoPrint** | `PRINTS_PRINTER_KIND=octoprint`, the address, and an API key in `PRINTS_PRINTER_KEY` | yes | OctoPrint's webcam | no | against a simulated printer only |
| **PrusaLink** (MK4, MK3.9, MINI, XL, Core One) | `PRINTS_PRINTER_KIND=prusalink`, the address, and the API key from the printer's menu | yes | set `PRINTS_CAMERA_URL` | no | against a simulated printer only |
| **Bambu Lab** over the local network | `PRINTS_PRINTER_KIND=bambu`, the printer's address, its access code in `PRINTS_PRINTER_KEY` and serial in `PRINTS_PRINTER_SERIAL` | yes, with layers | set `PRINTS_CAMERA_URL` | AMS trays | experimental: against a simulated printer only |

"Against a simulated printer" means the driver was written from the maker's published interface and
passes tests against a stand-in, but nobody has yet run it on the real machine. If you try one, an issue
saying what worked is very welcome.

**Looking after it.** The Printer page adds up the hours of the finished jobs and reminds you to clean the plate,
grease the rods and check the nozzle. Change the hours, add your own and tap Done; Home shows one line when
something is due. It only reminds: the printer is never touched.

**Any camera.** `PRINTS_CAMERA_URL` takes any address that answers with one picture or an MJPEG stream,
and replaces the printer's own camera: a webcam server such as crowsnest, ustreamer or mjpg-streamer
(`http://host/webcam/?action=snapshot`), an ESP32 camera (`http://host/capture`), a camera bridge such as
go2rtc (`http://host:1984/api/frame.jpeg?src=name`) or an NVR's latest-picture address.

**Prints you slice yourself.** You do not need the slicer helper for the site to follow a print. Queue a
model, slice it in your own slicer and print it under a name that still carries the model's name or the
queue item's title (`Cable clip_PLA_25m.gcode` for `Cable clip.stl`): the site ties the job to the item,
saves the photo on it and ticks it off.

**Bed size.** The fit check in the 3D view uses `PRINTS_BED`.

**Another printer or gadget.** A driver is one small class in [`app/printers.py`](https://github.com/salmarforge/spooldog/blob/main/app/printers.py) that
answers five questions (status, finished jobs, loaded spools, a camera picture, is this file still on the
printer). A printer with no job list of its own gets one kept by the site. Slicing still uses OrcaSlicer
profiles for the Snapmaker U1 (see [the slicer helper](development.md#the-slicer-helper-advanced)).
