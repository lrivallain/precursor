"""Canvases, live sessions and message links offered to plugins (#635), and canvases in IQ."""

from __future__ import annotations

import uuid
from array import array
from pathlib import Path

import pytest
from sqlalchemy import delete, select

from precursor import plugin_api
from precursor.backend.config import get_settings
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import (
    ARTIFACT_SOURCE_ASSISTANT,
    ARTIFACT_SOURCE_MANUAL,
    AgentSession,
    Chat,
    ConversationArtifact,
    IQChunk,
    IQDirty,
    MeetingInsight,
    MeetingSegment,
    MeetingSession,
    Message,
    MessageRole,
    Topic,
    Workspace,
)
from precursor.backend.routers.workspaces import delete_file_endpoint, write_file
from precursor.backend.schemas.workspace import FileWrite
from precursor.backend.services import artifacts, canvases
from precursor.backend.services import workspace_redirects as redirects
from precursor.backend.services.canvas_text import canvas_text
from precursor.backend.services.iq import indexer
from precursor.backend.services.iq.embeddings import VectorCache, _Entry
from precursor.backend.services.iq.retrieve import _hydrate, retrieve
from precursor.backend.services.mcp import precursor_server as ps
from tests.support import set_app_setting

PAGE = """<!doctype html><html><head><title>Cycle de vie TCP</title>
<style>.syn { color: red }</style><script>const handshake = "hidden";</script></head>
<body><h1>Poignée de main</h1><p>SYN puis <b>SYN-ACK</b> puis ACK, the quokkaflux way.</p></body></html>"""


@pytest.fixture(autouse=True)
async def _db() -> None:
    await init_db()
    await _indexed()


async def _indexed() -> None:
    for _ in range(50):
        if not await indexer.drain(max_sources=500):
            return
    raise AssertionError("the IQ queue never drained")


async def _chat(title: str = "Voice chat") -> Chat:
    async with SessionLocal() as session:
        chat = Chat(title=title, slug=f"refs-{uuid.uuid4().hex[:8]}")
        session.add(chat)
        await session.commit()
        await session.refresh(chat)
        return chat


async def _topic(title: str = "Networking") -> Topic:
    async with SessionLocal() as session:
        topic = Topic(title=title, slug=f"refs-{uuid.uuid4().hex[:8]}")
        session.add(topic)
        await session.commit()
        await session.refresh(topic)
        return topic


async def _drawn(owner: Chat | Topic, name: str, kind: canvases.CanvasKind, content: str) -> int:
    """A canvas written by ``owner``'s assistant, as the canvas tool leaves it."""
    info = canvases.write_canvas(owner.public_id, name, kind, content)
    async with SessionLocal() as session:
        ws = await canvases.ensure_canvas_workspace(session)
        art = await artifacts.attach(
            session,
            "topic" if isinstance(owner, Topic) else "chat",
            owner.id,
            workspace_id=ws.id,
            path=info.path,
            source=ARTIFACT_SOURCE_ASSISTANT,
        )
    await _indexed()
    return art.id


async def _move_out(chat: Chat, file: str, target: str) -> str:
    """Move ``chat``'s canvas ``file`` to ``target`` in a new workspace; its slug."""
    slug = f"keep-{uuid.uuid4().hex[:6]}"
    dst = Path(get_settings().workspaces_dir) / slug / target
    dst.parent.mkdir(parents=True)
    src = canvases.canvas_root() / chat.public_id / file
    dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    src.unlink()
    async with SessionLocal() as session:
        moved_to = Workspace(name=slug, slug=slug, kind="local", branch="main")
        session.add(moved_to)
        canvas_ws = await canvases.ensure_canvas_workspace(session)
        await session.flush()
        pairs = [(f"{chat.public_id}/{file}", target)]
        await redirects.apply_moves(session, canvas_ws.id, moved_to.id, pairs)
        await session.commit()
    return slug


# -- the text of a canvas ---------------------------------------------------


