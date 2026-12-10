"""FastAPI application entrypoint.

Serves both the JSON API (under ``/api``) and the built React SPA (mounted at
``/``). In development, run Vite separately on :5173 and let it proxy to this
process; in production a single uvicorn handles everything.
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.resources import as_file, files
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from fastapi import APIRouter, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles

if TYPE_CHECKING:
    from starlette.routing import Route

from precursor import __version__
from precursor.backend import instances
from precursor.backend.config import get_settings
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.plugins import discover
from precursor.backend.routers import (
    agent_runtime,
    agents,
    approval_rules,
    approvals,
    artifacts,
    attachments,
    canvas,
    chat,
    chat_messages,
    chats,
    collections,
    commands,
    definitions,
    drawio,
    events,
    github,
    iq,
    issue,
    live,
    live_segments,
    llm,
    mcp,
    mcp_user_servers,
    me,
    memories,
    openai_proxy,
    plugins,
    raw,
    refine,
    reminders,
    remote,
    roles,
    search,
    sessions,
    settings,
    skills,
    stats,
    steps,
    stt,
    summary,
    telemetry,
    topic_summary,
    topics,
    transfer,
    version,
    wakeups,
    workflows,
    workspace_moves,
    workspaces,
)
from precursor.backend.services.definitions import overlay as definition_overlay
from precursor.backend.services.definitions.migration import (
    adopt_files_if_fresh,
    backfill_role_files,
)
from precursor.backend.services.llm import ProviderConfigurationError
from precursor.backend.services.llm.base import LLMError
from precursor.backend.services.llm.one_shot import LLMCallFailed
from precursor.backend.services.remote_access import is_remote
from precursor.backend.services.remote_access.gate import RemoteAccessGate
from precursor.backend.services.roles import ensure_default_role_file

logger = logging.getLogger(__name__)


class _Lifecycle(Protocol):
    """A background component the app starts on boot and stops on shutdown."""

    async def start(self) -> None: ...

    async def stop(self) -> None: ...


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Before touching the database: marks this data as live for `instance remove`,
    # and refuses to start when another process already serves it.
    instances.claim_data_dir(get_settings().data_dir)
    await init_db()
    async with SessionLocal() as session:
        # Which source declares agents and workflows (the migration's choice).
        await definition_overlay.refresh_source(session)
        # A new install starts in files mode: nothing to migrate.
        await adopt_files_if_fresh(session)
        # An install already in files mode before roles became files.
        await backfill_role_files(session)
        # Files mode: roles live in the folder, where the default must exist.
        ensure_default_role_file()
        from precursor.backend.services.app_settings import resolve_agents_enabled
        from precursor.backend.services.definitions.anchors import restore_pins
        from precursor.backend.services.definitions.home import ensure_definitions_workspace

        # The built-in "Agents & workflows" workspace, where Agents mode is used.
        if definition_overlay.files_mode() or await resolve_agents_enabled(session):
            await ensure_definitions_workspace(session)
        # Files mode: runs in flight keep executing the version they started from.
        await restore_pins(session)
    from precursor.backend.services.blob_store import gc_orphan_blobs

    try:
        removed = await gc_orphan_blobs()
        if removed:
            logger.info("Removed %d orphaned attachment blob(s) on startup", removed)
    except Exception:  # pragma: no cover - best-effort cleanup
        logger.warning("Orphan blob sweep failed", exc_info=True)
    from precursor.backend.services.tool_result_retention import prune_expired_tool_results

    try:
        pruned = await prune_expired_tool_results()
        if pruned.rows:
            logger.info("Pruned %d expired tool result(s) on startup", pruned.rows)
    except Exception:  # pragma: no cover - best-effort cleanup
        logger.warning("Tool-result retention sweep failed", exc_info=True)
    from precursor.backend.services.live_transcript_retention import (
        prune_expired_live_transcripts,
    )

    try:
        removed_segments = await prune_expired_live_transcripts()
        if removed_segments.rows:
            logger.info(
                "Deleted %d expired Live transcript segment(s) on startup", removed_segments.rows
            )
    except Exception:  # pragma: no cover - best-effort cleanup
        logger.warning("Live-transcript retention sweep failed", exc_info=True)
    from precursor.backend.services.agent_event_retention import prune_agent_events

    try:
        pruned_events = await prune_agent_events()
        if pruned_events.rows:
            logger.info("Pruned %d archived agent event(s) on startup", pruned_events.rows)
    except Exception:  # pragma: no cover - best-effort cleanup
        logger.warning("Agent-event retention sweep failed", exc_info=True)
    from precursor.backend.services.workflow_step_retention import (
        prune_expired_workflow_step_inputs,
    )

    try:
        cleared_steps = await prune_expired_workflow_step_inputs()
        if cleared_steps.rows:
            logger.info("Cleared %d workflow step input(s) on startup", cleared_steps.rows)
    except Exception:  # pragma: no cover - best-effort cleanup
        logger.warning("Workflow-step retention sweep failed", exc_info=True)
    if get_settings().iq_enabled:
        from precursor.backend.services.iq import indexer as iq_indexer

        try:
            await iq_indexer.ensure_index_version()
        except Exception:  # pragma: no cover - the index is derived; never fatal
            logger.warning("Precursor IQ index bootstrap failed", exc_info=True)
    from precursor.backend.services.mcp.user_servers import hydrate_user_entries

    await hydrate_user_entries()
    # Plugins were discovered while the app was built (before the SPA
    # catch-all); their *runtime* state needs the database, so it resolves here:
    # which plugins the user switched off, and the MCP servers the enabled ones
    # contribute.
    from precursor.backend.plugins.mcp import hydrate_plugin_servers
    from precursor.backend.plugins.state import refresh as refresh_plugin_state

    await refresh_plugin_state()
    hydrate_plugin_servers()
    from precursor.backend.services.mcp.client import get_mcp_client_manager
    from precursor.backend.services.mcp.workiq_preview import (
        build_oauth_provider,
        resolve_workiq_preview,
    )

    if await resolve_workiq_preview():
        get_mcp_client_manager().configure_workiq_preview(
            True, auth_provider=build_oauth_provider()
        )
    from precursor.backend.services.mcp.agent365 import configure_agent365_servers

    await configure_agent365_servers()
    from precursor.backend.services.mcp.client import configure_playwright_server

    await configure_playwright_server()
    # Seed the tool catalogues from disk *after* the entries are configured (the
    # configure_* calls above reset ``tools``), so Settings and the first prompt
    # both have a catalogue before anything connects.
    from precursor.backend.services.mcp import tool_cache

    try:
        await tool_cache.hydrate_entries()
    except Exception:  # pragma: no cover - defensive: a cold cache is not fatal
        logger.warning("MCP tool-cache hydration failed", exc_info=True)
    from precursor.backend.services.agent_event_ticker import get_agent_event_ticker
    from precursor.backend.services.agents.manager import get_agent_manager
    from precursor.backend.services.approval_expiry_ticker import get_approval_expiry_ticker
    from precursor.backend.services.backup_ticker import get_backup_ticker
    from precursor.backend.services.iq.ticker import get_iq_ticker
    from precursor.backend.services.live_transcript_ticker import get_live_transcript_ticker
    from precursor.backend.services.mcp.warmup import get_mcp_warmup
    from precursor.backend.services.mcp.workiq_keepalive import get_workiq_keepalive
    from precursor.backend.services.reminder_ticker import get_reminder_ticker
    from precursor.backend.services.remote_access.tunnel import get_tunnel
    from precursor.backend.services.scheduler import get_scheduler
    from precursor.backend.services.sub_session_ticker import get_sub_session_ticker
    from precursor.backend.services.telemetry.ticker import get_telemetry_ticker
    from precursor.backend.services.tool_result_ticker import get_tool_result_ticker
    from precursor.backend.services.wakeup_ticker import get_wakeup_ticker

    # Started in order, stopped in the same order. The IQ indexer is shut down
    # between the two groups, once nothing polls it any more.
    pollers: list[_Lifecycle] = [
        get_scheduler(),
        get_reminder_ticker(),
        get_wakeup_ticker(),
        get_sub_session_ticker(),
        get_tool_result_ticker(),
        get_live_transcript_ticker(),
        get_agent_event_ticker(),
        get_backup_ticker(),
        get_approval_expiry_ticker(),
        get_iq_ticker(),
        get_telemetry_ticker(),
    ]
    services: list[_Lifecycle] = [
        get_workiq_keepalive(),
        get_mcp_warmup(),
        get_agent_manager(),
        get_tunnel(),
    ]
    for component in (*pollers, *services):
        await component.start()
    try:
        # The mounted streamable-HTTP MCP app needs its session manager's task group
        # running for the lifetime of the server (the mount itself doesn't start it).
        mcp_instance = getattr(app.state, "precursor_http_mcp", None)
        if mcp_instance is not None:
            async with mcp_instance.session_manager.run():
                yield
        else:
            yield
    finally:
        from precursor.backend.services.chat_autoname import cancel_pending_autonames

        await cancel_pending_autonames()
        for component in pollers:
            await component.stop()
        from precursor.backend.services.iq import indexer as iq_indexer

        await iq_indexer.shutdown()
        for component in services:
            await component.stop()
        from precursor.backend.services.mcp.client import get_mcp_client_manager

        await get_mcp_client_manager().aclose()


class _McpHttpGate:
    """Gate the mounted MCP HTTP app behind the live ``mcp_http_enabled`` setting.

    Also enforces a loopback-bind guard: an unauthenticated endpoint must never
    answer when the app is bound to a non-loopback host (e.g. 0.0.0.0). When
    closed it returns 404 so the endpoint simply appears absent. The MCP SDK's own
    Host-header allowlist (set in ``precursor_server``) is the second layer.
    """

    def __init__(self, inner: object, host: str) -> None:
        from precursor.backend.services.mcp.precursor_server import is_loopback_host

        self._inner = inner
        self._loopback = is_loopback_host(host)

    async def __call__(self, scope, receive, send):  # type: ignore[no-untyped-def]
        # Local-only: a tunnel forwards to loopback, so the bind check alone
        # would let a remote request through.
        if scope["type"] == "http" and (is_remote(scope) or not await self._open()):
            await send(
                {
                    "type": "http.response.start",
                    "status": 404,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8")],
                }
            )
            await send({"type": "http.response.body", "body": b"Not Found"})
            return
        await self._inner(scope, receive, send)  # type: ignore[operator]

    async def _open(self) -> bool:
        if not self._loopback:
            return False
        from precursor.backend.db import SessionLocal
        from precursor.backend.services.app_settings import resolve_mcp_http_enabled

        async with SessionLocal() as session:
            return await resolve_mcp_http_enabled(session)


def _frontend_dist_dir() -> Path | None:
    """Locate the built SPA assets.

    Looks first inside the installed wheel (``precursor/frontend_dist``), then
    falls back to the source tree (``frontend/dist``) so ``uvicorn`` works
    from a checkout without ``pip install``.
    """
    try:
        resource = files("precursor").joinpath("frontend_dist")
        with as_file(resource) as path:
            if path.is_dir():
                return path
    except (ModuleNotFoundError, FileNotFoundError):
        pass

    repo_root = Path(__file__).resolve().parents[2]
    candidate = repo_root / "frontend" / "dist"
    return candidate if candidate.is_dir() else None


def _website_dist_dir() -> Path | None:
    """Locate the built VitePress docs, expected to be built with base ``/docs/``.

    Mirrors :func:`_frontend_dist_dir`: an installed wheel bundles the site as
    ``precursor/website_dist``; a source checkout falls back to VitePress's
    default output at ``website/.vitepress/dist``. Returns ``None`` when the docs
    have not been built (``precursor --dev`` serves them via a live VitePress
    server instead, so this static path is unused there).
    """
    try:
        resource = files("precursor").joinpath("website_dist")
        with as_file(resource) as path:
            if path.is_dir():
                return path
    except (ModuleNotFoundError, FileNotFoundError):
        pass

    repo_root = Path(__file__).resolve().parents[2]
    candidate = repo_root / "website" / ".vitepress" / "dist"
    return candidate if candidate.is_dir() else None


def _install_event_relay(host: str, port: int) -> None:
    """Make this process the event-bus origin and equip its children to reach it.

    Several built-in MCP servers (``precursor`` above all) run as stdio
    subprocesses that share the database but not the in-memory event bus, so a
    write made there — filing a note, posting a message — never reached a
    browser. Exporting the relay URL + a per-process token into ``os.environ``
    means every child spawned with a forwarded environment can hand its events
    back to :mod:`precursor.backend.routers.events`, with no per-spawn wiring.

    The token is minted once per interpreter: re-minting on a second
    ``create_app()`` (tests build several) would strand children already holding
    the first one.
    """
    from precursor.backend.services import events as events_service

    events_service.mark_app_process()
    token = os.environ.get(events_service.RELAY_TOKEN_ENV, "").strip()
    if not token:
        token = events_service.new_relay_token()
    os.environ.update(events_service.relay_child_env(host=host, port=port, token=token))


def create_app() -> FastAPI:
    cfg = get_settings()
    # Claim the SSE origin for this interpreter and publish the coordinates a
    # stdio MCP child needs to relay its events back here. Done before anything
    # snapshots ``os.environ`` for a subprocess (the MCP client does, at
    # construction) so every child inherits them.
    _install_event_relay(cfg.host, cfg.port)
    app = FastAPI(
        title="Precursor",
        version=__version__,
        description="Per-topic AI chat for work follow-up.",
        lifespan=lifespan,
        # Free the ``/docs`` path for the in-app documentation site (mounted
        # below). FastAPI's interactive API docs move under the ``/api``
        # namespace instead: Swagger UI at ``/api/docs``, ReDoc at
        # ``/api/redoc``, and the OpenAPI schema at ``/api/openapi.json``.
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
    )

    # A request from a tunnel is checked before any route runs. Added first so
    # CORS (added next) wraps it: preflights carry no cookie and are answered
    # by CORS, and the gate's 401s still get CORS headers.
    app.add_middleware(RemoteAccessGate)

    if cfg.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.exception_handler(LLMCallFailed)
    async def _llm_call_failed(_request: Request, exc: LLMCallFailed) -> JSONResponse:
        # One mapping for every one-shot feature that doesn't handle the failure
        # itself: a provider outage is an upstream error, not a server bug.
        logger.warning("%s: LLM call failed: %s", exc.source, exc)
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"detail": exc.detail},
        )

    @app.exception_handler(LLMError)
    async def _llm_error(_request: Request, exc: LLMError) -> JSONResponse:
        # A provider rejection (rate limit, bad request) reaching a route that
        # runs the chat engine (step and plan assessments...): show its message
        # as an upstream error instead of a bare 500.
        logger.warning("LLM provider error: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"detail": str(exc) or "The model provider rejected the request."},
        )

    @app.exception_handler(ProviderConfigurationError)
    async def _provider_configuration_failed(
        _request: Request, exc: ProviderConfigurationError
    ) -> JSONResponse:
        logger.warning("LLM provider configuration: %s", exc)
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.middleware("http")
    async def _client_id_middleware(request, call_next):  # type: ignore[no-untyped-def]
        # Tag this request with the originating window's id so events
        # published by handlers can be echo-suppressed in that window.
        from precursor.backend.services.events import set_current_client_id

        set_current_client_id(request.headers.get("x-client-id"))
        return await call_next(request)

    # API
    for r in (
        topics.router,
        chat.router,
        chats.router,
        chat_messages.router,
        approval_rules.router,
        approvals.topic_router,
        approvals.chat_router,
        attachments.router,
        settings.router,
        github.router,
        mcp.router,
        mcp_user_servers.router,
        llm.router,
        openai_proxy.router,
        summary.router,
        topic_summary.router,
        issue.router,
        me.router,
        commands.router,
        skills.router,
        roles.router,
        collections.router,
        memories.router,
        events.router,
        workspace_moves.router,
        workspaces.router,
        artifacts.router,
        canvas.router,
        reminders.router,
        wakeups.router,
        sessions.router,
        agent_runtime.router,
        agents.router,
        workflows.router,
        steps.router,
        steps.steps_router,
        transfer.router,
        definitions.router,
        stt.router,
        live.router,
        live_segments.router,
        raw.router,
        drawio.router,
        # Serves the self-hosted draw.io webapp; registered before the SPA
        # catch-all below so /drawio/* resolves to the editor assets.
        drawio.assets_router,
        version.router,
        stats.router,
        search.router,
        iq.router,
        refine.router,
        telemetry.router,
        remote.router,
        remote.public_router,
    ):
        app.include_router(r)

    # Plugin contributions are mounted here, not in the lifespan: routes are
    # matched in registration order, so a plugin router appended after the SPA
    # catch-all below would be shadowed by it.
    discover(app)

    # The plugin-facing API (descriptors, the installed list, toggles and asset
    # serving) is itself a core router, registered after `discover` so a plugin
    # can't shadow it.
    app.include_router(plugins.router)

    plugin_router = APIRouter(prefix="/api", tags=["health"])

    @plugin_router.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    app.include_router(plugin_router)

    # Outbound MCP over HTTP — serve the built-in "precursor" server's
    # streamable-HTTP endpoint at exactly /mcp. It runs in this process (so
    # post_message events reach the SPA) and inherits the app's bind. Access is
    # gated live by the mcp_http_enabled setting + a loopback guard; the session
    # manager's task group is started in the lifespan above (keyed off
    # app.state). A fresh instance per app keeps the run-once session manager
    # isolated.
    #
    # We reuse the SDK's own Route('/mcp') instead of app.mount("/mcp", …): a
    # mount only matches "/mcp/…", so a bare POST /mcp would fall through to the
    # SPA catch-all (GET-only) and 405. The exact Route matches /mcp for all
    # methods, with no trailing-slash redirect. It is appended before the SPA
    # fallback below.
    from precursor.backend.services.mcp.precursor_server import build_http_app, build_mcp

    precursor_mcp = build_mcp()
    _mcp_http_app = build_http_app(precursor_mcp)  # builds Route + manager
    app.state.precursor_http_mcp = precursor_mcp
    mcp_route = cast("Route", _mcp_http_app.routes[0])
    if getattr(mcp_route, "path", None) != "/mcp":  # defensive: SDK shape changed
        logger.warning(
            "Unexpected MCP route path %r; HTTP transport may misbehave",
            getattr(mcp_route, "path", None),
        )
    mcp_route.app = _McpHttpGate(mcp_route.app, cfg.host)
    app.router.routes.append(mcp_route)

    # In-app documentation (VitePress). In production the site is pre-built with
    # base ``/docs/`` and served statically here; in ``precursor --dev`` a live
    # VitePress dev server handles ``/docs`` (via the Vite proxy) for HMR, so
    # these routes are the single-port/production path. Registered *before* the
    # SPA catch-all below so ``/docs/*`` wins over it. GitHub Pages builds the
    # same source with base ``/`` and is entirely independent of this.
    docs_dist = _website_dist_dir()
    docs_root = docs_dist.resolve() if docs_dist is not None else None

    @app.get("/docs", include_in_schema=False)
    async def docs_index_redirect() -> RedirectResponse:
        # VitePress base is ``/docs/`` (trailing slash); normalise the bare path.
        return RedirectResponse("/docs/")

    @app.get("/docs/{full_path:path}", include_in_schema=False)
    async def docs_static(full_path: str) -> Response:
        if docs_root is None:
            return PlainTextResponse(
                "Docs are not built. Run `make docs` to build them, or use "
                "`precursor --dev` for live docs with hot reload.",
                status_code=404,
            )
        # Resolve VitePress cleanUrls: try the exact file, then ``<path>.html``,
        # then ``<path>/index.html``; fall back to the site's 404 page. The
        # containment check guards against path traversal (``../``).
        rel = full_path or "index.html"
        for candidate_rel in (rel, f"{rel}.html", f"{rel}/index.html"):
            candidate = (docs_root / candidate_rel).resolve()
            if candidate.is_relative_to(docs_root) and candidate.is_file():
                return FileResponse(candidate)
        not_found = docs_root / "404.html"
        if not_found.is_file():
            return FileResponse(not_found, status_code=404)
        return PlainTextResponse("Not Found", status_code=404)

    # SPA
    dist = _frontend_dist_dir()
    if dist is not None:
        assets_dir = dist / "assets"
        if assets_dir.is_dir():
            # `host-runtime.js` is the one asset with a *stable* name: the import
            # map that points plugin bundles at it has to be static, so it can't
            # be content-hashed like everything else under /assets. That makes it
            # the one asset a browser can serve stale — and since it re-exports
            # from hashed sibling chunks, a stale copy asks for a filename that
            # no longer exists after an upgrade, breaking every plugin's UI. Force
            # revalidation on it (cheap 304s), and register it before the mount so
            # the exact path wins.
            runtime_file = assets_dir / "host-runtime.js"
            if runtime_file.is_file():

                @app.get("/assets/host-runtime.js", include_in_schema=False)
                async def host_runtime() -> FileResponse:
                    return FileResponse(
                        runtime_file,
                        media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"},
                    )

            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
        index_file = dist / "index.html"
        dist_root = dist.resolve()

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str) -> FileResponse:
            # Serve a real file from the dist root (e.g. /logo.svg and anything
            # Vite copied from public/) when the path maps to one; otherwise
            # return index.html so the SPA can handle client-side routes. The
            # containment check guards against path traversal (../).
            if full_path:
                candidate = (dist_root / full_path).resolve()
                if candidate.is_relative_to(dist_root) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(index_file)
    else:
        logger.warning(
            "Frontend dist not found — build it with `npm --prefix frontend run build` "
            "or run Vite on :5173 for development."
        )

    return app


app = create_app()
