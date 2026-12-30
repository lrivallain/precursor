---
title: Background app
---

# Background app

Run Precursor as a login item with a menu-bar icon and in-place updates, with no
terminal or checkout to keep around.

## One command to install

::: code-group

```bash [macOS / Linux]
curl -fsSL https://raw.githubusercontent.com/lrivallain/precursor/main/scripts/install.sh | sh
```

```powershell [Windows]
irm https://raw.githubusercontent.com/lrivallain/precursor/main/scripts/install.ps1 | iex
```

:::

This installs the latest build, registers it to start at login, and starts it.
The wheel already carries the SPA, the in-app docs and plugin frontends, so
there is no clone, `npm` or build step. Under the hood it runs `uv tool install`
for your channel, then `precursor service install`.

For tagged releases instead of the nightly build of `main`:

::: code-group

```bash [macOS / Linux]
PRECURSOR_CHANNEL=stable sh -c "$(curl -fsSL https://raw.githubusercontent.com/lrivallain/precursor/main/scripts/install.sh)"
```

```powershell [Windows]
$env:PRECURSOR_CHANNEL = 'stable'
irm https://raw.githubusercontent.com/lrivallain/precursor/main/scripts/install.ps1 | iex
```

:::

## Managing the instance

```bash
precursor service status      # running? port, since when (--json; exits non-zero when stopped)
precursor service start       # start a detached instance (idempotent)
precursor service stop
precursor service restart     # keeps the port
precursor service logs -n 100 # tail the instance log
precursor service data-dir    # print the data directory (--reveal opens it)
precursor service install     # run at login (app + tray) and start now (--no-tray, --port N)
precursor service uninstall   # remove the login items and stop it
precursor service check       # is there a newer build?
precursor service update      # install it and restart
```

The running instance is recorded in `runtime.json` in the data directory (pid,
port, URL, version); a stale record from a crash is cleared on the next
`status`. Concurrent starts never produce two instances.

### The login items

`precursor service install` registers the app and the tray icon:

