"""The supported import surface for Precursor plugins.

Plugins should import from ``precursor.plugin_api`` rather than reaching into
``precursor.backend.*``: this module is the contract we keep stable, while the
internals behind it move freely between releases. It bundles the plugin
registry, the FastAPI dependencies a plugin needs to talk to the database and
settings, the GitHub helpers core already maintains, conversations a plugin
can own, read, search and start, the assistant's turns and the plugin's own
lines in any topic or chat (with the approvals those turns wait on, and the
conversations it took part in),
references to canvases, live sessions and messages it can find, read, link to
and show again, and the credentials of the Azure Speech resource set in
Settings.

A plugin declares itself with an entry point::

    [project.entry-points."precursor.plugins"]
    my_plugin = "my_pkg.plugin:register"

and implements ``register(registry: PluginRegistry) -> None``.
"""

from __future__ import annotations

from precursor.backend.config import Settings, get_settings
from precursor.backend.db import SessionLocal, get_session
from precursor.backend.models import Topic
from precursor.backend.plugins import FrontendExtension, PluginRegistry
from precursor.backend.plugins.settings import (
    get_settings as get_plugin_settings,
)
from precursor.backend.plugins.settings import (
    read_settings as read_plugin_settings,
)
from precursor.backend.plugins.settings import (
    write_settings as write_plugin_settings,
)
from precursor.backend.schemas.conversation_llm import ConversationLLMSelection
from precursor.backend.schemas.issues import IssueComment, IssueDetail, IssueLabel
from precursor.backend.services.app_settings import (
    resolve_global_github_repo,
    resolve_issue_associations_enabled,
)
from precursor.backend.services.canvases import CanvasError
from precursor.backend.services.github_auth import resolve_github_token
from precursor.backend.services.github_client import (
    GitHubClient,
    GitHubInsufficientScopeError,
    GitHubRepoNotAccessibleError,
)
from precursor.backend.services.github_context import (
    require_github_repo,
    require_github_token,
)
from precursor.backend.services.plugin_activity import PluginConversation, plugin_conversations
from precursor.backend.services.plugin_approvals import (
    PendingApproval,
    decide_approval,
    pending_approvals,
    resume_assistant,
)
from precursor.backend.services.plugin_canvases import (
    CanvasRef,
    LLMCallFailed,
    canvas_guide,
    generate_text,
    write_html_canvas,
)
from precursor.backend.services.plugin_chats import (
    OwnedChat,
    archive_chat,
    create_chat,
    discard_chat,
    owned_chats,
    rename_chat,
)
from precursor.backend.services.plugin_conversations import (
    AssistantAnswer,
    SearchHit,
    ask_assistant,
    ensure_chat,
    find_conversation,
    read_conversation,
    recent_conversations,
    search_content,
    search_hits,
    send_to_conversation,
    start_conversation,
)
from precursor.backend.services.plugin_lines import (
    append_chat_message,
    append_message,
    recent_chat_messages,
    recent_messages,
)
from precursor.backend.services.plugin_references import (
    CanvasEntry,
    LiveInsight,
    LiveSessionDigest,
    Reference,
    TranscriptLine,
    conversation_canvases,
    embed_canvas,
    find_canvases,
    find_reference,
    get_canvas,
    message_reference,
    read_canvas_text,
    read_live_session,
)
from precursor.backend.services.plugin_targets import (
    ChatLine,
    ConversationRef,
    PluginConversationError,
)
from precursor.backend.services.plugin_tools import ToolInfo, ToolServer, call_tool, tool_servers
from precursor.backend.services.stt import (
    SpeechAuthError,
    SpeechServiceAuth,
    resolve_speech_service_auth,
)

#: Bumped when a backwards-incompatible change lands in this module. Plugins can
#: assert against it to fail loudly rather than mysteriously.
PLUGIN_API_VERSION = 1

__all__ = [
    "PLUGIN_API_VERSION",
    "AssistantAnswer",
    "CanvasEntry",
    "CanvasError",
    "CanvasRef",
    "ChatLine",
    "ConversationLLMSelection",
    "ConversationRef",
    "FrontendExtension",
    "GitHubClient",
    "GitHubInsufficientScopeError",
    "GitHubRepoNotAccessibleError",
    "IssueComment",
    "IssueDetail",
    "IssueLabel",
    "LLMCallFailed",
    "LiveInsight",
    "LiveSessionDigest",
    "OwnedChat",
    "PendingApproval",
    "PluginConversation",
    "PluginConversationError",
    "PluginRegistry",
    "Reference",
    "SearchHit",
    "SessionLocal",
    "Settings",
    "SpeechAuthError",
    "SpeechServiceAuth",
    "ToolInfo",
    "ToolServer",
    "Topic",
    "TranscriptLine",
    "append_chat_message",
    "append_message",
    "archive_chat",
    "ask_assistant",
    "call_tool",
    "canvas_guide",
    "conversation_canvases",
    "create_chat",
    "decide_approval",
    "discard_chat",
    "embed_canvas",
    "ensure_chat",
    "find_canvases",
    "find_conversation",
    "find_reference",
    "generate_text",
    "get_canvas",
    "get_plugin_settings",
    "get_session",
    "get_settings",
    "message_reference",
    "owned_chats",
    "pending_approvals",
    "plugin_conversations",
    "read_canvas_text",
    "read_conversation",
    "read_live_session",
    "read_plugin_settings",
    "recent_chat_messages",
    "recent_conversations",
    "recent_messages",
    "rename_chat",
    "require_github_repo",
    "require_github_token",
    "resolve_github_token",
    "resolve_global_github_repo",
    "resolve_issue_associations_enabled",
    "resolve_speech_service_auth",
    "resume_assistant",
    "search_content",
    "search_hits",
    "send_to_conversation",
    "start_conversation",
    "tool_servers",
    "write_html_canvas",
    "write_plugin_settings",
]
