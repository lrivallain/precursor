"""Create a topic: shared by the topics router and sub-sessions."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import Topic
from precursor.backend.schemas import TopicCreate
from precursor.backend.services import roles as roles_service
from precursor.backend.services.collections import (
    resolve_collection_default_role,
    resolve_collection_id,
)
from precursor.backend.services.events import publish_topic_changed
from precursor.backend.services.slugs import allocate_unique_slug, slugify
from precursor.backend.services.topic_issue import (
    create_linked_issue as create_topic_linked_issue,
)


async def create_topic(session: AsyncSession, payload: TopicCreate) -> Topic:
    """Persist a new topic (slug, collection, role, optional linked issue) and announce it."""
    parent: Topic | None = None
    if payload.parent_id is not None:
        parent = await session.get(Topic, payload.parent_id)
        if parent is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "parent_id does not exist")

    data = payload.model_dump()
    from precursor.backend.services.conversation_llm import validate_selection

    await validate_selection(session, payload.llm_selection)
    data["llm_selection"] = (
        payload.llm_selection.model_dump_json() if payload.llm_selection else None
    )
    create_linked_issue = data.pop("create_linked_issue", False)
    requested_slug = data.pop("slug", None)
    base = slugify(requested_slug) if requested_slug else slugify(payload.title)
    if not base:
        base = "topic"
    data["slug"] = await allocate_unique_slug(session, base, Topic)

    # A subtree always lives in one collection: inherit the parent's, otherwise
    # honour the requested one (falling back to the default).
    if parent is not None:
        data["collection_id"] = parent.collection_id
    else:
        data["collection_id"] = await resolve_collection_id(session, payload.collection_id)

    # When no role is picked, a new topic inherits its collection's default
    # Assistant Role (null leaves it on the built-in default role).
    data["role"] = await roles_service.require_role(session, data.get("role"))
    if data["role"] is None:
        data["role"] = await resolve_collection_default_role(session, data["collection_id"])

    if create_linked_issue:
        # Create the issue first so a GitHub failure aborts before the topic is
        # persisted, keeping topic and issue in sync.
        repo, issue_number = await create_topic_linked_issue(
            session,
            parent_id=payload.parent_id,
            title=payload.title,
            description=payload.description,
            repo_override=payload.github_repo,
            collection_id=data["collection_id"],
        )
        data["github_repo"] = repo
        data["github_issue_number"] = issue_number

    topic = Topic(**data)
    session.add(topic)
    await session.commit()
    await session.refresh(topic)
    await publish_topic_changed(topic.id)
    return topic
