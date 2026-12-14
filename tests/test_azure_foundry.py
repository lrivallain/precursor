from __future__ import annotations

from collections.abc import AsyncIterator
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import HTTPException
from openai import APIStatusError

from precursor.backend.routers import llm as llm_router
from precursor.backend.services import azure_cli
from precursor.backend.services.llm import azure_foundry
from precursor.backend.services.llm.base import LLMError, LLMModel, TextDeltaEvent
from precursor.backend.services.llm.registry import PROVIDERS


@pytest.fixture(autouse=True)
def _fresh_surface_memory() -> None:
    # The working API surface is remembered per endpoint across provider
    # instances; tests share endpoints, so each starts from a clean slate.
    azure_foundry._SURFACE_MEMORY.clear()


@pytest.mark.parametrize(
    ("deployment", "expected"),
    [
        ("", []),
        ("legacy-deployment", ["legacy-deployment"]),
        (" fast, smart , fast,,\n balanced ", ["fast", "smart", "balanced"]),
        (" , \n ", []),
    ],
)
async def test_configured_deployments(
    deployment: str, expected: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(azure_foundry, "AsyncAzureOpenAI", lambda **_: SimpleNamespace())
    provider = PROVIDERS["azure_foundry"].build(
        {"endpoint": "https://example.openai.azure.com", "key": "test", "deployment": deployment},
        "",
    )
    models = await provider.list_models()
    assert [model.id for model in models] == expected
    assert [model.name for model in models] == expected
    assert all(model.publisher == "Azure" for model in models)
    assert not PROVIDERS["azure_foundry"].discovers_models


async def test_model_catalog_api_exposes_each_deployment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(azure_foundry, "AsyncAzureOpenAI", lambda **_: SimpleNamespace())
    provider = PROVIDERS["azure_foundry"].build(
        {
            "endpoint": "https://example.openai.azure.com",
            "key": "test",
            "deployment": "fast, smart",
        },
        "",
    )
    monkeypatch.setattr(llm_router, "get_llm_provider", AsyncMock(return_value=provider))
    models = await llm_router.list_models(provider="azure_foundry", session=SimpleNamespace())
    assert [model.id for model in models] == ["fast", "smart"]
    assert all(model.catalog_provider == "azure_foundry" for model in models)
    monkeypatch.setattr(llm_router, "resolve_mock_provider_enabled", AsyncMock(return_value=True))
    specs = await llm_router.list_providers(session=SimpleNamespace())
    spec = next(spec for spec in specs if spec.id == "azure_foundry")
    deployment = next(field for field in spec.fields if field.name == "deployment")
    assert deployment.label == "Deployment names"
    assert "Apply & refresh models" in deployment.help


@pytest.mark.parametrize(
    ("model", "expected"), [("", "fast"), ("smart", "smart"), ("manual", "manual")]
)
async def test_plain_chat_routes_to_selected_deployment(
    model: str, expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def chunks() -> AsyncIterator[SimpleNamespace]:
        yield SimpleNamespace(
            choices=[
                SimpleNamespace(
                    delta=SimpleNamespace(content="reply", tool_calls=None), finish_reason=None
                )
            ],
            usage=None,
        )

    create = AsyncMock(return_value=chunks())
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(azure_foundry, "AsyncAzureOpenAI", lambda **_: client)
    provider = azure_foundry.AzureFoundryProvider(
        endpoint="https://example.openai.azure.com", api_key="test", deployment=" fast, smart "
    )
    assert [chunk async for chunk in provider.stream_chat(model=model, messages=[])] == ["reply"]
    assert create.call_args.kwargs["model"] == expected


@pytest.mark.parametrize(
    ("model", "expected"), [("", "fast"), ("smart", "smart"), ("manual", "manual")]
)
async def test_tool_chat_routes_to_selected_deployment(
    model: str, expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = SimpleNamespace()
    monkeypatch.setattr(azure_foundry, "AsyncAzureOpenAI", lambda **_: client)
    calls: list[dict[str, object]] = []

    async def stream(**kwargs: object) -> AsyncIterator[TextDeltaEvent]:
        calls.append(kwargs)
        yield TextDeltaEvent(content="reply")

    monkeypatch.setattr(azure_foundry, "stream_openai_tools", stream)
    provider = azure_foundry.AzureFoundryProvider(
        endpoint="https://example.openai.azure.com", api_key="test", deployment=" fast, smart "
    )
    events = [
        event
        async for event in provider.stream_chat_with_tools(
            model=model,
            messages=[],
            tools=[],
            reasoning_effort="low",
            request_options={"max_tokens": 123},
        )
    ]
    assert events == [TextDeltaEvent(content="reply")]
    assert calls == [
        {
            "client": client,
            "model": expected,
            "messages": [],
            "tools": [],
            "reasoning_effort": "low",
            "request_options": {"max_tokens": 123},
        }
    ]


async def test_cli_token_errors_are_llm_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    # The chat UI shows an LLMError's message as is, so Foundry narrows the CLI's errors.
    monkeypatch.setattr(
        azure_cli.asyncio,
        "create_subprocess_exec",
        AsyncMock(side_effect=FileNotFoundError),
    )
    with pytest.raises(LLMError, match="Azure CLI not found") as caught:
        await azure_foundry.AzureCliTokenProvider()()
    assert isinstance(caught.value, azure_foundry.AzureCliError)


def test_client_auth_follows_api_key_presence(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, object]] = []
    monkeypatch.setattr(
        azure_foundry, "AsyncAzureOpenAI", lambda **kw: seen.append(kw) or SimpleNamespace()
    )
    cfg = {"endpoint": "https://example.openai.azure.com", "tenant": "t1"}
    PROVIDERS["azure_foundry"].build({**cfg, "key": "secret"}, "")
    PROVIDERS["azure_foundry"].build(cfg, "")
    keyed, signed_in = seen[:2], seen[2:]
    assert all(kw["api_key"] == "secret" for kw in keyed)
    assert all("azure_ad_token_provider" not in kw for kw in keyed)
    assert all("api_key" not in kw for kw in signed_in)
    assert all(
        isinstance(kw["azure_ad_token_provider"], azure_foundry.AzureCliTokenProvider)
        for kw in signed_in
    )
    # Default chat version predates Responses, so that client gets a newer one.
    assert [kw["api_version"] for kw in keyed] == [
        azure_foundry.DEFAULT_API_VERSION,
        azure_foundry.RESPONSES_API_VERSION,
    ]


@pytest.mark.parametrize(
    ("cfg", "uses_key", "tenant"),
    [
        # "Sign in with" decides; the other mode's field is ignored, not cleared.
        ({"auth": "azure_cli", "key": "secret", "tenant": "t1"}, False, "t1"),
        ({"auth": "key", "key": "secret", "tenant": "t1"}, True, None),
        # Configs saved before the selector: a key means the key, none means the CLI.
        ({"key": "secret"}, True, None),
        ({"tenant": "t1"}, False, "t1"),
    ],
)
def test_sign_in_choice_picks_the_credential(
    cfg: dict[str, str], uses_key: bool, tenant: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, object]] = []
    monkeypatch.setattr(
        azure_foundry, "AsyncAzureOpenAI", lambda **kw: seen.append(kw) or SimpleNamespace()
    )
    PROVIDERS["azure_foundry"].build({"endpoint": "https://example.openai.azure.com", **cfg}, "")
    if uses_key:
        assert seen[0]["api_key"] == "secret"
    else:
        credential = seen[0]["azure_ad_token_provider"]
        assert isinstance(credential, azure_foundry.AzureCliTokenProvider)
        assert credential.tenant == tenant


def test_settings_show_the_sign_in_a_stored_config_implies() -> None:
    from precursor.backend.services.llm.registry import with_implied_values

    stored = {
        "azure_foundry": {"endpoint": "https://e", "key": "secret"},
        "openai": {"key": "sk"},
    }
    public = {"azure_foundry": {"endpoint": "https://e"}}
    assert with_implied_values(stored, public) == {
        "azure_foundry": {"auth": "key", "endpoint": "https://e"},
    }
    explicit = {"azure_foundry": {"auth": "azure_cli", "key": "secret"}}
    assert with_implied_values(explicit, {"azure_foundry": {"auth": "azure_cli"}}) == {
        "azure_foundry": {"auth": "azure_cli"}
    }
    assert with_implied_values({"azure_foundry": {}}, {}) == {
        "azure_foundry": {"auth": "azure_cli"}
    }


async def test_provider_fields_describe_the_sign_in_selector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(llm_router, "resolve_mock_provider_enabled", AsyncMock(return_value=True))
    specs = await llm_router.list_providers(session=SimpleNamespace())
    spec = next(spec for spec in specs if spec.id == "azure_foundry")
    fields = {f.name: f.model_dump() for f in spec.fields}
    assert [c["value"] for c in fields["auth"]["choices"]] == ["azure_cli", "key"]
    assert fields["key"]["shown_when"] == {"field": "auth", "value": "key"}
    assert fields["tenant"]["shown_when"] == {"field": "auth", "value": "azure_cli"}
    assert fields["endpoint"]["shown_when"] is None


@pytest.mark.parametrize("suffix", ["/openai/v1", "/openai/v1/"])
def test_v1_endpoint_uses_plain_openai_client(suffix: str, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, object]] = []
    monkeypatch.setattr(
        azure_foundry, "AsyncOpenAI", lambda **kw: seen.append(kw) or SimpleNamespace()
    )
    monkeypatch.setattr(azure_foundry, "AsyncAzureOpenAI", lambda **_: pytest.fail("azure client"))
    base = "https://example.openai.azure.com"
    PROVIDERS["azure_foundry"].build({"endpoint": base + suffix, "key": "secret"}, "")
    PROVIDERS["azure_foundry"].build({"endpoint": base + suffix}, "")
    assert seen[0] == {"base_url": base + "/openai/v1/", "api_key": "secret"}
    assert seen[1]["base_url"] == base + "/openai/v1/"
    assert isinstance(seen[1]["api_key"], azure_foundry.AzureCliTokenProvider)


