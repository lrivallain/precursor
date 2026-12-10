"""What a turn is told about delegating to sub-sessions (when the tools are exposed)."""

from __future__ import annotations


def sessions_prompt(conversation_id: str) -> str:
    return (
        "Sub-sessions: you can delegate a self-contained task to a new chat, topic or agent "
        "with spawn_session, and keep working while it runs. "
        f"This conversation's conversation_id is {conversation_id}; a sub-session you "
        "spawn is always this conversation's child. By default you get an automatic "
        "message with the outcome when the sub-session finishes, so end your turn instead "
        "of polling it; use "
        "get_session_status, read_session, send_to_session or cancel_session when you need "
        "to. Give each sub-session a complete brief: it sees none of this conversation."
    )
