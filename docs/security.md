# Security

**New after version 1.5.0:** the shared filament list, AI suggestions, print messages and the wish page.
The [nightly version](configuration.md#versions) has them first; the stable version gets them with its next release.

Spooldog is made for a home network you trust. Read this page before you put it anywhere else, and before
you connect an AI helper.

## What to know

- **There is no sign-in.** Anyone who can open the page can use everything, including Setup.
- **Requests from other web pages are not checked.** While the site is open to your browser, a page on
  another site can send it commands (add files, change Setup). It cannot read the answers.
- **The site answers under any host name.** If its port is reachable directly from your browser, a
  hostile web page can use a trick called DNS rebinding to read from it as well.
- **Model files are untrusted input.** Packs are read in memory and never unpacked to disk, with size
  limits, but a deliberately crafted file can still make the site use a lot of memory.
- **Agents are held to their permissions only when they send their token.** A request without a token
  counts as a person. Tokens are shown once and stored as hashes.
- **Spooldog never commands a printer.** It only reads status, camera and job history. Send to printer
  uploads a job that waits until you start it at the printer.

## What to do

- Keep it on your own network. Do not forward its port to the internet.
- For access from outside, or on a network you share with others, put it behind a reverse proxy that
  adds sign-in and serves it under one fixed host name.
- Publish the port only where it is needed, for example `127.0.0.1:8080:8080` when a reverse proxy on
  the same machine is the way in.
- Give the container a memory limit (the example Compose file sets one) and keep the hardening in
  [`docker-compose.example.yml`](https://github.com/salmarforge/spooldog/blob/main/docker-compose.example.yml): read-only, no capabilities, not root.
- Mount the library read-only (`:ro`) if you only want to look.

## The AI helper (`ask/`)

This is the part to be most careful with. The helper starts a coding assistant that may run any shell
command on the machine it runs on, without asking. What it is told comes from the site: the request
text, notes, file names and reference photos. Anyone who can open the site, or a file with a crafted
name or picture in a downloaded pack, can therefore try to steer that run.

- Run the helper as an unprivileged user in a container or VM of its own.
- Give it no SSH keys or other credentials beyond its agent token and what it needs to reach the slicer.
- Tick only the permissions it needs on the Setup page.
- Use it only on a network where you trust everyone who can open the site.

## What leaves your server

Nothing, until you switch it on. Each of these is off by default:

| What | Where it goes | What is sent |
|---|---|---|
| Shared filament list | the public SpoolmanDB list | a plain request, nothing about you |
| AI suggestions | the address you give | a model's name, folder names, catalog words, tags and, if ticked, its small picture; for a new upload also your category and project names; never the file |
| Print messages | the webhook you give | the print's name, time, grams and a camera photo |
| Spoolman | the address you give | grams used, weighings and spools marked used up |

The browser also opens nothing from outside by itself: a picture in a pack's readme that comes from the internet
shows as a link.

The **wish page** answers on a port of its own and can only list models, take wishes and show their state. It has
no sign-in either, so keep that port on your own network too.

## The shared filament list (`filamentdb.py`)

Off by default, and while it is off nothing is asked for anywhere. Switched on, the site makes one plain public
request of its own — to `https://donkie.github.io/SpoolmanDB/filaments.json` — for a shared list of filament facts
(maker, material, colour, weights, temperatures) that helps fill in a new spool. It asks once, then at most once a
week, in the background.

- Nothing about your install is sent: no file names, no library, no printer. It is the same request a browser
  makes opening that page.
- The answer is capped in size and checked entry by entry before anything is kept, as JSON in the data folder. A
  broken, huge or unreachable answer is refused and the copy made before it stays.
- Your own filament list is what the site uses; the shared list only fills in facts for a spool you are adding.
- The list is [SpoolmanDB](https://donkie.github.io/SpoolmanDB/), under the MIT licence.

## Reporting a problem

Please report security problems privately, not in a public issue: see [`SECURITY.md`](https://github.com/salmarforge/spooldog/blob/main/SECURITY.md).