| Platform | Login item | If the app crashes |
| --- | --- | --- |
| macOS | a launchd agent in `~/Library/LaunchAgents` | launchd restarts it |
| Linux | a systemd *user* unit in `~/.config/systemd/user` | systemd restarts it |
| Windows | a `Run` entry under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` | it stays stopped until started from Precursor Manager or `precursor service start` |

- **macOS:** re-running `install` leaves an unchanged, loaded login item alone,
  so macOS doesn't re-notify you about background items.
- **Windows:** the entry runs `precursor service start` through `pythonw` (no
  console window); it shows in Task Manager's *Startup apps*.
- Without the `tray` extra, the tray login item is skipped.

### Picking a port

If the configured port (default `8000`) is busy, `install` takes the next free
one and saves it to `.env` in the [data directory](#where-the-data-lives), so
the login item keeps using it:

```
Port 8000 is in use — Precursor will run on 8001 instead.
Port 8001 saved to /home/you/.local/share/precursor/.env
```

A port you chose (`PRECURSOR_PORT`, or `--port 8123`) is never moved: if it is
taken, the install stops with an error.

## The menu-bar icon

```bash
precursor tray
```

On Windows it sits in the notification area (pin it from the **^** overflow).
The tray needs the `tray` extra (`pystray`, `Pillow` and `pywebview` for
[Precursor Manager](#precursor-manager)), which the install script includes:

```bash
uv tool install --force "precursor-ai[tray]"
```

The tray is a separate process: quitting it doesn't stop Precursor. One icon
runs per data directory.

| Icon | Means |
| --- | --- |
| **Brand colour** | running |
| **Grey** | stopped |
| **Grey, with an ellipsis** | starting, stopping or updating |

The icon's tooltip says what runs (`Precursor — running on :8000`, or
`Precursor — 1 of 2 running` with [several instances](#several-instances)). Its
menu keeps three things:

```
Manage instances…
Quick prompt…  ⌥⇧Space
🟢 Up to date — 2026.9.0
Check for updates
Quit tray
```

| Entry | Does |
| --- | --- |
| **Manage instances…** | opens [Precursor Manager](#precursor-manager), where you open, start, stop and restart instances and reach their data folders and logs (also a click on the icon itself, on Windows) |
| **Quick prompt…** | opens the [quick prompt](/features/quick-prompt) bar, to start a chat or an agent on any instance; its global shortcut follows |
| status line | where this install stands, led by a bullet (below) |
| **Check for updates** | becomes *"Update to … and restart"* once a newer build exists |
| **Quit tray** | closes the icon only |

| Bullet | Status line |
| --- | --- |
| 🟢 | *Up to date*, with the installed version |
| 🟡 | *Update available*, with the version |
| 🔴 | *Could not check for updates* (offline, rate limited) |
| ⚪ | *Checking…*, or *Update checks are off* |

Everything the menu used to offer for an instance is in Precursor Manager, and
still in `precursor service …` from a terminal.

If the icon is older than the running app (for example after a manual
`uv tool install --force`), the update entry becomes **"Restart the icon
(running an older build)"**.

### Being told about a new build

Configure update checks in [Precursor Manager](#precursor-manager) (**Updates** at
the bottom of the instance list). One install serves every instance and an
update replaces it for all of them, so these settings are set once, for every
instance.

| Setting | Default | |
| --- | --- | --- |
| Update channel | Releases | *Releases* (tagged versions) or *Nightly* (see [Channels](#channels)) |
| Check for updates automatically | on | checks every half hour; when off, use *Check for updates* in the menu |
| Notify me when an update is available | off | a **system notification**, once per build (needs automatic checks on) |

The notification goes through the OS notification centre, so Focus / Do Not
Disturb apply; on macOS it is listed under *Script Editor*. The menu shows 🟡
either way, and nothing is ever installed on its own.

These preferences are stored in `update-prefs.json` beside the instance registry
(the default instance's data folder, unless you moved it) and shared by every [instance](#several-instances), so they apply
whether or not the app is running, and the channel also drives
`precursor service update`. For what you haven't changed there,
`PRECURSOR_UPDATE_CHANNEL` and `PRECURSOR_UPDATE_NOTIFY` supply the defaults, read from the environment
and the `default` instance's `.env`: a named instance's `.env` can't give it a
channel of its own.

## Updating in place

```bash
precursor service check
precursor service update
```

| Install | Detected as | Updated by |
| --- | --- | --- |
| `uv tool install precursor-ai` | `uv-tool` | reinstalling the published wheel |
| A clone run with `uv run precursor` | `source` | `git pull --ff-only` + a plugin frontend rebuild |

`GET /api/version/check` exposes the read-only check. Applying an update is
CLI/tray only.

### On Windows

Windows can't replace files a running program holds, so the update stops the
app and the icon, installs from a helper process (retrying while files are
locked), then restarts both. A Windows notification (shown as from *Windows
PowerShell*) says the update has started. The icon comes back as soon as the
install is done, grey with an ellipsis ("finishing an update") until the app
answers. Expect a minute or two of downtime; progress goes to
`logs\update.log`, and the returning icon reports success or the failure. A
failed install also posts a notification and restarts the previous build.

### Channels

| Channel | Tracks |
| --- | --- |
| `stable` (*Releases*, the default) | the latest tagged release |
| `nightly` | a prerelease of `main`, published after CI passes on that commit |

Pick one in Precursor Manager (**Updates**). An empty `PRECURSOR_UPDATE_CHANNEL` follows
the running build (dev version → nightly, tagged → stable). Nightly compares
commits rather than version numbers, and installs plugin wheels built from the
same commit.

### Extras

A `uv tool` update keeps the extras already installed (read from uv's receipt)
and asks for nothing more: a plugin extra such as `kanban` stays only if you
installed it. `PRECURSOR_UPDATE_EXTRAS` adds to that list; a `-name` entry
removes one.

If a **plugin** extra can't be resolved (not yet on your index, missing from a
mirror), the update retries once without it and says so:

```
Installed 2026.9.0. Skipped kanban — not installable from your index: …
```

Extras the app itself uses (`tray`, `postgres`) are never dropped. If your
install has a plugin extra your index will never serve, use
`PRECURSOR_UPDATE_EXTRAS=-kanban` (for example) to stop asking for it.

## Reading the log

The app writes `precursor.log` in `logs/` under the
[data directory](#where-the-data-lives), however it was started, through a
rotating handler (`PRECURSOR_LOG_FILE_MAX_BYTES`, 5 MB;
`PRECURSOR_LOG_FILE_BACKUPS`, 3).

```bash
precursor service logs -n 100   # same file as "Log file" in Precursor Manager
```

::: details The other files in `logs/`
The others only catch what logging can't (import errors, early tracebacks,
native crashes):

| File | Written by |
| --- | --- |
| `precursor.log` | the app (rotating; `precursor.log.1`, …) |
| `tray.log` | the menu-bar icon |
| `precursor.out.log` | the raw output of a supervisor-started child, reset at each start |
| `launchd.app.err.log`, `launchd.tray.err.log` | launchd (macOS) |
| `windows.app.out.log`, `windows.tray.out.log` | the login items (Windows) |
| `update.log` | the out-of-process updater (Windows) |

On Linux, systemd captures stderr to the journal
(`journalctl --user -u precursor`).
:::

## Where the data lives

| Installed as | Database | Data directory |
| --- | --- | --- |
| A source checkout | `./precursor.db` | `./.precursor` |
| A wheel | `<user data dir>/precursor.db` | `<user data dir>` |

*User data dir* is `~/Library/Application Support/Precursor` on macOS,
`$XDG_DATA_HOME/precursor` (or `~/.local/share/precursor`) on Linux, and
`%APPDATA%\Precursor` on Windows. `PRECURSOR_DATABASE_URL` and
`PRECURSOR_DATA_DIR` override both. A [named instance](#several-instances)
keeps both in its own directory.

A checkout keeps its own database next to its code and `precursor --dev` picks a
free port, so development never collides with the installed instance.

## Several instances

Run more than one Precursor side by side, for example one for work and one for
personal use. Each named instance has its own port, database, data directory
and `.env`. An instance added with `--role satellite` lends this machine's
tools to an always-on gateway and serves that gateway's UI on its port
([always-on gateway](/features/gateway)); Manager shows its gateway and whether
it is connected, and **Manage sharing** opens what it shares, with a folder
picker:

```bash
precursor instance add work
precursor instance add personal --color "#2f81f7"
precursor instance list
```

`add` creates `<user data dir>/instances/<name>/` (in a checkout:
`.precursor/instances/<name>/`) with a `.env` that pins a port no other
instance uses. The install you already had is the `default` instance and keeps
its data and port.

Select an instance for any command with `--instance` (before the subcommand)
or `PRECURSOR_INSTANCE`:

```bash
precursor --instance work service start
precursor --instance personal service logs
PRECURSOR_INSTANCE=work precursor service status
```

`precursor instance remove <name>` takes an instance out of the list and leaves
its data. Add `--delete-data` to delete its directory too; this can't be undone.
A running instance has to be stopped first.

`start`, `stop`, `restart` and `status` take `--all` to act on every instance
(`restart --all` restarts the running ones; `status --all` also shows an
instance run in a terminal as *running*, and *listening* when only its port
answers; with `--json` it prints a list):

```bash
precursor service start --all
precursor service status --all --json
```

Each instance has its own login item, installed with
`precursor --instance <name> service install`. It is named after the instance:
`io.github.lrivallain.precursor.<name>` (launchd), `precursor-<name>.service`
(systemd), `Precursor <name>` (Windows Run entry). The `default` instance keeps
the names it always had. `uninstall` removes the selected instance's login
item; the menu-bar icon's login item goes with the last one. `tray` is reserved
and can't be an instance name.

`precursor service update` stops the running instances, updates once (they all
run the same install), and starts exactly those again.

When more than one instance is registered, each window says which one it is:
the tab title ends with the instance's name (`Chats · Precursor · work`), the
logo takes the instance's colour (in the tab's favicon and everywhere it shows
in the app; the `default` instance keeps the blue one unless you give it a
colour), the browser's or the
installed app's title bar is tinted with it where the browser supports it, and
a dot of that colour marks the avatar in the sidebar footer. A window already
open picks up a newly added instance when it is reloaded.

Choose the colour when adding the instance (`--color`), or change it later:

```bash
precursor instance set work --color violet
precursor instance set personal --color "#22c55e"
precursor instance set personal --clear-color
precursor instance set default --color teal
```

A colour is a hex value or one of `sky`, `cyan`, `teal`, `emerald`, `green`,
`orange`, `red`, `rose`, `pink`, `violet`, `indigo`, `slate`. Without
one, the instance gets a colour picked from its name, and `default` keeps the
Precursor logo. A change shows on the next reload of a window, with no restart.
Prefer a colour well apart from the logo's own blue, which marks an uncoloured
`default`.

One menu-bar icon serves them all: it shows as running while any instance
runs, its tooltip counts them, and **Manage instances…** lists every one in
[Precursor Manager](#precursor-manager). `precursor tray --start` still starts
only the `default` instance; give a named instance its own login item to start
it at login.

### Precursor Manager

**Manage instances…** in the menu-bar icon's menu (or `precursor manager` in a
terminal) opens a window listing every instance: its colour, state, port,
version and data folder. From there you can:

- open, start, stop or restart an instance, or start and stop them all;
- open its data folder, its log (also tailed live in the window) or its `.env`
  (the place to look when its settings can't be read);
- turn its login item on or off;
- add an instance (name, port, colour), recolour one with a named or a custom
  colour, rename it, or remove it, optionally with its data folder;
- choose the [update channel](#being-told-about-a-new-build) and whether the
  icon checks for and notifies about new builds, for every instance at once
  (**Updates** at the bottom of the instance list);
- set or turn off the [quick prompt](/features/quick-prompt)'s global shortcut
  (**Quick prompt** at the bottom of the instance list).

A running instance can't be renamed or removed: stop it first. `default` can't
be removed. Renaming moves the data
folder Precursor created for it (`instances/<name>`) and keeps its colour and
its login item; a folder you pointed the registry at keeps its path. A rename is
refused while the instance's `.env` names its folder by its full path, since
that setting would still point at the old place: edit it first. The same rename works from
a terminal:

```bash
precursor instance rename personal home
```

`default` can be renamed and recoloured too, even while it runs, but it keeps
`default` as its name in commands (`--instance default`), for its login item and
its data folder: the new name is only the one shown, in Precursor Manager, the
quick prompt and the app's tab title. Rename it back to `default` to drop it. A
named instance can't take the name `default` is shown as.

```bash
precursor instance rename default home
```

The window uses the system's own web view (WebKit on macOS, WebView2 on
Windows, GTK or Qt on Linux) through [pywebview](https://pywebview.flowrl.com/),
installed with the `tray` extra. It runs inside the installed Precursor, so
there is no separate app to install or sign. Windows needs the Microsoft Edge
WebView2 Runtime (included in Windows 11 and current Windows 10); on Linux
pywebview needs a GUI backend (GTK with WebKit2, or Qt). Without them,
`precursor manager` says what is missing. Everything it does for an instance is
also available from `precursor instance …` and `precursor --instance <name> service …`.

### What instances still share

Some things live outside the data directory, so every instance uses the same
ones unless you separate them in that instance's `.env`
(`<data dir>/instances/<name>/.env`):

| Shared by default | To give an instance its own |
| --- | --- |
| [Skills](/features/skills-memory) in `~/.copilot/skills` | `PRECURSOR_SKILLS_DIR=/path/to/work-skills` |
| The Playwright browser profile, and the sign-ins saved in it | `PRECURSOR_PLAYWRIGHT_PROFILE_DIR=/path/to/work-profile` |
| The active GitHub CLI account | `PRECURSOR_GITHUB_CLI_USER=your_work_login` ([see below](#pinning-the-github-account)) |
| The Azure CLI sign-in (`az login`) | Shared for now. `AZURE_CONFIG_DIR` is read by `az` itself, not by Precursor, so a line in the instance's `.env` doesn't reach it: it has to be in the environment that starts the instance (`AZURE_CONFIG_DIR=/path/to/work-azure precursor --instance work service start`, after `az login` with the same variable). A login item doesn't carry it, so an instance started by its login item (at login, or by `service start` once one is installed) uses the shared sign-in |
| The `devtunnel` sign-in for [mobile access](/features/mobile) | Shared: each instance creates its own tunnel, under the same account |

Each instance's database counts as one installation for
[anonymous usage data](/features/telemetry), which is opt-in per instance.

## Pinning the GitHub account

With several accounts in the GitHub CLI, `gh auth token` follows whichever is
active. Pick one in **Settings → GitHub → GitHub account**, or pin a default
for the login item:

```bash
PRECURSOR_GITHUB_CLI_USER=your_login
```

A token saved in **Settings → GitHub** still takes precedence.

## See also

- [Installation](/guide/installation) — all install options
- [Configuration reference](/reference/configuration) — every variable
- [Storage & retention](/features/storage) — what accumulates in the data directory
