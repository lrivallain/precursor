"""The tray's menu: flat for one instance, a submenu per instance for several.

Built from a callable, so pystray rebuilds it on every ``update_menu()`` (each
poll): an instance added or removed from the CLI shows up without a restart.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from precursor.backend import tray_instances
from precursor.backend.tray_instances import Row

if TYPE_CHECKING:
    from precursor.backend.tray import TrayApp

LOG_LABEL = "Open log file"
MANAGER_LABEL = "Manage instances…"


def _idle(app: TrayApp) -> Any:
    def enabled(_: object) -> bool:
        return app._busy is None

    return enabled


def build(app: TrayApp) -> Any:
    pystray = app.pystray()
    return pystray.Menu(lambda: items(app))


def items(app: TrayApp) -> list[Any]:
    pystray = app.pystray()
    head = [
        pystray.MenuItem(lambda _: app._title(), lambda *_: None, enabled=False),
        pystray.MenuItem(lambda _: app._update_status(), lambda *_: None, enabled=False),
        pystray.Menu.SEPARATOR,
        # Above both menus: adding an instance is how one becomes several.
        pystray.MenuItem(MANAGER_LABEL, lambda *_: app.actions.open_manager()),
        pystray.Menu.SEPARATOR,
    ]
    body = _several(app, pystray) if len(app._rows) > 1 else _single(app, pystray)
    tail = [
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(
            lambda _: app._update_label(),
            app._update_action,
            enabled=lambda _: app._busy is None,
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit tray", app._quit),
    ]
    return [*head, *body, *tail]


def _single(app: TrayApp, pystray: Any) -> list[Any]:
    """One instance: the menu it always had."""
    idle = _idle(app)
    return [
        pystray.MenuItem(
            "Open Precursor",
            app._open,
            default=True,
            enabled=lambda _: app._running and app._busy is None,
        ),
        # Deliberately not gated on the instance running: the database and
        # the logs are exactly what you want to reach when it *won't* start.
        pystray.MenuItem(app._reveal_label(), app._reveal_data_dir),
        pystray.MenuItem(LOG_LABEL, app._open_log),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Start", app._start, visible=lambda _: not app._running, enabled=idle),
        pystray.MenuItem("Stop", app._stop_instance, visible=lambda _: app._running, enabled=idle),
        pystray.MenuItem("Restart", app._restart, visible=lambda _: app._running, enabled=idle),
    ]


def _several(app: TrayApp, pystray: Any) -> list[Any]:
    rows = list(app._rows)
    busy = app._busy is not None
    first = tray_instances.first_running(rows)
    return [
        # A click on the icon (Windows) opens the first running instance.
        pystray.MenuItem(
            "Open Precursor",
            lambda *_: app.actions.open(first) if first else None,
            default=True,
            visible=False,
        ),
        *(pystray.MenuItem(row.label, _submenu(app, pystray, row)) for row in rows),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(
            "Start all",
            lambda *_: app.actions.start_all(),
            enabled=not busy and tray_instances.startable(rows),
        ),
        pystray.MenuItem(
            "Stop all",
            lambda *_: app.actions.stop_all(),
            enabled=not busy and first is not None,
        ),
    ]


def _submenu(app: TrayApp, pystray: Any, row: Row) -> Any:
    actions = app.actions
    instance = row.instance
    idle = _idle(app)
    if row.error:
        status: list[Any] = [
            pystray.MenuItem(row.error, lambda *_: None, enabled=False),
            pystray.Menu.SEPARATOR,
        ]
    else:
        status = []
    lifecycle: list[Any] = []
    if row.running:
        lifecycle = [
            pystray.MenuItem("Stop", lambda *_: actions.stop(instance), enabled=idle),
            pystray.MenuItem("Restart", lambda *_: actions.restart(instance), enabled=idle),
        ]
    elif not row.error:
        # An unreadable instance can't be started; it shows only while it runs.
        lifecycle = [pystray.MenuItem("Start", lambda *_: actions.start(instance), enabled=idle)]
    return pystray.Menu(
        *status,
        pystray.MenuItem("Open", lambda *_: actions.open(row), enabled=lambda _: row.running),
        pystray.Menu.SEPARATOR,
        *lifecycle,
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(app._reveal_label(), lambda *_: actions.reveal(instance)),
        pystray.MenuItem(LOG_LABEL, lambda *_: actions.open_log(row)),
    )
