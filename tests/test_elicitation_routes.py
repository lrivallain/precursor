"""The elicitation routes: list what waits, answer it once (lrivallain/precursor#730)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient

from precursor.backend.main import create_app
from precursor.backend.schemas.elicitation import ElicitationField
from precursor.backend.services import elicitations
from precursor.backend.services.events import get_bus


def _pending(**overrides: Any) -> elicitations.Pending:
    loop = asyncio.new_event_loop()
    try:
        future: asyncio.Future[elicitations.Answer] = loop.create_future()
    finally:
        loop.close()
    item = elicitations.Pending(
        owner=elicitations.Owner("topic", 5, True),
        kind="request",
        server="asker",
        tool="confirm",
        message="Send it?",
        fields=[ElicitationField(name="ok", type="boolean", title="OK", required=True)],
        **overrides,
    )
    item.answer = future
    return item


@pytest.fixture
def client() -> Any:
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def card() -> Any:
    item = _pending()
    elicitations._PENDING[item.id] = item
    yield item
    elicitations._PENDING.pop(item.id, None)


def test_lists_what_waits(client: TestClient, card: elicitations.Pending) -> None:
    res = client.get("/api/elicitations")
    assert res.status_code == 200
    [row] = res.json()
    assert row["id"] == card.id and row["topic_id"] == 5 and row["chat_id"] is None
    assert row["mode"] == "form" and row["fields"][0]["name"] == "ok"


def test_the_first_answer_wins(client: TestClient, card: elicitations.Pending) -> None:
    published: list[dict[str, Any]] = []
    bus = get_bus()
    dispatch = bus.dispatch
    bus.dispatch = published.append  # type: ignore[method-assign]
    try:
        res = client.post(
            f"/api/elicitations/{card.id}", json={"action": "accept", "content": {"ok": True}}
        )
    finally:
        bus.dispatch = dispatch  # type: ignore[method-assign]
    assert res.status_code == 200 and res.json() == {"id": card.id, "action": "accept"}
    assert card.answer is not None and card.answer.result() == elicitations.Answer(
        "accept", {"ok": True}
    )
    assert [(e["type"], e["topic_id"]) for e in published] == [("elicitation.changed", 5)]
    again = client.post(f"/api/elicitations/{card.id}", json={"action": "decline"})
    assert again.status_code == 409


def test_content_is_checked(client: TestClient, card: elicitations.Pending) -> None:
    res = client.post(
        f"/api/elicitations/{card.id}", json={"action": "accept", "content": {"ok": "yes"}}
    )
    assert res.status_code == 422 and "true or false" in res.json()["detail"]
    assert card.answer is not None and not card.answer.done()


def test_an_ended_request_is_gone(client: TestClient) -> None:
    assert client.post("/api/elicitations/nope", json={"action": "cancel"}).status_code == 404