def test_canvas_text_reads_what_a_person_sees() -> None:
    title, text = canvas_text("html", "tcp.canvas.html", PAGE)
    assert title == "Cycle de vie TCP"
    assert "SYN-ACK" in text and "Poignée de main" in text
    assert "hidden" not in text and "color" not in text

    drawio = '<mxCell value="&lt;b&gt;Client&lt;/b&gt;"/><mxCell value=""/><mxCell value="Server"/>'
    assert canvas_text("drawio", "flow-chart.drawio", drawio) == ("Flow chart", "Client\nServer")
    quoted = """<mxCell value='Client'/><mxCell value = "Server"/>"""
    assert canvas_text("drawio", "flow", quoted)[1] == "Client\nServer"
    svg = "<svg><title>Logo</title><text>Hello</text><text>World</text></svg>"
    assert canvas_text("svg", "logo", svg) == ("Logo", "Hello\nWorld")
    assert canvas_text("mermaid", "seq", " graph TD; A-->B ") == ("Seq", "graph TD; A-->B")


# -- canvases in IQ ---------------------------------------------------------


async def test_iq_indexes_a_canvas_and_links_to_it() -> None:
    chat = await _chat()
    await _drawn(chat, "tcp", "html", PAGE)

    found = await retrieve("quokkaflux handshake")
    hit = next(h for h in found.hits if h.source_kind == "canvas")
    assert hit.field == "canvas" and hit.section == "chats" and hit.entity_id == chat.id
    assert hit.title == "Cycle de vie TCP"
    assert hit.url is not None
    assert f"/ws/canvas/{chat.public_id}/tcp.canvas.html?chat={chat.slug}" in hit.url

    only = await retrieve("quokkaflux", kinds={"canvas"})
    assert only.hits and {h.source_kind for h in only.hits} == {"canvas"}


async def test_only_canvases_the_assistant_wrote_are_indexed() -> None:
    chat = await _chat()
    info = canvases.write_canvas(chat.public_id, "opened", "mermaid", "graph TD; zorblatt-->B")
    async with SessionLocal() as session:
        ws = await canvases.ensure_canvas_workspace(session)
        await artifacts.attach(
            session,
            "chat",
            chat.id,
            workspace_id=ws.id,
            path=info.path,
            source=ARTIFACT_SOURCE_MANUAL,
        )
    await _indexed()
    assert not (await retrieve("zorblatt", kinds={"canvas"})).hits


async def test_a_canvas_is_reindexed_when_rewritten_moved_or_detached() -> None:
    chat = await _chat()
    art_id = await _drawn(chat, "plan", "mermaid", "graph TD; glimmerwick-->B")
    assert (await retrieve("glimmerwick", kinds={"canvas"})).hits

    await _drawn(chat, "plan", "mermaid", "graph TD; snorkelbat-->B")
    assert not (await retrieve("glimmerwick", kinds={"canvas"})).hits
    assert (await retrieve("snorkelbat", kinds={"canvas"})).hits

    # Moved to another workspace: still found, linked where it is now.
    slug = await _move_out(chat, "plan.mmd", "kept/plan.mmd")
    await _indexed()
    hits = (await retrieve("snorkelbat", kinds={"canvas"})).hits
    assert hits and hits[0].url and f"/ws/{slug}/kept/plan.mmd" in hits[0].url
    async with SessionLocal() as session:
        # Out of the canvas workspace, it is gated like the workspace's files.
        sections = await session.scalars(
            select(IQChunk.section).where(
                IQChunk.source_kind == "canvas", IQChunk.source_id == art_id
            )
        )
        assert set(sections) == {"workspaces"}

    async with SessionLocal() as session:
        await artifacts.detach(session, "chat", chat.id, art_id)
    await _indexed()
    async with SessionLocal() as session:
        left = await session.scalars(
            select(IQChunk).where(IQChunk.source_kind == "canvas", IQChunk.source_id == art_id)
        )
        assert list(left) == []


# -- canvases for plugins ---------------------------------------------------


