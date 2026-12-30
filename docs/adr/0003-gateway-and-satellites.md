# ADR-0003: A gateway instance and satellites that lend it their tools

- **Status:** proposed (draft, decisions agreed in discussion, no issue yet)
- **Date:** 2026-12-29

## Context

Precursor runs where its user works, usually a laptop. Remote access
(ADR-0002) lets a phone reach it through a tunnel, but only while that laptop
is on: when it sleeps, the conversations, workflows, reminders and agents all
stop with it.

Another machine can stay up for weeks (a VDI devbox), but moving the instance
there loses what only the laptop has: its local folders, its applications, its
shell. Today an instance is both things at once, so the user picks between
uptime and reach.

The two roles can be told apart:

- **State and turns**: conversations, workspaces, canvases, workflows,
  reminders, approvals, the model providers, cloud MCP servers. This must run
  all the time, on one machine.
- **Hands**: reading a folder, running a command, driving a desktop app. These
  are only needed while that machine is on, and may come from several
  machines.

Precursor already has the pieces this needs: named instances
(`instances.py`), a private dev tunnel with pairing and revocable sessions
(ADR-0002, `services/remote_access/`), an MCP client that namespaces tools per
server (`server__tool`) and keeps a durable tool catalogue (`tool_cache.py`),
and parked approvals.

## Decision

### Topology

1. **One gateway, any number of satellites.** The gateway is a full instance
   that holds all the state and runs every turn. A satellite is a light
   process on another machine (or the same one) that lends the gateway tools.
   A satellite stores no conversation and calls no model.
2. **The satellite opens the connection.** It keeps one outbound connection
   to the gateway; tool calls (gateway to satellite) and, later, the local UI
   (satellite to gateway) both travel on it. A satellite exposes no port, works
   behind any NAT, and is online exactly while that connection is open.
3. **Through the gateway's dev tunnel.** The satellite reaches the gateway
   through the private tunnel of remote access: it passes the relay with a
   tunnel connect token, then authenticates to the app with its own pairing
   session. No other network setup is required. A user with their own network
   (VPN, LAN) can still point a satellite at a plain URL.
4. **MCP over that channel.** The satellite is an MCP server; the gateway is
   its MCP client, through a new transport beside `stdio` and
   `streamable_http` that wraps the WebSocket the satellite opened. What the
   client already does (catalogue cache, failure descriptions, approvals,
   usage) applies, with one exception below.

   **A call sent to a satellite is never replayed.** Today `call_tool` retries
   once on a fresh session after a transport failure. For a satellite, the
   command may already have run when the channel dropped, so a retry could run
   it twice. A call that failed before it was sent may be retried; one that was
   sent and lost its result returns an "outcome unknown" error naming the
   satellite (the command may have run). Replaying safely would need the
   satellite to remember call ids across a reconnect; that is a later option,
   not v1.

   *Done in #703 (v3e):* each call carries an id (`_meta["precursor/call_id"]`)
   and the satellite keeps a journal of recent ids in memory (ten minutes, 200
   calls, 20 MB of results; past those caps a result gives way to the id alone,
   which is never forgotten before its ten minutes: past 100 000 of them, new
   calls are refused rather than any id dropped). No call starts while sharing
   is paused, and pausing stops those running. After a drop, the gateway waits up to 60 s for the
   same satellite process (`boot_id` in `hello`) and sends the call again once,
   with that id: the satellite answers from its journal (the kept result, or
   the call still running) or runs it if the first send never arrived. A
   restart, no reconnect in time, or a satellite without `replay` in its
   `hello` still gives "outcome unknown".
5. **Tools are named by satellite.** Each satellite is one MCP server entry
   named after it, so its tools are qualified like any other server's:
   `mac__fs_read`, `laptop__shell`. The model always picks the machine; the
   gateway never routes a call between two satellites on its own.

### Trust and policy

6. **The satellite decides what it runs.** Each satellite keeps its own
   policy (allowed folders, commands, capabilities) and refuses anything
   outside it, whatever the gateway asks. The gateway's approvals come on top
   of that policy, never instead of it. A compromised gateway gets what the
   satellites allow, not the machines.
   A folder where the satellite lets the gateway's agents run (`agents`,
   #703) is the one exception in degree: the satellite still checks every
   message sent to its Copilot CLI (the methods an agent uses, a session in
   that folder, no MCP server but its pipe back), but what the agent's shell
   then runs there is gated by the agent's approval policy, on the gateway.
   Allowing agents in a folder trusts the gateway with that account's shell.
7. **A satellite is a paired device.** It pairs like a phone (one-time code
   minted by a local request on the gateway) and is trusted like one
   (ADR-0002, §7): its session also opens the gateway's UI. It is listed and
   revoked with the other devices. Revoking it closes its connection and
   removes its tools. On the satellite's machine, the tray can cut the link at
   any time.

### Instances

8. **Two roles, one per instance.** A named instance is either *full* (what
   every instance is today) or a *satellite*. "Gateway" is not a third role:
   it is a setting of a full instance, like remote access, so a standalone
   instance becomes a gateway without a migration. An instance is never both
   a full instance and a satellite: one process, one policy.
