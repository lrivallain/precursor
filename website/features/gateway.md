---
title: Always-on gateway (WIP)
---

# Always-on gateway (WIP)

Run your main Precursor on a machine that never sleeps, and still reach the
tools of your laptop whenever it is on.

::: warning Experimental, set up by hand
This page is step v0 of the gateway and satellites design
([#700](https://github.com/lrivallain/precursor/issues/700)): it uses only what
Precursor already has, and it has rough edges, listed below. A satellite mode
that removes them is planned
([#701](https://github.com/lrivallain/precursor/issues/701)).
:::

## What runs where

- **The gateway** is a full Precursor on an always-on machine (a VDI, a
  devbox, a home server). It holds your conversations, workspaces, workflows
  and reminders, runs every turn, and is the one your phone pairs with.
- **The laptop** lends the gateway some of its tools (files, a shell) through
  an MCP server, reached through a private dev tunnel. When the laptop sleeps,
  those tools are unavailable; everything else keeps running.

## 1. Make the always-on machine your main instance

1. [Install Precursor](/guide/installation) on it.
2. To bring your history along,
   [move the laptop's instance there](#move-an-instance-to-another-machine).
3. Pair your phone with the gateway
   ([open it from your phone](/features/mobile#open-it-from-your-phone)).
4. Set up its [folder backup](/reference/configuration#backup): the gateway now
   holds everything.

## Move an instance to another machine

This works between any two machines (a laptop to a devbox, an old computer to a
new one), through a backup and [`precursor restore`](/features/restore).

1. **On the old machine, back up everything you want to keep.** In
   **Settings → Backup**, pick a backup folder and turn on **Back up canvases**
   and **Back up local workspaces**. Tick **Include in backups** on each
   attached folder whose files should come along; git workspaces are never
   backed up (their remote is the backup, so push first). Then choose
   **Back up now**.
2. **Stop the old instance before the new one starts.** Two instances with the
   same reminders and workflows would run them twice, so once the backup is
   done, stop it (`precursor service stop`) and keep it from starting at
   login. Anything it would have done after the backup is not in the copy. The
   laptop's tools come through an MCP server (next section), not through its
   instance.
3. **Copy the backup folder** to the new machine: a synced folder, a USB drive,
   `scp`, whatever reaches it.
4. **Install Precursor on the new machine**, at the same version or a newer
   one: a snapshot written by a newer Precursor is refused.
5. **Check, then restore.** Into the default instance, or a named one with
   `--instance`:

   ```sh
   precursor restore /path/to/backup --dry-run
   precursor restore /path/to/backup --stop
   ```

   The database, the blobs, the definitions and the canvases come back. The
   current data of the new instance is copied aside first.
6. **Put back the workspace files by hand**: restoring them is manual for now.
   Unzip each `workspaces/<slug>/workspace-<slug>-<timestamp>.zip` into the
   matching workspace folder, and clone the git workspaces again.
7. **Redo what belongs to the machine, not the database:**
   - folders attached to workspaces, and the backup folder: their paths are
     the old machine's
     ([after a restore on another machine](/features/restore#after-a-restore-on-another-machine)
     says how to fix each one);
   - the GitHub sign-in (`gh auth login`) and the Azure CLI one (`az login`),
     which live in those tools, not in Precursor;
   - Node.js (`npx`), which the built-in Playwright server needs, and WorkIQ
     when its preview toggle is off;
   - user MCP servers that run a command (stdio): its path, and Docker or
     `npx` if they need them. What the command found on the old machine stays
     there: variables it loaded from a wrapper script or a shell profile (an
     account, a password), a project folder and its virtual environment
     (rebuild it on the new machine);
   - user MCP servers over HTTP at the old machine's `127.0.0.1` or
     `localhost`: they can't be reached any more; remove them, or expose them
     as in the next section;
   - [Agents mode](/features/agents-mode): the Copilot CLI it runs is
     downloaded once per machine, outside the data directory, so install it
     again from **Settings → Agents** (**Install the Copilot CLI**);
   - installed plugins, and the variables of the instance's `.env`;
   - [remote access](/features/mobile#open-it-from-your-phone): start the
     tunnel on the new machine and pair your phone again, since the address is
     a new one;
   - Microsoft 365 servers (WorkIQ, Agent 365) may ask you to sign in again.
8. **Check the result**: open a few topics and chats, a canvas, a workflow and
   the Files of a workspace, and look at **Settings → MCP servers** for servers
   that fail to connect.

## 2. Expose the laptop's tools

1. Run an MCP server that speaks **streamable HTTP** on `127.0.0.1` of the
   laptop, limited to the folders and commands you want the gateway to use.
   Most file and shell MCP servers speak stdio only; they need a stdio to HTTP
   bridge, which Precursor does not ship yet.
2. Put it behind a private dev tunnel, signed in with the **same account** as
   the gateway (`devtunnel user login`). With the server on port 8765:

   ```sh
   devtunnel create laptop-tools
   devtunnel port create laptop-tools -p 8765
   devtunnel host laptop-tools
   ```

   `devtunnel show laptop-tools` prints the port's address, such as
   `https://abcd1234-8765.euw.devtunnels.ms/`.

## 3. Attach it on the gateway

1. On the gateway, signed in with the same account, get a connect token:

   ```sh
   devtunnel token laptop-tools --scopes connect
   ```

2. In **Settings → MCP servers**, add an HTTP server named after the laptop
   (`laptop`), with the port's address followed by the server's path (often
   `/mcp`), and one header: `X-Tunnel-Authorization` set to `tunnel <token>`.
3. Enable it. Its tools show as `laptop__<tool>`, so the model always knows
   which machine it is calling.

## Rough edges

- **The token lasts 24 hours.** After that the server can't be reached until
  you get a new token and paste it into the header again. The Entra ID (Azure
  CLI) sign-in of MCP servers does not pass the tunnel's relay.
- **An asleep laptop is an unreachable server**: the gateway handles it like
  any other ([when a server can't be reached](/features/mcp#when-a-server-can-t-be-reached)).
- **A dropped call is retried once.** If the tunnel drops during a call,
  Precursor retries it on a fresh session, so a command that had already run
  may run twice. Prefer read-only tools, and keep
  [approvals](/features/approvals) on for anything that writes.
- **The laptop exposes a port through the relay.** Only your account (or a
  connect token) gets through, but limit the server to what the gateway needs.
- **No local UI on the laptop.** Open the gateway from the laptop like from a
  phone; the tray and the [quick prompt](/features/quick-prompt) stay tied to a
  local instance.

## What comes next

The satellite mode ([#701](https://github.com/lrivallain/precursor/issues/701))
turns this around: the laptop connects out to the gateway, with no port and no
token to renew, and decides itself what it accepts to run. The laptop's local
UI ([#702](https://github.com/lrivallain/precursor/issues/702)), its folders in
Files and agents run on it
([#703](https://github.com/lrivallain/precursor/issues/703)) follow.