def _v1_provider(monkeypatch: pytest.MonkeyPatch) -> azure_foundry.AzureFoundryProvider:
    monkeypatch.setattr(azure_foundry, "AsyncOpenAI", lambda **_: SimpleNamespace())
    return azure_foundry.AzureFoundryProvider(
        endpoint="https://example.openai.azure.com/openai/v1", api_key="k", deployment="claude"
    )


def _classic_provider(monkeypatch: pytest.MonkeyPatch) -> azure_foundry.AzureFoundryProvider:
    monkeypatch.setattr(azure_foundry, "AsyncAzureOpenAI", lambda **_: SimpleNamespace())
    return azure_foundry.AzureFoundryProvider(
        endpoint="https://example.openai.azure.com", api_key="k", deployment="claude"
    )


def _surfaces(monkeypatch: pytest.MonkeyPatch, *, working: str, calls: list[str]) -> None:
    from precursor.backend.services.llm.base import LLMError

    def make(name: str):  # type: ignore[no-untyped-def]
        async def run(**_: object) -> AsyncIterator[TextDeltaEvent]:
            calls.append(name)
            if name != working:
                raise LLMError("Requested API is currently not supported")
            yield TextDeltaEvent(content=name)

        return run

    monkeypatch.setattr(azure_foundry, "stream_responses_tools", make("responses"))
    monkeypatch.setattr(azure_foundry, "stream_openai_tools", make("chat"))