async def test_plugin_lists_finds_reads_and_embeds_a_canvas() -> None:
    owner = await _topic()
    await _drawn(owner, "tcp", "html", PAGE)
    voice = await _chat("Jarvis")

    async with SessionLocal() as session:
        listed = await plugin_api.conversation_canvases(session, owner.public_id)
    assert [c.name for c in listed] == ["tcp"]
    canvas = listed[0]
    assert canvas.kind == "html" and canvas.title == "Cycle de vie TCP"
    assert canvas.fence == f"{owner.public_id}/tcp.canvas.html"
    assert canvas.embed == f"```canvas\n{canvas.fence}\n```"
    assert canvas.raw_url == f"/raw/canvas/{owner.public_id}/tcp.canvas.html"
    assert canvas.url.endswith(f"?topic={owner.public_id}")
    assert canvas.conversation is not None and canvas.conversation.public_id == owner.public_id

    found = await plugin_api.find_canvases("quokkaflux")
    assert canvas.fence in [c.fence for c in found]
    assert all(c.kind == "html" for c in found)
    assert await plugin_api.find_canvases("  ") == []

    async with SessionLocal() as session:
        text = await plugin_api.read_canvas_text(session, canvas.embed)
        assert "SYN-ACK" in text
        ref = await plugin_api.embed_canvas(session, voice.public_id, canvas, text="Le voici :")
        message = await session.get(Message, ref.id)
        assert message is not None and message.chat_id == voice.id
        assert message.role == MessageRole.ASSISTANT
        assert message.content == f"Le voici :\n\n{canvas.embed}"
        assert ref.kind == "message" and ref.conversation is not None
        assert ref.url.endswith(f"/chats/id/{voice.public_id}#message={message.public_id}")

        again = await plugin_api.embed_canvas(session, voice.public_id, canvas.fence)
        assert (await session.get(Message, again.id)).content == canvas.embed  # type: ignore[union-attr]

        with pytest.raises(plugin_api.PluginConversationError):
            await plugin_api.embed_canvas(session, voice.public_id, f"{owner.public_id}/gone.svg")
        with pytest.raises(plugin_api.PluginConversationError):
            await plugin_api.conversation_canvases(session, str(uuid.uuid4()))


async def test_get_canvas_follows_a_move() -> None:
    chat = await _chat()
    await _drawn(chat, "logo", "svg", "<svg><text>Brand</text></svg>")
    slug = await _move_out(chat, "logo.svg", "logo.svg")
    async with SessionLocal() as session:
        moved = await plugin_api.get_canvas(session, f"{chat.public_id}/logo.svg")
        assert moved is not None
        assert moved.fence == f"ws:{slug}/logo.svg"
        assert moved.conversation is not None and moved.conversation.id == chat.id
        listed = await plugin_api.conversation_canvases(session, chat.public_id)
        assert [c.fence for c in listed] == [moved.fence]


# -- live sessions ----------------------------------------------------------


async def _live() -> MeetingSession:
    async with SessionLocal() as session:
        live = MeetingSession(
            title="Weekly sync",
            slug=f"weekly-{uuid.uuid4().hex[:8]}",
            summary="We agreed on the plan.",
            notes="- ship it",
            speaker_names_json='{"Guest-1": "Alice"}',
        )
        session.add(live)
        await session.flush()
        session.add(MeetingInsight(session_id=live.id, kind="action_item", content="Bob mails"))
        for i in range(5):
            label = "Guest-1" if i % 2 == 0 else "Guest-2"
            session.add(
                MeetingSegment(
                    session_id=live.id, speaker_label=label, text=f"line {i}", offset_ms=i
                )
            )
        await session.commit()
        await session.refresh(live)
        return live


async def test_read_live_session_by_id_or_slug() -> None:
    live = await _live()
    async with SessionLocal() as session:
        digest = await plugin_api.read_live_session(session, live.id, transcript_lines=2)
        assert digest is not None
        assert digest.ref.kind == "live" and digest.ref.public_id == live.slug
        assert digest.ref.url.endswith(f"/live/{live.slug}")
        assert digest.summary == "We agreed on the plan." and digest.notes == "- ship it"
        assert digest.insights == [plugin_api.LiveInsight("action_item", "Bob mails")]
        assert [line.text for line in digest.transcript] == ["line 3", "line 4"]
        assert digest.transcript[1].speaker == "Alice"
        assert digest.transcript_total == 5
        assert digest.started_at is not None

        by_slug = await plugin_api.read_live_session(session, live.slug)
        assert by_slug is not None and by_slug.ref == digest.ref
        assert await plugin_api.read_live_session(session, "no-such-live") is None


# -- references -------------------------------------------------------------


