"""MCP sub-sessions (#575): a conversation spawned, driven and read by another one.

``spawn`` creates the child and starts (or queues) it within the limits,
``runner`` runs its turns, ``handback`` tells the parent when it rests,
``queue`` starts queued children as slots free up, ``status`` answers what the
tools and the UI read. ``SubSessionTicker`` (``services/sub_session_ticker``)
drives the queue and the pending hand-backs.
"""
