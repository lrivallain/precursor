---
title: Always-on gateway (WIP)
---

# Always-on gateway (WIP)

Run your main Precursor on a machine that never sleeps, and still reach the
tools of your laptop whenever it is on.

::: warning Experimental
Satellites ([#701](https://github.com/lrivallain/precursor/issues/701),
[#702](https://github.com/lrivallain/precursor/issues/702)) are new. Agents
and workflow steps get their tools, conversations and workflow steps can wait
for one that is offline, their folders can be
[browsed in Files](/features/workspaces#a-satellite-s-folders), and an agent
or a workflow step can [run on one](#an-agent-that-runs-on-the-laptop)
([#703](https://github.com/lrivallain/precursor/issues/703)).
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
     says how to fix each one: **Change folder…** on each attached workspace);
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

   The link works once, for 30 minutes. A satellite instance has no database
   and no app of its own: `precursor --instance mac` alone runs the satellite,
   and so do `precursor --instance mac service start` and its login item
   (`service install`, or **Start at login** in Precursor Manager).
3. **Choose what it shares** before the gateway can see anything. With the
   satellite running, open **This satellite** (next section): add the folders
   and turn on writing or commands where you want them. You can also edit its
   `policy.json` by hand (the pair command prints where it is):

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
   something. **Files** lists it under **Satellites**: its shared folders,
   [read only](/features/workspaces#a-satellite-s-folders).

### Satellites for agents and workflow steps

An [agent](/features/agents-mode/running#picking-which-tool-servers-an-agent-gets-per-agent)
or a [workflow step](/features/workflows/steps#picking-which-tool-servers-a-step-gets)
gets a satellite's tools like any other server: pick it in its **MCP servers**
row, or leave the row on **All**. The agent still runs on the gateway; only its
calls to `mac`'s tools go to the laptop.

- The agent's approval policy decides, from the same read-only marks:
  `balanced` reads and searches without asking and asks before writing a file
  or running a command, `manual` asks for everything, and **`autonomous` asks
  for nothing**. A scheduled workflow step on `autonomous` runs commands on
  your laptop with nobody watching, within its `policy.json`: keep `commands`
  off where that isn't what you want.
- The satellite's tools reach the agent through the gateway itself, on
  `127.0.0.1`, with a key that changes at every start: no other program,
  phone or satellite can use that way in. A gateway bound to one LAN address
  only (not `127.0.0.1` or `0.0.0.0`) gives agents no satellite tools.
- Calls to one satellite run side by side, so a long command of one agent
  doesn't hold up the others or your chats. Stopping an agent doesn't stop a
  command it already sent: that command runs until it ends or reaches the
  satellite's `command_timeout_seconds`.

### An agent that runs on the laptop

An [agent](/features/agents-mode) can also run **on** the satellite: its
Copilot CLI is the laptop's, so its shell, its files and its own tools are
the laptop's, in a folder you shared for that. The gateway still drives it:
its timeline, approvals, budget, artifacts and `precursor` tools stay on the
gateway.

1. **On the laptop**, install the [Copilot CLI](https://github.com/github/copilot-cli)
   and sign it in (`copilot` on the `PATH`, or `COPILOT_CLI_PATH`). In
   **This satellite**, turn **Agents** on for the folder the agent works in
   (`"agents": true` in `policy.json`).
2. **On the gateway**, choose **Run on** in the agent's start form or its
   settings, or for one step in the workflow step editor: the satellite, then
   the folder (the satellite's **Agents** folders are suggested; a folder
   inside one works too). Only satellites that are online with a Copilot CLI,
   and whose tools are on, are offered (a CLI installed later shows once the
   satellite reconnects). The agent's header then reads "on mac · /Users/me/projects/x".
   A [definition file](/features/definitions) says it with
   `runs_on: {satellite: mac, folder: /Users/me/projects/x}`, and a file that
   moves an agent or a step to a satellite is held for review like any other
   widening.

- **What it can reach.** `agents` is like `commands`, and more: the agent's
  shell runs anything your account can, with the agent's
  [approval policy](/features/agents-mode/running#approval-policy-per-agent)
  deciding what it asks first (`autonomous` asks for nothing): turning
  **Agents** on trusts the gateway with your account's shell in that folder.
  The satellite reads every message the gateway sends its CLI and refuses
  (answering with an error) any method an agent doesn't use, a session whose
  folder isn't under an `agents` folder or that sets anything else than the
  gateway's usual settings (no extra folders, no plugins or hooks from disk),
  and any MCP server other than its own pipe back. An approval only ever
  answers the one request (never "always allow here"). It refuses a Copilot
  CLI that doesn't check its connection token, and stops the CLI, with what
  its agents started, when the link drops or is paused, or when a folder
  loses **Agents**.
- **Its tools.** Its MCP servers run on the gateway, reached through the
  satellite: `precursor`, the other servers it is scoped to (a command, run on
  the gateway), and those the gateway reaches over HTTP (GitHub, a signed-in
  server, another satellite's tools), bridged by a small process on the
  gateway. Their credentials (your GitHub token, OAuth sign-ins) never reach
  the laptop.
- **A workflow step on it** runs its agent there for that step only. If the
  satellite is offline, the step [waits for it](#how-a-satellite-behaves)
  like a step that needs its tools.
- **Its conversation lives on the laptop.** Resume continues it there; an
  agent moved to another machine starts a new conversation. If the laptop
  goes offline mid-turn, the run is **interrupted** at once: resume it once
  it is back.
- The CLI starts with the satellite's first agent and stops when the link
  does; it logs to `logs/copilot-cli.log` in the satellite's data
  directory, and keeps its sessions in `copilot-home/` there.

### The laptop's own window on the gateway

While the satellite runs, its own address (`http://127.0.0.1:<its port>`,
shown by Precursor Manager and `satellite status`) opens the **gateway's**
UI, with no pairing of that browser: the satellite relays it through the
tunnel with its own session. The menu-bar icon and Precursor Manager start,
stop and open it like any instance, and Manager shows which gateway it serves
and whether it is connected.

- It has a phone's rights on the gateway: Remote access, the plugin
  installer, attaching a folder and the OpenAI-compatible endpoint's key stay
  on the gateway's own machine.
- Only pages opened on the laptop get through: a page from another site
  can't use the address to reach the gateway.
- When the gateway can't be reached, or has signed the satellite out, the
  address shows a page that says so.

### This satellite: what it shares, managed on the laptop

Through a satellite, **Settings → This satellite** (also in the persona menu)
manages what the laptop shares, as a tab of the app:

- **Shared folders**: add a folder by its path (checked as you type), turn
  **Writing** and **Commands** on or off for each, remove it.
- **Limits**: the longest command, the largest read and write.
- **Pause sharing**: closes the link to the gateway, which then sees the
  satellite as offline, until **Resume**, even after a restart. The gateway's
  UI still opens on the laptop.

A change that **shares less** (pausing, removing a folder, turning a right off,
lowering a limit) applies at once. A change that **shares more** (adding a
folder, turning Writing or Commands on, raising a limit, resuming) asks first:
the satellite opens a small window of its own showing exactly what changes,
and applies it only once you choose **Approve** there. What counts is what
each path ends up with: removing a read-only folder inside a writable one makes
its contents writable, so it asks too.

That window, and the satellite's own settings page
(`http://[::1]:<its port>/_satellite/`, **Open on this machine** in the tab, or
**Manage sharing** in Precursor Manager with a **Choose…** folder picker), are
served by the satellite on an origin the gateway's UI has never used, and no
other page can show them in a frame. So the gateway can read what the laptop
shares and take rights away, but it can't share more without you approving it
on the laptop. Without IPv6 on the laptop, the satellite runs without its own
page (its log says so): the tab still reads and narrows, and sharing more means
editing `policy.json` by hand. On the gateway, **Remote access** shows each
connected satellite's folders and rights, read only.

Set the [quick prompt](/features/quick-prompt) to open on the satellite, and a
prompt sent from the laptop starts a chat or an agent on the gateway.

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
  is offline, at once: nothing was sent, so nothing ran.
- **Work can wait for it to come back.** A topic, chat or agent that gets
  "offline" can [pause and wake up](/features/scheduler#waiting-for-a-satellite)
  as soon as the satellite reconnects, rather than give up. A
  [workflow step](/features/workflows/running#waiting-for-a-satellite) whose
  tools name the satellite doesn't start until it is back, for up to an hour
  by default.
- **A call never runs twice.** If the connection drops while a call runs,
  the gateway waits up to a minute for the satellite to come back, then asks
  for that call again by its id: the satellite answers from what it kept (the
  result, or the call still running), without running it again. Only if it
  doesn't come back in time, or restarted in between, is the answer
  "outcome unknown": the command may have run, and Precursor doesn't retry it.
  The satellite keeps its recent calls in memory only, for ten minutes (a call
  asked for after its result gave way says it ran, and doesn't run again).
  Pausing sharing, or a sign-out, stops a call still running.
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

- **One code at a time.** A new pairing link voids the previous one that wasn't
  used yet.
