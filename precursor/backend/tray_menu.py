"""The tray's menu: the Precursor Manager, the quick prompt, the build, and quit.

Everything about the instances themselves (open, start, stop, logs, data
folders) lives in the Precursor Manager window (#590), so the menu only opens
it. Built from a callable, so pystray rebuilds it on every ``update_menu()``
(each poll) and the update lines stay current.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from precursor.backend.tray import TrayApp

MANAGER_LABEL = "Manage instances…"
QUICK_LABEL = "Quick prompt…"


def build(app: TrayApp) -> Any:
    pystray = app.pystray()
    return pystray.Menu(lambda: items(app))


def items(app: TrayApp) -> list[Any]:
    pystray = app.pystray()
    return [
        # The default item: a click on the icon (Windows) opens the manager.
        pystray.MenuItem(MANAGER_LABEL, lambda *_: app.actions.open_manager(), default=True),
        # A new chat or agent on any instance (#594), with its shortcut when set.
        pystray.MenuItem(lambda _: quick_label(app), lambda *_: app.quick.show()),
        pystray.Menu.SEPARATOR,
        # Where this install stands (its version, or the build waiting), then
        # what a click does about it.
        pystray.MenuItem(lambda _: app._update_status(), lambda *_: None, enabled=False),
        pystray.MenuItem(
            lambda _: app._update_label(),
            app._update_action,
            enabled=lambda _: app._busy is None and not app._finishing_update,
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit tray", app._quit),
    ]


def quick_label(app: TrayApp) -> str:
    keys = app.quick.label()
    return f"{QUICK_LABEL}  {keys}" if keys else QUICK_LABEL
