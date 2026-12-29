"""The quick prompt bar (#594): its shortcut, settings, sending, bridge and tray hook."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from precursor.backend import __main__ as entry
from precursor.backend import config, instances, supervisor
from precursor.backend.quick import (
    api,
    hotkey,
    hotkey_windows,
    placement,
    prefs,
    send,
    settings,
    shortcut,
    tray_hook,
)
from precursor.backend.quick import window as quick_window
from tests.support import fake_running, isolate_instances, runtime_state


@pytest.fixture(autouse=True)
def _registry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "default"))
    root = isolate_instances(monkeypatch, tmp_path)
    yield root
    config.get_settings.cache_clear()


# --- shortcut -----------------------------------------------------------------


def test_a_shortcut_is_spelled_one_way_whatever_was_typed() -> None:
    assert shortcut.normalize(" Shift + Option + SPACE ") == "alt+shift+space"
    assert shortcut.normalize("command+ctrl+k") == "ctrl+cmd+k"
    assert shortcut.parse("win+f5") == shortcut.Shortcut(frozenset({"cmd"}), "f5")


def test_a_shortcut_is_written_the_os_way() -> None:
    combo = shortcut.parse("alt+shift+space")
    assert combo.label("darwin") == "⌥⇧Space"
    assert combo.label("win32") == "Alt+Shift+Space"
    assert shortcut.parse("ctrl+cmd+k").label("darwin") == "⌃⌘K"
    assert shortcut.parse("cmd+f12").label("linux") == "Win+F12"


@pytest.mark.parametrize(
    ("spec", "reason"),
    [
        ("", "Press a key combination"),
        ("space", "Hold Ctrl, Alt"),
        ("shift+a", "Hold Ctrl, Alt"),
        ("hyper+a", "Unknown modifier 'hyper'"),
        ("alt+comma", "Use a letter"),
        ("alt+f13", "Use a letter"),
    ],
)
def test_a_shortcut_that_cannot_be_used_says_why(spec: str, reason: str) -> None:
    with pytest.raises(shortcut.ShortcutError, match=reason):
        shortcut.parse(spec)


def test_windows_virtual_keys() -> None:
    assert hotkey_windows.virtual_key("space") == 0x20
    assert hotkey_windows.virtual_key("k") == ord("K")
    assert hotkey_windows.virtual_key("7") == ord("7")
    assert hotkey_windows.virtual_key("f1") == 0x70
    assert hotkey_windows.virtual_key("f12") == 0x7B


def test_windows_letters_follow_the_keyboard_layout() -> None:
    # German QWERTZ: the key a US layout calls Y (scan code 0x15) is Z.
    qwertz = {0x15: ord("Z"), 0x2C: ord("Y")}
    assert hotkey_windows.virtual_key("y", lambda sc: qwertz.get(sc, 0)) == ord("Z")
    assert hotkey_windows.virtual_key("z", lambda sc: qwertz.get(sc, 0)) == ord("Y")
    # Unmapped: the US key.
    assert hotkey_windows.virtual_key("k", lambda _sc: 0) == ord("K")


def test_no_global_shortcut_where_the_os_has_no_api(monkeypatch: pytest.MonkeyPatch) -> None:
    assert hotkey.supported("darwin") and hotkey.supported("win32")
    assert not hotkey.supported("linux")
    monkeypatch.setattr(hotkey.sys, "platform", "linux")
    with pytest.raises(hotkey.HotkeyError, match="precursor quick"):
        hotkey.register(shortcut.parse("alt+space"), lambda: None)


# --- prefs ----------------------------------------------------------------------


def test_prefs_default_to_the_shortcut_on_default_in_chat() -> None:
    assert prefs.load() == prefs.Prefs(True, "alt+shift+space", "default", "chat")


def test_prefs_are_saved_beside_the_registry(_registry: Path) -> None:
    prefs.save(instance="work", mode="agent")
    assert prefs.load() == prefs.Prefs(instance="work", mode="agent")
    assert json.loads((_registry / "quick-prompt.json").read_text())["mode"] == "agent"


def test_invalid_saved_values_keep_their_default(_registry: Path) -> None:
    (_registry / "quick-prompt.json").write_text(
        json.dumps(
            {"enabled": "yes", "shortcut": "shift+a", "mode": "voice", "instance": "", "x": 1}
        )
    )
    assert prefs.load() == prefs.Prefs()
    (_registry / "quick-prompt.json").write_text("[1, 2]")
    assert prefs.load() == prefs.Prefs()


def test_the_tray_status_round_trips() -> None:
    assert prefs.load_status() == prefs.Status()
    prefs.save_status(prefs.Status("alt+space", "taken"))
    assert prefs.load_status() == prefs.Status("alt+space", "taken")
    prefs.clear_status()
    prefs.clear_status()  # already gone: fine
    assert prefs.load_status() == prefs.Status()


# --- sending ----------------------------------------------------------------------


class _Calls:
    """Stands in for the instance's REST API: records calls, answers by path."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, str, str, Any]] = []

    def __call__(self, method: str, base: str, path: str, **kwargs: Any) -> Any:
        self.calls.append((method, base, path, kwargs.get("json")))
        answer = self.answers[path]
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_a_chat_starts_through_the_chat_start_api(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_running(monkeypatch, "default")
    port = instances.port_of(instances.default_instance())
    calls = _Calls(
        {"/api/chats/start": {"title": "Hello", "url": "http://localhost:1/chats/id/abc"}}
    )
    monkeypatch.setattr(send, "_call", calls)

    sent = send.send("default", "chat", "  Hello there  ")

    base = f"http://127.0.0.1:{port}/"
    assert calls.calls == [
        (
            "POST",
            base,
            "/api/chats/start",
            {"prompt": "Hello there"},
        )
    ]
    # The link keeps its path but takes the port the instance really runs on.
    assert sent == send.Sent("chat", "Hello", f"http://127.0.0.1:{port}/chats/id/abc", "default")


def test_an_agent_spawns_with_or_without_a_topic(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_running(monkeypatch, "default")
    calls = _Calls({"/api/agents": {"id": 7, "public_id": "u-1", "title": "Task"}})
    monkeypatch.setattr(send, "_call", calls)

    sent = send.send("default", "agent", "Do it")
    send.send("default", "agent", "Do it", topic_id=4)

    assert [c[3] for c in calls.calls] == [
        {"task": "Do it", "topic_id": None},
        {"task": "Do it", "topic_id": 4},
    ]
    assert sent.url.endswith("/agents/u-1") and sent.kind == "agent"


def test_a_stopped_instance_is_started_before_sending(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work", port=9100)
    fake_running(monkeypatch)
    started: list[str] = []

    def start(*, cfg: Any) -> supervisor.Status:
        started.append(cfg.instance)
        return supervisor.Status(True, runtime_state(9100))

    monkeypatch.setattr(send.supervisor, "start", start)
    monkeypatch.setattr(
        send, "_call", _Calls({"/api/chats/start": {"title": "t", "url": "/chats/id/x"}})
    )

    assert send.send("work", "chat", "hi").url == "http://127.0.0.1:9100/chats/id/x"
    assert started == ["work"]


def test_a_failed_start_is_a_sentence(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_running(monkeypatch)

    def start(*, cfg: Any) -> supervisor.Status:
        raise supervisor.SupervisorError("port 8000 is taken")

    monkeypatch.setattr(send.supervisor, "start", start)
    with pytest.raises(send.SendError, match="Could not start default: port 8000 is taken"):
        send.send("default", "chat", "hi")


def test_nothing_is_sent_without_text_or_to_an_unknown_instance() -> None:
    with pytest.raises(send.SendError, match="Write something"):
        send.send("default", "chat", "   ")
    with pytest.raises(send.SendError, match="Unknown instance 'nope'"):
        send.send("nope", "chat", "hi")


def test_the_context_of_a_stopped_instance_starts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_running(monkeypatch)
    monkeypatch.setattr(send, "_call", _Calls({}))
    assert send.context("default") == {"running": False, "agents_enabled": False, "topics": []}


def test_the_context_of_a_running_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_running(monkeypatch, "default")
    topics = [{"id": i, "title": f"T{i}", "slug": "x"} for i in range(60)]
    monkeypatch.setattr(
        send, "_call", _Calls({"/api/settings": {"agents_enabled": True}, "/api/topics": topics})
    )
    context = send.context("default")
    assert context["running"] and context["agents_enabled"]
    assert len(context["topics"]) == 50 and context["topics"][0] == {"id": 0, "title": "T0"}


def test_an_api_error_reads_as_its_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def transport(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"detail": "Agents mode is disabled"})

    real = httpx.Client
    monkeypatch.setattr(
        send.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(transport), **kw)
    )
    with pytest.raises(send.SendError, match=r"^Agents mode is disabled$"):
        send._call("POST", "http://127.0.0.1:1/", "/api/agents", json={})


def test_an_unreachable_instance_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def transport(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    real = httpx.Client
    monkeypatch.setattr(
        send.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(transport), **kw)
    )
    with pytest.raises(send.SendError, match="Could not reach the instance"):
        send._call("GET", "http://127.0.0.1:1/", "/api/settings")


# --- the bridge ---------------------------------------------------------------------


class _Window:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def __getattr__(self, name: str) -> Any:
        return lambda *args: self.calls.append((name, args))


def test_the_snapshot_opens_on_the_last_instance_and_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work", port=9100, color="violet")
    fake_running(monkeypatch, "work")
    prefs.save(instance="work", mode="agent")

    snapshot = api.QuickApi(resident=True, report=lambda _s, _o: None).snapshot()

    assert snapshot["instance"] == "work" and snapshot["mode"] == "agent"
    assert snapshot["instances"] == [
        {
            "name": "default",
            "label": "default",
            "is_default": True,
            "color": "",
            "state": "stopped",
        },
        {
            "name": "work",
            "label": "work",
            "is_default": False,
            "color": "#8b5cf6",
            "state": "running",
        },
    ]
    assert snapshot["shortcut"]


def test_a_removed_instance_falls_back_to_default(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_running(monkeypatch)
    prefs.save(instance="gone", enabled=False)
    snapshot = api.QuickApi(resident=True, report=lambda _s, _o: None).snapshot()
    assert snapshot["instance"] == "default"
    assert snapshot["shortcut"] == ""


def test_sending_remembers_the_choice_and_reports_it(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = send.Sent("agent", "T", "http://x/agents/1", "default")
    monkeypatch.setattr(api.send, "send", lambda *a: sent)
    reported: list[tuple[send.Sent, bool]] = []

    info = api.QuickApi(resident=True, report=lambda s, o: reported.append((s, o))).send(
        "default", "agent", "go", 3, True
    )

    assert info == {
        "kind": "agent",
        "title": "T",
        "url": "http://x/agents/1",
        "instance": "default",
    }
    # Opening is the reporter's job (the tray's, for a resident window).
    assert reported == [(sent, True)]
    assert prefs.load().mode == "agent"


def test_a_lone_window_opens_the_url_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(quick_window.webbrowser, "open", opened.append)
    sent = send.Sent("chat", "T", "http://x/chats/1", "default")
    quick_window._open_here(sent, False)
    quick_window._open_here(sent, True)
    assert opened == ["http://x/chats/1"]


def test_an_unknown_mode_is_refused() -> None:
    with pytest.raises(send.SendError, match="Unknown mode"):
        api.QuickApi(resident=True, report=lambda _s, _o: None).send(
            "default", "voice", "go", None, False
        )


def test_hiding_keeps_a_resident_window_and_closes_a_lone_one() -> None:
    yielded: list[bool] = []
    resident, lone = _Window(), _Window()
    bridge = api.QuickApi(resident=True, report=lambda _s, _o: None)
    bridge._attach(resident, lambda: yielded.append(True))
    bridge.hide()
    other = api.QuickApi(resident=False, report=lambda _s, _o: None)
    other._attach(lone, lambda: None)
    other.hide()
    assert resident.calls == [("hide", ())] and yielded == [True]
    assert lone.calls == [("destroy", ())]


def test_the_window_follows_the_page_within_bounds() -> None:
    window = _Window()
    bridge = api.QuickApi(resident=True, report=lambda _s, _o: None)
    bridge.fit(100)  # not attached yet: nothing
    bridge._attach(window, lambda: None)
    bridge.fit(10)
    bridge.fit(212.4)
    bridge.fit(5000)
    assert window.calls == [
        ("resize", (api.WIDTH, 80)),
        ("resize", (api.WIDTH, 212)),
        ("resize", (api.WIDTH, 640)),
    ]


def test_quick_is_a_subcommand() -> None:
    assert entry._SUBCOMMANDS["quick"] == "precursor.backend.quick.window"


def test_the_resident_window_reports_a_sent_prompt_as_a_json_line() -> None:
    line = quick_window.event_line(send.Sent("chat", "Hi", "http://x", "work"), True)
    assert json.loads(line) == {
        "event": "sent",
        "kind": "chat",
        "title": "Hi",
        "url": "http://x",
        "instance": "work",
        "open": True,
    }


# --- settings, as the Manager shows them --------------------------------------------


@pytest.fixture
def _supported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.hotkey, "supported", lambda: True)


def _tray(monkeypatch: pytest.MonkeyPatch, pid: int | None) -> None:
    from precursor.backend import tray

    monkeypatch.setattr(tray, "running_pid", lambda: pid)


@pytest.mark.usefixtures("_supported")
def test_the_shortcut_state_follows_the_tray(monkeypatch: pytest.MonkeyPatch) -> None:
    _tray(monkeypatch, None)
    assert settings.describe()["state"] == "no_tray"
    _tray(monkeypatch, 42)
    assert settings.describe()["state"] == "pending"
    prefs.save_status(prefs.Status("alt+shift+space", None))
    assert settings.describe()["state"] == "active"
    prefs.save_status(prefs.Status("alt+shift+space", "Another app already uses this shortcut."))
    info = settings.describe()
    assert info["state"] == "failed" and info["error"] == "Another app already uses this shortcut."


@pytest.mark.usefixtures("_supported")
def test_saving_normalizes_or_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    _tray(monkeypatch, None)
    info = settings.update(True, "Ctrl+Alt+K")
    assert info["shortcut"] == "ctrl+alt+k" and info["label"]
    assert settings.update(False, "ctrl+alt+k")["state"] == "off"
    with pytest.raises(shortcut.ShortcutError):
        settings.update(True, "k")
    assert prefs.load().shortcut == "ctrl+alt+k"


@pytest.mark.usefixtures("_supported")
def test_the_target_is_chosen_in_the_manager_and_opens_the_bar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _tray(monkeypatch, None)
    instances.add("mac", role=instances.SATELLITE)
    info = settings.update(True, "alt+shift+space", "mac")
    assert info["target"] == "mac" and "mac" in info["targets"]
    prefs.save(instance="default")
    from precursor.backend.quick.api import QuickApi

    assert QuickApi(resident=False, report=lambda *_: None).snapshot()["instance"] == "mac"
    with pytest.raises(instances.InstanceError):
        settings.update(True, "alt+shift+space", "gone")
    assert settings.update(True, "alt+shift+space", "")["target"] == ""


def test_no_shortcut_api_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.hotkey, "supported", lambda: False)
    info = settings.describe()
    assert info["state"] == "unsupported" and "precursor quick" in (info["error"] or "")


# --- the tray's hook ------------------------------------------------------------------


class _Registration:
    def __init__(self) -> None:
        self.unregistered = False

    def unregister(self) -> None:
        self.unregistered = True


def _hook(
    monkeypatch: pytest.MonkeyPatch, outcome: Any = None
) -> tuple[tray_hook.QuickPromptHook, list[Any]]:
    """A hook whose shortcut registers (or fails with ``outcome``), never warming a window."""
    registered: list[Any] = []

    def register(combo: shortcut.Shortcut, _callback: Any) -> _Registration:
        if isinstance(outcome, Exception):
            raise outcome
        registration = _Registration()
        registered.append((combo.spec(), registration))
        return registration

    monkeypatch.setattr(tray_hook.hotkey, "register", register)
    monkeypatch.setattr(tray_hook.QuickPromptHook, "_ensure_quietly", lambda self: None)
    hook = tray_hook.QuickPromptHook(lambda *_: None, lambda fn: fn())
    return hook, registered


def test_the_tray_registers_the_saved_shortcut_once(monkeypatch: pytest.MonkeyPatch) -> None:
    hook, registered = _hook(monkeypatch)
    hook.refresh()
    hook.refresh()
    assert [spec for spec, _ in registered] == ["alt+shift+space"]
    assert prefs.load_status() == prefs.Status("alt+shift+space", None)
    assert hook.label()


def test_a_changed_shortcut_replaces_the_old_one(monkeypatch: pytest.MonkeyPatch) -> None:
    hook, registered = _hook(monkeypatch)
    hook.refresh()
    prefs.save(shortcut="ctrl+alt+k")
    hook.refresh()
    assert [spec for spec, _ in registered] == ["alt+shift+space", "ctrl+alt+k"]
    assert registered[0][1].unregistered and not registered[1][1].unregistered


def test_turning_it_off_unregisters_and_clears_the_status(monkeypatch: pytest.MonkeyPatch) -> None:
    hook, registered = _hook(monkeypatch)
    hook.refresh()
    prefs.save(enabled=False)
    hook.refresh()
    assert registered[0][1].unregistered
    assert prefs.load_status() == prefs.Status()
    assert hook.label() == ""


def test_a_refused_shortcut_is_recorded_for_the_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    hook, _ = _hook(monkeypatch, hotkey.HotkeyError("Another app already uses this shortcut."))
    hook.refresh()
    assert prefs.load_status() == prefs.Status(
        "alt+shift+space", "Another app already uses this shortcut."
    )
    assert hook.label() == ""


def test_a_refused_shortcut_is_tried_again_on_the_next_poll(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[str] = []

    def register(combo: shortcut.Shortcut, _callback: Any) -> _Registration:
        attempts.append(combo.spec())
        if len(attempts) == 1:
            raise hotkey.HotkeyError("Another app already uses this shortcut.")
        return _Registration()

    monkeypatch.setattr(tray_hook.hotkey, "register", register)
    monkeypatch.setattr(tray_hook.QuickPromptHook, "_ensure_quietly", lambda self: None)
    hook = tray_hook.QuickPromptHook(lambda *_: None, lambda fn: fn())
    hook.refresh()
    hook.refresh()  # the app holding the keys quit meanwhile
    hook.refresh()
    assert attempts == ["alt+shift+space", "alt+shift+space"]
    assert prefs.load_status() == prefs.Status("alt+shift+space", None)


def test_stopping_drops_the_shortcut_and_ends_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    hook, registered = _hook(monkeypatch)
    hook.refresh()

    class _Child:
        stdin = io.BytesIO()

    hook._child = _Child()  # type: ignore[assignment]
    hook.stop()
    assert registered[0][1].unregistered and _Child.stdin.closed
    assert prefs.load_status() == prefs.Status()
    prefs.save(shortcut="ctrl+alt+k")
    hook.refresh()  # stopped: never registers again
    assert len(registered) == 1


def test_show_writes_to_the_window_and_restarts_a_dead_one(monkeypatch: pytest.MonkeyPatch) -> None:
    hook, _ = _hook(monkeypatch)

    class _Pipe(io.BytesIO):
        def __init__(self, broken: bool) -> None:
            super().__init__()
            self.broken = broken

        def write(self, data: Any) -> int:
            if self.broken:
                raise BrokenPipeError
            return super().write(data)

    class _Child:
        pid = 1

        def __init__(self, broken: bool) -> None:
            self.stdin = _Pipe(broken)

    children = [_Child(True), _Child(False)]
    monkeypatch.setattr(hook, "_ensure", lambda: hook._child or children.pop(0))
    hook._show()
    # The first one was dead: the line went to a fresh one.
    assert children == []


def test_sent_events_become_notifications_and_open(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, str]] = []
    opened: list[str] = []
    monkeypatch.setattr(tray_hook.webbrowser, "open", opened.append)
    hook = tray_hook.QuickPromptHook(lambda *a: seen.append(a), lambda fn: fn())
    agent = send.Sent("agent", "Review PRs", "http://127.0.0.1:1/agents/u", "work")
    hook._on_event(quick_window.event_line(agent).encode())
    hook._on_event(quick_window.event_line(agent, True).encode())
    hook._on_event(b'{"event": "sent", "open": true, "url": "file:///etc/passwd"}')
    hook._on_event(b"not json")
    hook._on_event(b'{"event": "other"}')
    assert seen[:2] == [("New agent on work", "Review PRs")] * 2
    assert opened == ["http://127.0.0.1:1/agents/u"]
    assert tray_hook.sent_notification({"kind": "chat"}) == ("New chat on Precursor", "")


# --- placement --------------------------------------------------------------------------


class _Screen:
    def __init__(self, x: float, y: float, width: float, height: float) -> None:
        self.x, self.y, self.width, self.height = x, y, width, height


def test_the_bar_shows_on_the_screen_under_the_mouse() -> None:
    main, side = _Screen(0, 0, 1440, 900), _Screen(1440, -200, 2560, 1440)
    assert placement.pick([main, side], (2000, 100)) is side
    assert placement.pick([main, side], (100, 100)) is main
    # Off every screen, or unknown: the main one.
    assert placement.pick([main, side], (-50, 0)) is main
    assert placement.pick([main, side], None) is main
    assert placement.pick([], (0, 0)) is None


def test_the_bar_is_centred_near_the_top() -> None:
    assert placement.top_left(_Screen(1440, -200, 2560, 1440), 680) == (1440 + 940, -200 + 316)


def test_an_instance_run_in_a_terminal_is_not_guessed_at(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_running(monkeypatch)
    monkeypatch.setattr(send.instances, "data_dir_in_use", lambda _d: True)
    monkeypatch.setattr(send, "_SETTLE", 0.0)
    assert send.running_url(instances.default_instance()) is None
    with pytest.raises(send.SendError, match="still starting, or runs in a terminal"):
        send.send("default", "chat", "hi")


def test_an_instance_that_is_starting_is_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(send.instances, "data_dir_in_use", lambda _d: True)
    monkeypatch.setattr(send.time, "sleep", lambda _s: None)
    answers = iter([None, None, "http://127.0.0.1:9100/"])
    monkeypatch.setattr(send, "running_url", lambda _i: next(answers))
    assert send.ensure_running(instances.default_instance()) == "http://127.0.0.1:9100/"


def test_a_stale_state_is_not_running(monkeypatch: pytest.MonkeyPatch) -> None:
    stale = supervisor.Status(False, runtime_state(9100), stale=True)
    monkeypatch.setattr(send.tray_instances.supervisor_fleet, "status_of", lambda _i: stale)
    assert send.running_url(instances.default_instance()) is None


def test_local_calls_ignore_proxies(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    seen: list[dict[str, Any]] = []
    real = httpx.Client

    def client(**kw: Any) -> httpx.Client:
        seen.append(kw)
        handler = httpx.MockTransport(lambda _r: httpx.Response(200, json={}))
        return real(transport=handler, base_url=kw["base_url"])

    monkeypatch.setattr(send.httpx, "Client", client)
    send._call("GET", "http://127.0.0.1:1/", "/api/settings")
    assert seen[0]["trust_env"] is False


def test_calls_say_they_come_from_an_app_page(monkeypatch: pytest.MonkeyPatch) -> None:
    # Through a satellite, the gateway's gate refuses a remote POST without it.
    seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.headers))
        return httpx.Response(200, json={"ok": True})

    real = httpx.Client
    monkeypatch.setattr(
        send.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    send._call("POST", "http://127.0.0.1:9002/", "/api/chats/start", json={"prompt": "x"})
    assert seen[0]["x-client-id"] == "quick"
