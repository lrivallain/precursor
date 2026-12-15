"""The supported import surface for Precursor plugins.

Plugins should import from ``precursor.plugin_api`` rather than reaching into
``precursor.backend.*``: this module is the contract we keep stable, while the
internals behind it move freely between releases. It bundles the plugin
registry, the FastAPI dependencies a plugin needs to talk to the database and
settings, the GitHub helpers core already maintains, conversations a plugin
can own, read, search and start, references to canvases, live sessions and
messages it can find, read, link to and show again, and the credentials of the
Azure Speech resource set in Settings.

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
from precursor.backend.schemas.issues import IssueComment, IssueDetail, IssueLabel
from precursor.backend.services.app_settings import (
    resolve_global_github_repo,
    resolve_issue_associations_enabled,
)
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
from precursor.backend.services.plugin_conversations import (
    ChatLine,
    ConversationRef,
    PluginConversationError,
    append_chat_message,
    ensure_chat,
    recent_chat_messages,
    recent_conversations,
    search_content,
    start_conversation,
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
    "CanvasEntry",
    "ChatLine",
    "ConversationRef",
    "FrontendExtension",
    "GitHubClient",
    "GitHubInsufficientScopeError",
    "GitHubRepoNotAccessibleError",
    "IssueComment",
    "IssueDetail",
    "IssueLabel",
    "LiveInsight",
    "LiveSessionDigest",
    "PluginConversationError",
    "PluginRegistry",
    "Reference",
    "SessionLocal",
    "Settings",
    "SpeechAuthError",
    "SpeechServiceAuth",
    "Topic",
    "TranscriptLine",
    "append_chat_message",
    "conversation_canvases",
    "embed_canvas",
    "ensure_chat",
    "find_canvases",
    "find_reference",
    "get_canvas",
    "get_plugin_settings",
    "get_session",
    "get_settings",
    "message_reference",
    "read_canvas_text",
    "read_live_session",
    "read_plugin_settings",
    "recent_chat_messages",
    "recent_conversations",
    "require_github_repo",
    "require_github_token",
    "resolve_github_token",
    "resolve_global_github_repo",
    "resolve_issue_associations_enabled",
    "resolve_speech_service_auth",
    "search_content",
    "start_conversation",
]
