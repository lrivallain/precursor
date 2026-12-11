"""Send a quick prompt to an instance: a new chat or a new agent, over its REST API.

The conversation lives in the instance's own process, so this only calls it
on loopback, as the built-in MCP tools do: ``POST /api/sessions`` creates a
chat and starts its first turn with no stream attached, ``POST /api/agents``
spawns an agent (with or without a topic). A stopped instance is started first.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypedDict
from urllib.parse import urlsplit

import httpx

from precursor.backend import instances, supervisor, tray_instances
from precursor.backend.instances import Instance
from precursor.backend.quick.prefs import Mode

_TIMEOUT = 20.0
_TOPICS_SHOWN = 50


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
    """The base URL of the instance when it runs, else ``None``."""
    state = tray_instances.row_of(instance).status.state
    if state is not None:
        return state.url
    # Run in a terminal: nothing recorded, but it serves on its port.
    if instances.data_dir_in_use(instance.data_dir):
        return f"http://127.0.0.1:{instances.port_of(instance)}/"
    return None


def ensure_running(instance: Instance) -> str:
    """Its base URL, starting it first when it is stopped."""
    url = running_url(instance)
    if url:
        return url
    try:
        status = supervisor.start(cfg=instance.settings())
    except (supervisor.SupervisorError, instances.InstanceError) as exc:
        raise SendError(f"Could not start {instance.name}: {exc}") from exc
    if status.state is None:  # pragma: no cover - start() raises instead
        raise SendError(f"{instance.name} did not start.")
    return status.state.url


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text.strip() or f"HTTP {response.status_code}"
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail if isinstance(detail, str) else f"HTTP {response.status_code}"


def _call(method: str, base: str, path: str, **kwargs: Any) -> Any:
    try:
        with httpx.Client(base_url=base, timeout=_TIMEOUT) as client:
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
    chat = _call(
        "POST", base, "/api/sessions", json={"kind": "chat", "prompt": text, "notify_parent": False}
    )
    # The link's own origin is the configured port, which may have been bumped.
    path = urlsplit(str(chat["url"])).path
    return Sent("chat", str(chat.get("title") or text), _at(base, path), instance.name)


def _at(base: str, path: str) -> str:
    return f"{base.rstrip('/')}/{path.lstrip('/')}"
