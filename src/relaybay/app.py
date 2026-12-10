"""ASGI application: board, SSE, MCP endpoint and security middleware in one process."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from relaybay import __version__
from relaybay.backup import backup_before_upgrade, record_version
from relaybay.config import Settings, load_settings
from relaybay.domain.errors import DomainError, NotFoundError
from relaybay.domain.review import MB
from relaybay.mcp_server.roles import ROLES
from relaybay.mcp_server.server import build_mcp, mcp_routes, role_path
from relaybay.security import (
    SecurityMiddleware,
    load_or_create_token,
    load_read_token,
    same_secret,
)
from relaybay.service import Service
from relaybay.web.api import build_api_router
from relaybay.web.hooks import build_hooks_router
from relaybay.web.routes import STATIC_DIR, build_router

logger = logging.getLogger("relaybay")


def create_app(settings: Settings) -> FastAPI:
    token = load_or_create_token(settings.token_path)
    read_token = load_read_token(settings.read_token_path)
    if read_token is not None and same_secret(read_token, token):
        logger.warning(
            "%s holds the full token, so it grants no read-only access and is ignored; run"
            " 'relaybay token --read-only --rotate' for a token of its own.",
            settings.read_token_path,
        )
        read_token = None
    service = Service(
        settings.db_path,
        desktop_link_template=settings.desktop_link_template,
        board_url=settings.board_link_base,
        rules=settings.rules,
        rules_table=settings.rules_table,
        rules_mode=settings.rules_mode,
        permission_defaults=settings.policy_config.get("permission_defaults"),
        guard_mode=settings.policy_config.get("guard_mode"),
        policy_file=settings.policy_path,
        attachments_dir=settings.attachments_dir,
        attachment_roots=settings.attachment_roots,
        protected_paths=[settings.token_path, settings.read_token_path],
        attachment_max_bytes=settings.attachments_max_mb * MB,
        attachment_task_max_bytes=settings.attachments_task_max_mb * MB,
        plan_reminder_every=settings.plan_reminder_every,
        plan_draft_hint_hours=settings.plan_draft_hint_hours,
        owner_names=settings.owner_names,
        require_tracker_log=settings.require_tracker_log,
        done_window_days=settings.done_window_days,
        pulse_stale_days=settings.pulse_stale_days,
        task_stale_days=settings.task_stale_days,
        digest_budget_chars=settings.digest_budget_chars,
        session_context=settings.session_context,
        session_context_project_chars=settings.session_context_project_chars,
        coordinators=settings.coordinators,
        max_concurrent_sessions=settings.max_concurrent_sessions,
        archive_purge_days=settings.archive_purge_days,
    )
    # `/mcp` is the full set; `/mcp/<role>` a role's tool list and instructions (roles.py).
    servers = {
        role_path(role): build_mcp(
            service, require_tracker_log=settings.require_tracker_log, role=role
        )
        for role in (None, *ROLES)
    }
    mcp = servers["/mcp"]

    service.update.enabled = settings.update_check

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Before start(), which migrates the database; the version is recorded only after it.
        backup_before_upgrade(settings)
        await service.start()
        record_version(settings.home)
        loops = [
            asyncio.create_task(service.concurrency_loop()),
            asyncio.create_task(service.question_loop()),
        ]
        if settings.archive_purge_days:
            loops.append(asyncio.create_task(service.archive_purge_loop()))
        if settings.update_check:
            loops.append(asyncio.create_task(service.update_loop(settings.update_check_hours)))
        try:
            async with contextlib.AsyncExitStack() as stack:
                for server in servers.values():
                    await stack.enter_async_context(server.session_manager.run())
                yield
        finally:
            for loop in loops:
                loop.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await loop
            await service.close()

    app = FastAPI(
        title="relaybay",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.service = service
    app.state.mcp = mcp
    app.state.mcp_servers = servers

    allowed = settings.host_allow_list()
    app.router.routes.extend(mcp_routes(servers, allowed))
    app.include_router(
        build_hooks_router(
            service, wake_hold=settings.wake_hold_seconds, wake_poll=settings.wake_poll_seconds
        )
    )
    app.include_router(build_api_router(service))
    app.include_router(build_router(service, settings, token, read_token))
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.add_middleware(
        SecurityMiddleware, token=token, allowed_hosts=allowed, read_token=read_token
    )

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError) -> PlainTextResponse:
        status = 404 if isinstance(exc, NotFoundError) else 400
        return PlainTextResponse(str(exc), status_code=status)

    return app


def server_options(settings: Settings) -> dict[str, Any]:
    """uvicorn options shared by `relaybay serve` and the desktop program's embedded server."""
    return {
        "host": settings.host,
        "port": settings.port,
        "proxy_headers": False,
        "server_header": False,
        # MCP streams never finish on their own; do not wait for them on Ctrl+C or Quit.
        "timeout_graceful_shutdown": 2,
    }


def make_server(app: FastAPI, **options: Any) -> Any:
    """A uvicorn server that ends the board's event streams before it waits for connections:
    the browsers' /events never close by themselves, so a plain shutdown would wait the graceful
    timeout for them and then cut them with a CancelledError traceback in the log."""
    import uvicorn

    class Server(uvicorn.Server):
        async def shutdown(self, sockets: list[Any] | None = None) -> None:
            app.state.service.bus.close()
            app.state.service.stopping = True  # the wake-up long polls answer 204 and end
            await super().shutdown(sockets)

    return Server(uvicorn.Config(app, **options))


def create_app_from_env() -> FastAPI:
    """Factory for `uvicorn --reload`, which re-imports the app in a child process."""
    return create_app(load_settings(serving=True))
