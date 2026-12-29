"""Send a quick prompt to an instance: a new chat or a new agent, over its REST API.

The conversation lives in the instance's own process, so this only calls it
on loopback, as the built-in MCP tools do: ``POST /api/sessions`` creates a
chat and starts its first turn with no stream attached, ``POST /api/agents``
spawns an agent (with or without a topic). A stopped instance is started first.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, TypedDict
from urllib.parse import urlsplit

import httpx

from precursor.backend import instances, supervisor, tray_instances
from precursor.backend.instances import Instance
from precursor.backend.quick.prefs import Mode

_TIMEOUT = 20.0
_TOPICS_SHOWN = 50
_SETTLE = 10.0  # how long to wait for an instance that is starting


class SendError(Exception):
    """The prompt couldn't be sent, with the reason as a sentence."""


class Topic(TypedDict):
    id: int
    title: str


class Context(TypedDict):
    """What the bar needs from a running instance; empty while it is stopped."""

    running: bool
    agents_enabled: bool
    topics: list[Topic]


@dataclass(frozen=True)
class Sent:
    kind: Mode
    title: str
    url: str
    instance: str


def find(name: str) -> Instance:
    instance = instances.find(name)
    if instance is None:
        raise SendError(f"Unknown instance {name!r}.")
    return instance


def running_url(instance: Instance) -> str | None:
    """The base URL the instance recorded, while it runs; else ``None``.

    Not ``instances.running_url``: ``supervisor.status`` also clears a state
    its dead process left behind.
    """
    status = tray_instances.row_of(instance).status
    # A dead process can leave its state behind (``stale``): not running.
    if status.running and status.state is not None:
        return status.state.url
    return None


def ensure_running(instance: Instance) -> str:
    """Its base URL, starting it first when it is stopped."""
    url = running_url(instance)
    if url:
        return url
    if instances.data_dir_in_use(instance.data_dir):
        # Starting (it records its address once it answers), or run in a
        # terminal, which records none: its port may then not be the configured
        # one (``--port``, a bumped port), so guess none.
        url = _settled_url(instance)
        if url:
            return url
        raise SendError(
            f"{instance.name} is still starting, or runs in a terminal where the quick "
            "prompt can't reach it. Send again in a moment, or stop it there: the bar "
            "then starts it in the background."
        )
    try:
        status = supervisor.start(cfg=instance.settings())
    except (supervisor.SupervisorError, instances.InstanceError) as exc:
        raise SendError(f"Could not start {instance.name}: {exc}") from exc
    if status.state is None:  # pragma: no cover - start() raises instead
        raise SendError(f"{instance.name} did not start.")
    return status.state.url


def _settled_url(instance: Instance) -> str | None:
    deadline = time.monotonic() + _SETTLE
    while time.monotonic() < deadline:
        time.sleep(0.5)
        url = running_url(instance)
        if url:
            return url
    return None


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text.strip() or f"HTTP {response.status_code}"
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail if isinstance(detail, str) else f"HTTP {response.status_code}"


def _call(method: str, base: str, path: str, **kwargs: Any) -> Any:
    try:
        # Loopback only: never through a proxy from the environment (HTTP_PROXY...).
        # X-Client-Id: through a satellite the gateway sees a remote request, and
        # its gate refuses a mutation without it (the app's pages send it too).
        with httpx.Client(
            base_url=base, timeout=_TIMEOUT, trust_env=False, headers={"X-Client-Id": "quick"}
        ) as client:
            response = client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        raise SendError(f"Could not reach the instance: {exc}") from exc
    if response.is_error:
        raise SendError(_detail(response))
    return response.json()


def context(name: str) -> Context:
    """Whether Agents mode is on and the topics an agent may join; never starts it."""
    base = running_url(find(name))
    if base is None:
        return {"running": False, "agents_enabled": False, "topics": []}
    settings = _call("GET", base, "/api/settings")
    topics = _call("GET", base, "/api/topics")
    return {
        "running": True,
        "agents_enabled": bool(settings.get("agents_enabled")),
        "topics": [{"id": t["id"], "title": t["title"]} for t in topics[:_TOPICS_SHOWN]],
    }


def send(name: str, mode: Mode, prompt: str, topic_id: int | None = None) -> Sent:
    text = prompt.strip()
    if not text:
        raise SendError("Write something to send.")
    instance = find(name)
    base = ensure_running(instance)
    if mode == "agent":
        agent = _call("POST", base, "/api/agents", json={"task": text, "topic_id": topic_id})
        ref = agent.get("public_id") or agent["id"]
        return Sent(
            "agent", str(agent.get("title") or text), _at(base, f"/agents/{ref}"), instance.name
        )
    # Not `/api/sessions`: that one is local only, and a satellite's UI reaches
    # its gateway as a remote, paired device (ADR-0003).
    chat = _call("POST", base, "/api/chats/start", json={"prompt": text})
    # The link's own origin is the configured port, which may have been bumped.
    path = urlsplit(str(chat["url"])).path
    return Sent("chat", str(chat.get("title") or text), _at(base, path), instance.name)


def _at(base: str, path: str) -> str:
    return f"{base.rstrip('/')}/{path.lstrip('/')}"
