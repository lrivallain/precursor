"""Headless turns that survive a restart (#587): ``services/durable_turns``."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete

from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import Chat, Message, MessageRole, PendingTurn
from precursor.backend.services import durable_turns


@pytest.fixture(autouse=True)
async def _clean() -> AsyncIterator[None]:
    await init_db()
    async with SessionLocal() as session:
        await session.execute(delete(PendingTurn))
        await session.commit()
    yield


async def _chat() -> int:
    async with SessionLocal() as session:
        chat = Chat(title="Owed", slug=f"owed-{datetime.now(UTC).timestamp()}")
        session.add(chat)
        await session.commit()
        return chat.id


async def _stage(chat_id: int, ref: str | None = "parent") -> PendingTurn:
    async with SessionLocal() as session:
        row = await durable_turns.stage(
            session, "chat", chat_id, "wake up", message_kind="wakeup", source="test", ref=ref
        )
        await session.commit()
        return row


async def _outcome(row: PendingTurn) -> str:
    async with SessionLocal() as session:
        return (await durable_turns.outcome(session, row))[0]


async def _add(chat_id: int, role: MessageRole, tool_calls: str | None = None) -> None:
    async with SessionLocal() as session:
        session.add(Message(chat_id=chat_id, role=role, content="x", tool_calls=tool_calls))
        await session.commit()


async def test_a_staged_turn_is_owed_until_cleared() -> None:
    chat_id = await _chat()
    row = await _stage(chat_id)
    async with SessionLocal() as session:
        found = await durable_turns.find(session, "chat", chat_id, source="test")
        message = await session.get(Message, row.user_message_id)
        assert await durable_turns.refs(session, "test") == {"parent"}
    assert found is not None and found.id == row.id
    assert message is not None and message.kind == "wakeup" and message.role == MessageRole.USER
    # Only the turn run from that message clears it.
    assert not await durable_turns.clear("chat", chat_id, row.user_message_id + 1)
    assert await durable_turns.clear("chat", chat_id, row.user_message_id)
    async with SessionLocal() as session:
        assert await durable_turns.find(session, "chat", chat_id) is None


async def test_the_outcome_reads_what_followed_the_stored_message() -> None:
    chat_id = await _chat()
    row = await _stage(chat_id)
    assert await _outcome(row) == "rerun"
    await _add(chat_id, MessageRole.ASSISTANT, tool_calls="[]")
    assert await _outcome(row) == "cut"
    await _add(chat_id, MessageRole.ASSISTANT)
    assert await _outcome(row) == "answered"
    async with SessionLocal() as session:
        await session.execute(delete(Message).where(Message.chat_id == chat_id))
        await session.commit()
    assert await _outcome(row) == "gone"


async def test_a_reused_message_id_is_not_the_message_owed() -> None:
    chat_id = await _chat()
    row = await _stage(chat_id)
    async with SessionLocal() as session:
        await session.execute(delete(Message).where(Message.id == row.user_message_id))
        # Another prompt, given the deleted notice's id.
        session.add(
            Message(id=row.user_message_id, chat_id=chat_id, role=MessageRole.USER, content="mine")
        )
        await session.commit()
    assert await _outcome(row) == "gone"


async def test_drop_forgets_one_turn_or_every_turn_of_a_ref() -> None:
    first, second = await _chat(), await _chat()
    a = await _stage(first, ref="p1")
    await _stage(second, ref="p1")
    kept = await _stage(second, ref="p2")
    async with SessionLocal() as session:
        await durable_turns.drop(session, row=a)
        await durable_turns.drop(session, ref="p1")
        await session.commit()
        assert await durable_turns.refs(session, "test") == {"p2"}
        assert (await durable_turns.find(session, "chat", second)).id == kept.id  # type: ignore[union-attr]
        with pytest.raises(ValueError):
            await durable_turns.drop(session)
