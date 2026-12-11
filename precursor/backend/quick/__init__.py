"""The quick prompt bar (#594): a new chat or agent on any instance, from a global shortcut.

``precursor quick`` opens a small pywebview window (``window.py``) whose page
calls :class:`~precursor.backend.quick.api.QuickApi`. The tray keeps one such
window running hidden and shows it when the shortcut it registers
(``hotkey.py``) is pressed (``tray_hook.py``). Precursor Manager sets the
shortcut (``prefs.py``).
"""
