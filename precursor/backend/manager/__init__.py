"""Precursor Manager (#590): a desktop window listing and managing every instance.

``window`` opens the built ``manager.html`` in the OS web view (pywebview), in
its own process; the page reaches Python only through ``api.ManagerApi``, the
window's ``js_api`` bridge. No HTTP route serves any of it.
"""
