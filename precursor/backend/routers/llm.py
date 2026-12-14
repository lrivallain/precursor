"""LLM catalog router — exposes available providers and the active provider's models."""

from __future__ import annotations

import logging
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import get_session
from precursor.backend.schemas.llm import (
    LLMModelRead,
    ProviderFieldChoice,
    ProviderFieldCondition,
    ProviderFieldRead,
    ProviderRead,
)
from precursor.backend.services.app_settings import resolve_mock_provider_enabled
from precursor.backend.services.llm import get_llm_provider
from precursor.backend.services.llm.registry import selectable_providers

router = APIRouter(prefix="/api/llm", tags=["llm"])
logger = logging.getLogger(__name__)


@router.get("/providers", response_model=list[ProviderRead])
async def list_providers(
    include_disabled: bool = False, session: AsyncSession = Depends(get_session)
) -> list[ProviderRead]:
    """Return the selectable LLM providers and their config field metadata."""
    mock_enabled = await resolve_mock_provider_enabled(session)
    return [
        ProviderRead(
            id=spec.id,
            label=spec.label,
            uses_github_token=spec.uses_github_token,
            discovers_models=spec.discovers_models,
            openai_proxy=spec.openai_proxy,
            fields=[
                ProviderFieldRead(
                    name=f.name,
                    label=f.label,
                    secret=f.secret,
                    required=f.required,
                    placeholder=f.placeholder,
                    help=f.help,
                    choices=[ProviderFieldChoice(value=v, label=lbl) for v, lbl in f.choices],
                    shown_when=ProviderFieldCondition(field=f.shown_when[0], value=f.shown_when[1])
                    if f.shown_when
                    else None,
                )
                for f in spec.fields
            ],
        )
        for spec in selectable_providers()
        if spec.id != "mock" or mock_enabled or include_disabled
    ]


def _access_failure(failed: dict[str, str]) -> str:
    first = ", ".join(f"{name}: {err[:200]}" for name, err in list(failed.items())[:3])
    return f"No configured model is reachable ({first})"


@router.get("/models", response_model=list[LLMModelRead])
async def list_models(
    provider: str | None = None,
    verify: bool = False,
    session: AsyncSession = Depends(get_session),
) -> list[LLMModelRead]:
    """The provider's models. ``verify`` also proves access to each one, for
    providers whose list is configured rather than discovered (Azure Foundry)."""
    llm = await get_llm_provider(session, override_provider=provider, strict=provider is not None)
    lister = getattr(llm, "list_models", None)
    if lister is None:
        return []
    try:
        models = await lister()
        verifier = getattr(llm, "verify_models", None) if verify else None
        if verifier is not None:
            failed = await verifier()
            if failed and len(failed) == len(models):
                raise HTTPException(status_code=502, detail=_access_failure(failed))
            if failed:
                logger.warning("Models unreachable on %s: %s", llm.name, failed)
            models = [m for m in models if m.id not in failed]
    except HTTPException:
        raise
    except Exception as exc:  # network / auth failures shouldn't 500 the UI
        logger.warning("Failed to fetch model catalog from %s: %s", llm.name, exc)
        raise HTTPException(status_code=502, detail=f"catalog fetch failed: {exc}") from exc
    return [LLMModelRead(**asdict(m), catalog_provider=llm.name) for m in models]