async def test_find_reference_takes_back_links_ids_and_fences() -> None:
    topic, chat, live = await _topic(), await _chat(), await _live()
    await _drawn(chat, "tcp", "html", PAGE)
    async with SessionLocal() as session:
        message = Message(chat_id=chat.id, role=MessageRole.USER, content="Draw   the handshake")
        session.add(message)
        await session.commit()
        await session.refresh(message)

        by_id = await plugin_api.find_reference(session, topic.public_id)
        assert by_id is not None and (by_id.kind, by_id.id) == ("topic", topic.id)
        assert await plugin_api.find_reference(session, by_id.url) == by_id
        assert await plugin_api.find_reference(session, f"/topics/x/{topic.slug}") == by_id
        by_slug = await plugin_api.find_reference(session, f"/chats/{chat.slug}")
        assert by_slug is not None and by_slug.public_id == chat.public_id

        msg = await plugin_api.find_reference(session, message.public_id)
        assert msg is not None and msg.kind == "message" and msg.title == "Draw the handshake"
        assert await plugin_api.find_reference(session, msg.url) == msg
        assert await plugin_api.message_reference(session, message.public_id) == msg

        lived = await plugin_api.find_reference(session, live.slug)
        assert lived is not None and lived.kind == "live" and lived.id == live.id
        assert await plugin_api.find_reference(session, lived.url) == lived

        fence = f"{chat.public_id}/tcp.canvas.html"
        canvas = await plugin_api.find_reference(session, fence)
        assert canvas is not None and canvas.kind == "canvas" and canvas.public_id == fence
        assert canvas.title == "Cycle de vie TCP"
        assert canvas.conversation is not None and canvas.conversation.id == chat.id
        assert await plugin_api.find_reference(session, canvas.url) == canvas
        assert await plugin_api.find_reference(session, f"```canvas\n{fence}\n```") == canvas

        assert await plugin_api.find_reference(session, "") is None
        assert await plugin_api.find_reference(session, str(uuid.uuid4())) is None
        assert await plugin_api.find_reference(session, "/nowhere") is None


async def test_files_editor_saves_and_deletes_reindex_a_canvas() -> None:
    chat = await _chat()
    await _drawn(chat, "edited", "mermaid", "graph TD; bandicoot-->B")
    path = f"{chat.public_id}/edited.mmd"
    async with SessionLocal() as session:
        ws = await canvases.ensure_canvas_workspace(session)
        await write_file(ws.id, FileWrite(content="graph TD; numbat-->B"), path, session)
    await _indexed()
    assert not (await retrieve("bandicoot", kinds={"canvas"})).hits
    assert (await retrieve("numbat", kinds={"canvas"})).hits

    async with SessionLocal() as session:
        await delete_file_endpoint(ws.id, path, session)
    await _indexed()
    assert not (await retrieve("numbat", kinds={"canvas"})).hits


async def test_reconcile_drops_a_canvas_whose_artifact_row_is_gone() -> None:
    chat = await _chat()
    art_id = await _drawn(chat, "orphan", "svg", "<svg><text>platypode</text></svg>")
    async with SessionLocal() as session:
        # A core statement bypasses the ORM flush hook.
        await session.execute(delete(ConversationArtifact).where(ConversationArtifact.id == art_id))
        await session.execute(delete(IQDirty))
        await session.commit()
    await indexer.reconcile()
    async with SessionLocal() as session:
        left = await session.scalars(
            select(IQChunk.id).where(IQChunk.source_kind == "canvas", IQChunk.source_id == art_id)
        )
        assert list(left) == []


async def test_mcp_gates_canvas_hits_by_their_own_section() -> None:
    chat = await _chat()
    await _drawn(chat, "gated", "mermaid", "graph TD; wobbegong-->B")
    try:
        await set_app_setting(
            "mcp_expose", {"iq": True, "chats": True, "messages": True, "canvas": False}
        )
        out = await ps.retrieve("wobbegong")
        assert all(h["source_kind"] != "canvas" for h in out["hits"])

        await set_app_setting("mcp_expose", {"iq": True, "canvas": True})
        out = await ps.retrieve("wobbegong", sources=["canvas"])
        hit = next(h for h in out["hits"] if h["source_kind"] == "canvas")
        assert hit["accessor"] == "read_canvas" and hit["field"] == "canvas"
    finally:
        await set_app_setting("mcp_expose", {})