9. **Roles mix freely on a machine.** A laptop can run `perso` (full) beside
   `mac` (satellite of the devbox's `work`), or two satellites of two
   gateways. The registry, ports, data-dir lock, login items and the tray's
   rows work as they do; a satellite's data dir holds its pairing, its policy
   and its logs. The name a satellite announces to the gateway defaults to its
   instance name and may be renamed on the gateway.
10. **No automatic role change for an instance with data.** A full instance
    with conversations is not turned into a satellite; the user adds a
    satellite instance beside it. A satellite can become a full instance, since
    it has nothing to lose.
11. **Desktop capabilities are not exclusive.** Several satellites on one
    machine may each enable desktop automation (AppleScript, UI). Avoiding two
    of them driving the desktop at once is left to the user.

### Availability

12. **An offline satellite keeps its tools listed.** The gateway keeps the
    last catalogue of every paired satellite (`tool_cache.py`), so the tool
    list stays stable across a disconnect and the prompt cache survives. A
    call to an offline satellite returns a clear error ("mac is offline").
    Tools go away only when the satellite is unpaired.
13. **Background turns fail clearly.** A workflow step or headless turn that
    calls an offline satellite gets the same error in v1. Waiting for the
    satellite to come back (through wakeups) is a later option, delivered in
    v3 (#703): a wakeup can wait for a satellite, and a workflow step that
    names one waits for it before it starts.
14. **The quick prompt bar's target is chosen per machine.** There is one
    global shortcut per machine; the Precursor Manager sets which instance it
    opens. On a laptop that is usually its satellite, which relays to the
    gateway once the local UI proxy exists (v2).

### Delivery

15. **In four steps.**
    - **v0, no code:** a full instance on the devbox, and an existing
      file or shell MCP server on the laptop, behind a tunnel, added as a user
      MCP server. This checks the use before building anything.
    - **v1:** the satellite role, the outbound channel and its MCP transport,
      pairing, presence, the satellite's policy, and a file and command runner
      on the satellite (from `cmd_runner`).
    - **v2:** the satellite as a local, authenticated proxy of the gateway's
      UI, with the tray and the quick prompt bar on it.
    - **v3:** satellite folders browsable in Files, background turns that wait
      for a satellite, agents mode sessions run on a satellite.

### The satellite's own settings

16. **What a satellite shares is managed on the satellite, by its own code.**
    The UI the laptop opens through its satellite (v2) is the gateway's: its
    pages and their scripts come from the gateway. So the satellite's settings
    (its policy, and what it later initiates) live in a **This satellite**
    area that the satellite serves itself, from its own install, on an origin
    of its own (another host name or port than the gateway's UI), with a
    local API its proxy answers and never relays. A gateway page may link to
    that area but cannot call it. The gateway shows what each satellite
    shares, read only, from its `hello`. Added with issue #719.

    *Amended with issue #726.* The gateway's UI on the laptop gets a native
    **This satellite** tab, built with its own components, and the
    satellite's API is split by what a change can do:

    - **Read** (link state, shared folders, rights, limits) and **narrow**
      are answered by the satellite's proxy on the UI's origin, never
      relayed. Whatever the gateway runs there (its bundle, its plugins, its
      canvases) can use them: reading tells it nothing `list_roots` doesn't,
      and narrowing can only take rights away.
    - **Widen** can only be *proposed* from the UI's origin. The satellite
      shows the exact change in a confirmation window of its own (its page,
      on its own origin, top-level, not frameable), whose Approve button
      waits a moment after the window gets focus. The gateway can propose,
      never approve.

    Narrow and widen are judged by **effective** rights, not by the edit:
    a change narrows only when no path ends up readable, writable or open to
    commands that wasn't before, and no limit goes up; anything else widens,
    and so does resuming. The deepest shared folder decides a path's rights,
    so removing a read-only folder nested in a writable one *widens* (its
    contents become writable) and needs approval, although it looks like a
    removal. Pausing, turning a right off and lowering a limit always narrow;
    removing a folder narrows unless a more permissive shared folder holds it.

    The satellite's own area stays, for use outside the UI and in Precursor
    Manager. It is no longer shown in a frame of the gateway's UI (#725 did,
    which gave up protection against clickjacking).

## Consequences

- The gateway becomes a single point of failure for the user's state. That is
  acceptable on a machine chosen for its uptime, but its backup and restore
  (`services/restore.py`) must be set up from v0.
- Moving from a laptop instance to a devbox gateway is a restore plus a
  re-attach of every attached folder: macOS paths mean nothing on Windows.
- A request that a satellite relays is remote for the gateway. The proxy of v2
  must never make it look local, or `require_local` routes would open to it.
- Satellites add a new R2 surface (pairing, the policy, the channel's
  authentication). Each step that touches them gets a human review of the
  diff.
- The satellite's own area (§16) is a second origin on the laptop. A browser
  can't hand a page a chosen folder's path, so the web page takes typed paths;
  the same page opened in Precursor Manager adds a native folder picker.
- A compromised gateway can read what a satellite shares and narrow it (or
  pause it) without asking: an annoyance, never an exposure. It can also open
  confirmation windows at will; it can't approve them, and their Approve
  button ignores a click timed to their opening.
- Until #726 ships, the area is framed in Settings (#725) and can be
  clickjacked by a compromised gateway's page; its own window and Precursor
  Manager aren't exposed to that.
- With desktop capabilities free (§11), two satellites on one machine can
  collide. If that proves to be a problem in use, a machine-wide lock like
  `claim_data_dir` can be added later.

## Open questions

- Whether a widening's confirmation should also be offered as a native
  dialog on the satellite's machine (decision 16 settles it as a window of
  the satellite's own page).
- Whether the gateway's own machine needs a satellite at all (its local tools
  already run in-process), for example to run them with fewer rights.
- How the satellite gets its tunnel connect token without the user copying it:
  inside the pairing exchange, or from a `devtunnel` sign-in on the satellite.
