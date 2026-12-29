---
title: Always-on gateway (WIP)
---

# Always-on gateway (WIP)

Run your main Precursor on a machine that never sleeps, and still reach the
tools of your laptop whenever it is on.

::: warning Experimental
Satellites ([#701](https://github.com/lrivallain/precursor/issues/701)) are new.
The laptop's own UI through its satellite
([#702](https://github.com/lrivallain/precursor/issues/702)), its folders in
Files and agents run on it ([#703](https://github.com/lrivallain/precursor/issues/703))
come later.
:::

## What runs where

- **The gateway** is a full Precursor on an always-on machine (a VDI, a
  devbox, a home server). It holds your conversations, workspaces, workflows
  and reminders, runs every turn, and is the one your phone pairs with.
- **A satellite** is a light Precursor on another machine, such as your laptop.
  It connects out to the gateway through the gateway's private tunnel and lends
  it tools: reading and searching the folders it shares, and, where you allow
  it, writing files and running commands. It stores no conversation and calls
  no model. When the laptop sleeps, its tools say so; everything else keeps
  running.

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
   laptop's tools come through a satellite (next section), not through its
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

## 2. Add the laptop as a satellite

1. **On the gateway**, with the tunnel started, open **Remote access** from
   the persona menu, choose **Add a satellite**, give it a name (`laptop`,
   `mac`) and choose **Make a pairing link**. Its tools will be named after
   it: `mac__read_file`, `mac__run_command`.
2. **On the laptop**, with Precursor installed, run the three commands it
   shows, in a terminal:

   ```sh
   precursor instance add mac --role satellite
   precursor --instance mac satellite pair "precursor-satellite:1:..."
   precursor --instance mac satellite run
   ```

   The link works once, for 30 minutes. A satellite instance has no app of its
   own: it opens no port, starts no database, and `precursor --instance mac`
   alone runs the satellite.
3. **Choose what it shares** before the gateway can see anything: the pair
   command prints the path of the satellite's `policy.json`. List the folders
   there:

   ```json
   {
     "roots": [
       { "path": "/Users/me/projects", "write": true, "commands": true },
       { "path": "/Users/me/Documents", "write": false, "commands": false }
     ]
   }
   ```

   A root only allows reading and searching unless `write` or `commands` turns
   on writing files or running commands there. The satellite reads the file
   again on every call, so an edit applies at once. The full list of keys is
   in the [configuration reference](/reference/configuration#satellites).
4. **Use it.** The satellite shows in **Settings → MCP servers** like any
   server, switched on, and in **Remote access** with a dot that says whether
   it is connected. A turn sees its tools. Reading and searching are marked
   read-only; writing a file and running a command are not, so they go through
   your [approval](/features/approvals) policy like any tool that changes
   something.

### How a satellite behaves

- **It decides what it runs.** The policy is enforced on the satellite,
  whatever the gateway asks: a path outside its folders is refused, a link
  inside a folder that leads out of it too, and writing or running commands
  where the policy doesn't allow it. A command runs on the laptop itself, in
  the folder it names, with the user's login shell, and without Precursor's
  own variables. The folder is only where it starts: a command can reach
  anything your account can, so turn `commands` on only where you would run
  what the gateway's model asks.
- **Offline, its tools stay listed.** A call then answers that the satellite
  is offline, at once: nothing was sent, so nothing ran. A background turn or
  a workflow step gets the same answer.
- **A call is never sent twice.** If the connection drops while a call runs,
  the answer is "outcome unknown": the command may have run, and Precursor
  doesn't retry it.
- **It stays connected on its own.** It reconnects after a drop or a gateway
  restart, and the gateway hands it a fresh tunnel token every 12 hours. After
  a long absence (a laptop off for days), that token may have run out: a
  satellite signed in to the dev tunnels CLI with the same account gets a new
  one by itself; otherwise, pair it again.
- **Signing it out** (in **Remote access**, or by stopping the tunnel with its
  devices signed out) cuts it within 30 seconds and removes its tools;
  `satellite run` then stops and says to pair again.

`precursor --instance mac satellite status` shows the gateway, the shared
folders and whether it runs.

## Without a satellite: an MCP server by hand

Any MCP server that speaks streamable HTTP can also be attached to the gateway
through a private dev tunnel, without installing Precursor on the other
machine:

1. On that machine, signed in with the **same account** as the gateway
   (`devtunnel user login`), put the server (here on port 8765) behind a
   tunnel:

   ```sh
   devtunnel create laptop-tools
   devtunnel port create laptop-tools -p 8765
   devtunnel host laptop-tools
   ```

2. On the gateway, get a connect token with
   `devtunnel token laptop-tools --scopes connect`, then add an HTTP server in
   **Settings → MCP servers** with the port's address followed by the server's
   path (often `/mcp`) and one header: `X-Tunnel-Authorization` set to
   `tunnel <token>`.

That token lasts 24 hours and has to be pasted again after that; a call that
drops is retried once, so a command could run twice; and the machine exposes a
port through the relay. A satellite has none of these limits.

## Rough edges

- **No login item for a satellite yet.** Keep `satellite run` going in a
  terminal, or start it at login with your system's own tools.
- **No local UI on the laptop.** Open the gateway from the laptop like from a
  phone; the tray and the [quick prompt](/features/quick-prompt) stay tied to a
  local instance ([#702](https://github.com/lrivallain/precursor/issues/702)).
- **One code at a time.** A new pairing link voids the previous one that wasn't
  used yet.