def test_vector_search_filters_by_source_kind() -> None:
    cache = VectorCache()
    cache.entries = {
        1: _Entry(array("f", [1.0, 0.0]), "canvas", "chat", "canvas"),
        2: _Entry(array("f", [1.0, 0.0]), "chats", "chat", "message"),
    }
    found = cache.search(
        [1.0, 0.0], gates=None, containers=None, limit=5, min_score=0.1, kinds={"canvas"}
    )
    assert [cid for cid, _ in found] == [1]
    everything = cache.search([1.0, 0.0], gates=None, containers=None, limit=5, min_score=0.1)
    assert sorted(cid for cid, _ in everything) == [1, 2]


async def test_find_reference_reads_a_slashed_fence_and_an_agent_row_id() -> None:
    chat = await _chat()
    await _drawn(chat, "slashed", "svg", "<svg><text>x</text></svg>")
    async with SessionLocal() as session:
        canvas = await plugin_api.find_reference(session, f"/{chat.public_id}/slashed.svg")
        assert canvas is not None and canvas.kind == "canvas"
        agent = AgentSession(title="Helper", task_prompt="help")
        session.add(agent)
        await session.commit()
        await session.refresh(agent)
        found = await plugin_api.find_reference(session, f"/agents/{agent.id}")
        assert found is not None and found.kind == "agent" and found.id == agent.id


async def test_a_canvas_switched_to_another_kind_stops_matching_its_old_text() -> None:
    chat = await _chat()
    await _drawn(chat, "switch", "mermaid", "graph TD; quetzalcoat-->B")
    # write_canvas replaces the same-named canvas of another kind (deletes the .mmd).
    await _drawn(chat, "switch", "svg", "<svg><text>axolotlish</text></svg>")
    assert not (await retrieve("quetzalcoat", kinds={"canvas"})).hits
    assert (await retrieve("axolotlish", kinds={"canvas"})).hits


async def test_moved_canvas_text_stays_strict_even_with_full_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = await _chat()
    await _drawn(chat, "strict", "mermaid", "graph TD; kakapoid-->B")
    await _move_out(chat, "strict.mmd", "strict.mmd")
    await _indexed()
    monkeypatch.setenv("PRECURSOR_MCP_FULL_ACCESS", "1")
    try:
        await set_app_setting("mcp_expose", {"iq": True, "workspaces": False})
        out = await ps.retrieve("kakapoid")
        assert all(h["source_kind"] != "canvas" for h in out["hits"])
        await set_app_setting("mcp_expose", {"iq": True, "workspaces": True})
        out = await ps.retrieve("kakapoid", sources=["workspaces"])
        hit = next(h for h in out["hits"] if h["source_kind"] == "canvas")
        assert hit["accessor"] == "read_workspace_file"
    finally:
        await set_app_setting("mcp_expose", {})


async def test_candidates_are_rechecked_against_the_gates_they_have_now() -> None:
    """A vector hit cached under the canvas gate must not leak once the canvas moved."""
    chat = await _chat()
    art_id = await _drawn(chat, "rechecked", "mermaid", "graph TD; tuatarine-->B")
    await _move_out(chat, "rechecked.mmd", "rechecked.mmd")
    await _indexed()
    async with SessionLocal() as session:
        ids = list(
            await session.scalars(
                select(IQChunk.id).where(
                    IQChunk.source_kind == "canvas", IQChunk.source_id == art_id
                )
            )
        )
        assert ids
        assert await _hydrate(session, ids, {"canvas"}, None, None) == {}
        assert set(await _hydrate(session, ids, {"workspaces"}, None, None)) == set(ids)


async def test_a_canvas_renamed_in_its_folder_is_listed_once() -> None:
    chat = await _chat()
    await _drawn(chat, "before", "svg", "<svg><text>x</text></svg>")
    folder = canvases.canvas_root() / chat.public_id
    (folder / "before.svg").rename(folder / "after.svg")
    async with SessionLocal() as session:
        ws = await canvases.ensure_canvas_workspace(session)
        pairs = [(f"{chat.public_id}/before.svg", f"{chat.public_id}/after.svg")]
        await redirects.apply_moves(session, ws.id, ws.id, pairs)
        await session.commit()
        listed = await plugin_api.conversation_canvases(session, chat.public_id)
    assert [c.name for c in listed] == ["after"]
