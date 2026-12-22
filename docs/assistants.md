# AI and assistants

**New after version 1.5.0:** AI suggestions. Connecting an assistant works in 1.5.0 too.
The [nightly version](configuration.md#versions) has them first; the stable version gets them with its next release.

Spooldog needs no AI, and none is on until you set it up. There are two ways to use one: let a model
[make suggestions](#suggestions-for-tags-and-descriptions), or [connect an assistant](#connect-an-assistant) such as
Claude Code that looks through your library and asks for changes. Either way, what it wants to change waits for you.

![The Approvals page: changes an assistant and the suggestions asked for](screenshots/approvals-desktop.webp)

## Suggestions for tags and descriptions

1. Open **Setup → AI suggestions**. Give the address of any OpenAI-compatible service, also one at home, and the
   name of the model. **Test** tries it.
2. Tick **Suggest tags, descriptions and where to file uploads** and press **Save**.
3. Choose **Suggest tags** in a model's menu, or **Suggest for all** in Setup. The answers wait on **Approvals**.

A new upload that filing can't place gets a suggested folder too, or a name for a new project, with a few words why. It
shows on Home and on Approvals, and nothing moves until you approve it.

The address is sent a model's name, its folder names, catalog words and tags, and its small picture unless you
untick that. For a new upload it also gets your category and project names. It is never sent the model file. A daily
limit (50 requests at first) keeps the cost down. Tick **Accept suggestions by itself** only if you don't want to be asked.

## Connect an assistant

Spooldog speaks MCP (the Model Context Protocol), so an assistant such as Claude Code, Codex or any other
MCP client can look through your library and ask for changes. Every change it asks for waits for you on
the **Approvals** page, unless you decide to trust it.

An assistant can never delete, move or rename files, change Setup, or send anything to a printer.

### How to connect it

1. On the site, open **Setup → Agents**, give the agent a name (for example "Claude") and tick what it may
   do. **Edit the filament list, collections, tags and print presets** lets it ask for tags, collections,
   notes and presets; **Add and change queue items** lets it ask to queue a model.
2. Copy the token it shows you. It is shown only once; the site keeps no readable copy. Lost it? Press
   **New token** on that agent.
3. Under **Setup → Integrations**, paste the token and press **Copy** next to your assistant. The settings
   there already carry your site's own address.

For Claude Code that is one line in a terminal:

```sh
claude mcp add --transport http spooldog http://your-site:8080/mcp --header "Authorization: Bearer sp_YOUR_TOKEN"
```

For Codex, in `~/.codex/config.toml`:

```toml
[mcp_servers.spooldog]
url = "http://your-site:8080/mcp"
http_headers = { "Authorization" = "Bearer sp_YOUR_TOKEN" }
```

Other clients take the same address and header, usually as JSON:

```json
{ "mcpServers": { "spooldog": { "type": "http", "url": "http://your-site:8080/mcp",
  "headers": { "Authorization": "Bearer sp_YOUR_TOKEN" } } } }
```

Then ask it something like "find the planters and tag the ones without supports as easy".

### What it can see and do

- **Read:** search the library, open folders, packs and catalogs, a model's facts and picture, the queue,
  filament on the shelf and print presets.
- **Ask for:** tags, adding to a collection, queueing a model (never printing it), notes, and print presets.
  Each one needs the matching permission ticked under Agents.
- **Folders it can see:** under Agents, tick the top-level folders an agent may see. With none ticked it
  sees the whole library. Anything outside its folders does not exist for it.

## Approvals

Under Agents, each agent is either:

- **Ask me first** (the default): what it asks for waits on the **Approvals** page. Each card says in plain
  words what will change, who asked and why. **Approve** makes the change, **Deny** leaves everything as it
  was, and **Approve all** takes every waiting change from one agent at once. A number on the Approvals link
  shows how many are waiting.
- **Trusted:** its changes are made at once. They still show under **History** on the Approvals page.

History keeps approved, denied and failed changes with what happened, for example when a model was
removed before you approved a change to it.

## From outside your home network

Spooldog has no sign-in of its own and offers no relay service. To reach it from elsewhere, bring the
assistant onto your network yourself and use the same token:

- **Tailscale:** install it on the machine that runs Spooldog and on the one that runs the assistant. Use
  the Tailscale address or name in the settings, for example `http://spooldog-host:8080/mcp`.
- **Cloudflare Tunnel:** run `cloudflared` next to Spooldog and put **Cloudflare Access** in front of the
  whole site, so only you can open the page. `/mcp` always needs an agent token, so you can let only that
  path through Access (a Bypass rule for `/mcp`) for assistants that cannot sign in. An open tunnel without
  Access would let anyone with the address use the whole site.

Read [Security](security.md) before you open the site to anything beyond your home network. A token is
the agent's key: keep it in the assistant's settings only, and press **New token** if it leaks.