async def _turn(provider: azure_foundry.AzureFoundryProvider, model: str = "m") -> list[object]:
    return [e async for e in provider.stream_chat_with_tools(model=model, messages=[], tools=[])]


@pytest.mark.parametrize(
    ("style", "working", "expected_calls"),
    [
        ("v1", "responses", ["responses"]),
        ("v1", "chat", ["responses", "chat"]),
        ("classic", "chat", ["chat"]),
        ("classic", "responses", ["chat", "responses"]),
    ],
)
async def test_both_apis_are_tried_whatever_the_endpoint_style(
    style: str, working: str, expected_calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    _surfaces(monkeypatch, working=working, calls=calls)
    provider = (_v1_provider if style == "v1" else _classic_provider)(monkeypatch)
    assert await _turn(provider) == [TextDeltaEvent(content=working)]
    assert calls == expected_calls
    calls.clear()
    # The working API is remembered, so the next turn goes straight to it.
    assert await _turn(provider) == [TextDeltaEvent(content=working)]
    assert calls == [working]


async def test_both_failing_raises_the_first_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from precursor.backend.services.llm.base import LLMError

    async def fail(**_: object) -> AsyncIterator[TextDeltaEvent]:
        raise LLMError("boom")
        yield  # pragma: no cover

    monkeypatch.setattr(azure_foundry, "stream_responses_tools", fail)
    monkeypatch.setattr(azure_foundry, "stream_openai_tools", fail)
    with pytest.raises(LLMError, match="boom"):
        await _turn(_v1_provider(monkeypatch))


async def test_auth_failures_are_not_retried_on_the_other_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def responses(**_: object) -> AsyncIterator[TextDeltaEvent]:
        raise azure_foundry.AzureCliError("run az login")
        yield  # pragma: no cover

    chat = AsyncMock()
    monkeypatch.setattr(azure_foundry, "stream_responses_tools", responses)
    monkeypatch.setattr(azure_foundry, "stream_openai_tools", chat)
    provider = _v1_provider(monkeypatch)
    with pytest.raises(azure_foundry.AzureCliError):
        [e async for e in provider.stream_chat_with_tools(model="m", messages=[], tools=[])]
    chat.assert_not_called()


@pytest.mark.parametrize("style", ["v1", "classic"])
@pytest.mark.parametrize("wrong_surface_first", [False, True])
@pytest.mark.parametrize("status", [401, 403, 408, 409, 429, 500, 503])
async def test_http_failures_keep_sdk_retries_without_switching_surfaces(
    style: str,
    wrong_surface_first: bool,
    status: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths: list[str] = []
    initial_surface = "responses" if style == "v1" else "chat/completions"

    def respond(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if wrong_surface_first and request.url.path.endswith(initial_surface):
            return httpx.Response(
                400,
                json={"error": {"code": "unsupported_api_for_model", "message": "wrong API"}},
            )
        return httpx.Response(
            status,
            headers={"retry-after-ms": "1", "x-request-id": "quota-request"},
            json={"error": {"code": "rate_limit_exceeded", "message": "provider refused"}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http_client:
        client_name = "AsyncOpenAI" if style == "v1" else "AsyncAzureOpenAI"
        monkeypatch.setattr(
            azure_foundry,
            client_name,
            partial(getattr(azure_foundry, client_name), http_client=http_client),
        )
        endpoint = "https://example.openai.azure.com"
        if style == "v1":
            endpoint += "/openai/v1"
        provider = azure_foundry.AzureFoundryProvider(endpoint=endpoint, api_key="test")
        message = "credentials" if status in (401, 403) else "provider refused"
        with pytest.raises(LLMError, match=message) as caught:
            await _turn(provider)

    cause = caught.value.__cause__
    assert isinstance(cause, APIStatusError)
    assert cause.status_code == status
    assert cause.response.headers["retry-after-ms"] == "1"
    assert cause.response.headers["x-request-id"] == "quota-request"
    sdk_attempts = 1 if status in (401, 403) else 3
    assert len(paths) == sdk_attempts + int(wrong_surface_first)
    if wrong_surface_first:
        assert paths[0].endswith(initial_surface)
        assert not paths[1].endswith(initial_surface)
    assert len(set(paths[int(wrong_surface_first) :])) == 1
    assert provider._surface == {}


@pytest.mark.parametrize("style", ["v1", "classic"])
async def test_partial_output_is_never_replayed_on_the_other_api(
    style: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    async def stream(**_: object) -> AsyncIterator[TextDeltaEvent]:
        calls.append("stream")
        yield TextDeltaEvent(content="partial")
        raise LLMError("stream interrupted")

    monkeypatch.setattr(azure_foundry, "stream_responses_tools", stream)
    monkeypatch.setattr(azure_foundry, "stream_openai_tools", stream)
    provider = (_v1_provider if style == "v1" else _classic_provider)(monkeypatch)
    events: list[object] = []
    with pytest.raises(LLMError, match="stream interrupted"):
        async for event in provider.stream_chat_with_tools(model="m", messages=[], tools=[]):
            events.append(event)
    assert events == [TextDeltaEvent(content="partial")]
    assert calls == ["stream"]


async def test_responses_call_uses_the_responses_capable_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clients: list[object] = []
    monkeypatch.setattr(
        azure_foundry, "AsyncAzureOpenAI", lambda **kw: clients.append(kw) or SimpleNamespace(**kw)
    )
    used: dict[str, object] = {}

    async def responses(**kw: object) -> AsyncIterator[TextDeltaEvent]:
        used["client"] = kw["client"]
        yield TextDeltaEvent(content="r")

    monkeypatch.setattr(azure_foundry, "stream_responses_tools", responses)
    monkeypatch.setattr(azure_foundry, "stream_openai_tools", _refuse)
    provider = azure_foundry.AzureFoundryProvider(
        endpoint="https://e.openai.azure.com", api_key="k"
    )
    assert await _turn(provider) == [TextDeltaEvent(content="r")]
    assert used["client"].api_version == azure_foundry.RESPONSES_API_VERSION  # type: ignore[attr-defined]


async def _refuse(**_: object) -> AsyncIterator[TextDeltaEvent]:
    from precursor.backend.services.llm.base import LLMError

    raise LLMError("not supported")
    yield  # pragma: no cover


def _claude_surfaces(monkeypatch: pytest.MonkeyPatch, *, working: str, calls: list[str]) -> None:
    """Fake all three API surfaces; only ``working`` answers, the others 404."""

    def make(name: str):  # type: ignore[no-untyped-def]
        async def run(**_: object) -> AsyncIterator[TextDeltaEvent]:
            calls.append(name)
            if name != working:
                cause = RuntimeError("404")
                cause.status_code = 404  # type: ignore[attr-defined]
                raise LLMError("not here") from cause
            yield TextDeltaEvent(content=name)

        return run

    monkeypatch.setattr(azure_foundry, "stream_anthropic_tools", make("messages"))
    monkeypatch.setattr(azure_foundry, "stream_responses_tools", make("responses"))
    monkeypatch.setattr(azure_foundry, "stream_openai_tools", make("chat"))


@pytest.mark.parametrize(
    ("working", "expected_calls"),
    [("messages", ["messages"]), ("chat", ["messages", "chat"])],
)
async def test_claude_deployments_try_the_native_messages_api_first(
    working: str, expected_calls: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    _claude_surfaces(monkeypatch, working=working, calls=calls)
    provider = _classic_provider(monkeypatch)
    assert await _turn(provider, model="claude-opus-5-5") == [TextDeltaEvent(content=working)]
    assert calls == expected_calls
    calls.clear()
    # Remembered across provider instances: the registry builds one per request.
    assert await _turn(_classic_provider(monkeypatch), model="claude-opus-5-5") == [
        TextDeltaEvent(content=working)
    ]
    assert calls == [working]


async def test_other_deployments_never_use_the_messages_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    _claude_surfaces(monkeypatch, working="chat", calls=calls)
    assert await _turn(_classic_provider(monkeypatch), model="gpt-6") == [
        TextDeltaEvent(content="chat")
    ]
    assert calls == ["chat"]


@pytest.mark.parametrize(
    "endpoint",
    ["https://res.openai.azure.com", "https://res.openai.azure.com/openai/v1"],
)
def test_messages_client_targets_the_resource_root_and_ignores_sdk_env(
    endpoint: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A Claude Code install on Foundry exports these; they must not leak in.
    monkeypatch.setenv("ANTHROPIC_FOUNDRY_RESOURCE", "someone-else")
    monkeypatch.setenv("ANTHROPIC_FOUNDRY_BASE_URL", "https://elsewhere.example/anthropic/")
    provider = azure_foundry.AzureFoundryProvider(endpoint=endpoint, api_key="k")
    client = provider._messages_client
    assert client is not None
    assert str(client.base_url) == "https://res.openai.azure.com/anthropic/"
    assert azure_foundry.os.environ["ANTHROPIC_FOUNDRY_RESOURCE"] == "someone-else"


async def test_verify_surfaces_sign_in_failure_and_drops_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(azure_foundry, "AsyncAzureOpenAI", lambda **_: SimpleNamespace())
    cli = azure_foundry.AzureFoundryProvider(
        endpoint="https://res.openai.azure.com", deployment="a"
    )

    async def no_cli(self: object) -> str:
        raise azure_foundry.AzureCliError("Azure CLI not found.")

    monkeypatch.setattr(azure_foundry.AzureCliTokenProvider, "__call__", no_cli)
    with pytest.raises(azure_foundry.AzureCliError):
        await cli.verify_models()

    keyed = azure_foundry.AzureFoundryProvider(
        endpoint="https://res.openai.azure.com", api_key="k", deployment="ok, bad"
    )

    async def probe(name: str) -> str:
        return "404 not found" if name == "bad" else ""

    monkeypatch.setattr(keyed, "_probe", probe)
    assert await keyed.verify_models() == {"bad": "404 not found"}


async def test_claude_deployments_advertise_effort_levels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(azure_foundry, "AsyncAzureOpenAI", lambda **_: SimpleNamespace())
    provider = azure_foundry.AzureFoundryProvider(
        endpoint="https://res.openai.azure.com", api_key="k", deployment="claude-opus-5-5, gpt-6"
    )
    models = {m.id: m for m in await provider.list_models()}
    assert models["claude-opus-5-5"].supported_reasoning_efforts == azure_foundry.CLAUDE_EFFORTS
    assert models["gpt-6"].supported_reasoning_efforts == []


async def test_probe_tries_the_other_operation_whatever_the_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(azure_foundry, "AsyncAzureOpenAI", lambda **_: SimpleNamespace())
    provider = azure_foundry.AzureFoundryProvider(
        endpoint="https://res.openai.azure.com", api_key="k", deployment="x"
    )
    calls: list[str] = []

    async def chat(name: str) -> None:
        calls.append("chat")
        raise LLMError("not a chat model")

    async def embedding(name: str) -> None:
        calls.append("embedding")

    monkeypatch.setattr(provider, "_probe_chat", chat)
    monkeypatch.setattr(provider, "_probe_embedding", embedding)
    # An embedding deployment with an arbitrary name is found by the fallback…
    assert await provider._probe("search-vectors") == ""
    assert calls == ["chat", "embedding"]
    # …and a name that says "embedding" is tried as one first.
    calls.clear()
    assert await provider._probe("embedding-helper") == ""
    assert calls == ["embedding"]

    async def embedding_fails(name: str) -> None:
        raise LLMError("denied")

    monkeypatch.setattr(provider, "_probe_embedding", embedding_fails)
    assert await provider._probe("anything") == "not a chat model"


async def _router_models(monkeypatch: pytest.MonkeyPatch, failed: dict[str, str], verify: bool):
    provider = SimpleNamespace(
        name="azure_foundry",
        list_models=AsyncMock(
            return_value=[LLMModel(id="a", name="a"), LLMModel(id="b", name="b")]
        ),
        verify_models=AsyncMock(return_value=failed),
    )
    monkeypatch.setattr(llm_router, "get_llm_provider", AsyncMock(return_value=provider))
    return await llm_router.list_models(
        provider="azure_foundry", verify=verify, session=SimpleNamespace()
    ), provider


async def test_verify_route_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    models, provider = await _router_models(monkeypatch, {"b": "404"}, verify=False)
    assert [m.id for m in models] == ["a", "b"]
    provider.verify_models.assert_not_awaited()  # off unless asked for

    models, _ = await _router_models(monkeypatch, {"b": "404"}, verify=True)
    assert [m.id for m in models] == ["a"]  # partial: unreachable ones dropped

    with pytest.raises(HTTPException) as err:
        await _router_models(monkeypatch, {"a": "401", "b": "404"}, verify=True)
    assert err.value.status_code == 502
    assert "401" in err.value.detail

    provider.verify_models.side_effect = azure_foundry.AzureCliError("Azure CLI not found.")
    monkeypatch.setattr(llm_router, "get_llm_provider", AsyncMock(return_value=provider))
    with pytest.raises(HTTPException) as err:
        await llm_router.list_models(
            provider="azure_foundry", verify=True, session=SimpleNamespace()
        )
    assert "Azure CLI not found" in err.value.detail
