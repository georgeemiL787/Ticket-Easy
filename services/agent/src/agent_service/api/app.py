"""The HTTP API. Start it with: make run  (port 8010)."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from agent_service.api import alerts as alerts_api
from agent_service.api import auth as auth_api
from agent_service.api import bundles as bundles_api
from agent_service.api import (
    business_tools,
    capabilities,
    chat,
    dashboard,
    inbox,
    knowledge,
    onboarding,
    testadmin,
    tool_setup,
    traces,
)
from agent_service.api.errors import install_error_handlers
from agent_service.api.ratelimit import RateLimiter
from agent_service.config import PROJECT_ROOT, Settings, unknown_setting_warnings
from agent_service.container import Container, build_container
from agent_service.monitoring.alerts import alert_loop
from agent_service.observability import bind_context, clear_context, configure_logging, flush_langfuse, get_logger, init_langfuse, init_tenant_routing
from agent_service.retention import retention_loop

REQUEST_ID_HEADER = "X-Request-ID"
SERVER_TIME_HEADER = "X-Server-Time"
log = get_logger(__name__)


CHAT_DIR = PROJECT_ROOT / "web" / "chat"
INBOX_DIR = PROJECT_ROOT / "web" / "inbox"
SHARED_UI_DIR = PROJECT_ROOT / "web" / "shared"  # the aurora look shared by the chat and the inbox
DASHBOARD_DIR = PROJECT_ROOT / "web" / "dashboard"  # the built dashboard app (npm run build in apps/dashboard/)


def mount_chat_page(app: FastAPI) -> None:
    """The browser chat: /chat?tenant_id=shop_001 (plain HTML and JavaScript, no build step)."""
    if not (CHAT_DIR / "index.html").is_file():
        return

    @app.get("/chat", include_in_schema=False)
    async def chat_page() -> FileResponse:
        return FileResponse(CHAT_DIR / "index.html", media_type="text/html")

    app.mount("/chat/static", StaticFiles(directory=CHAT_DIR), name="chat-static")


def mount_shared_ui(app: FastAPI) -> None:
    """The look shared by the chat and the inbox pages: /ui/aurora.css."""
    if SHARED_UI_DIR.is_dir():
        app.mount("/ui", StaticFiles(directory=SHARED_UI_DIR), name="shared-ui")


def mount_inbox_page(app: FastAPI) -> None:
    """The support inbox: /inbox (plain HTML and JavaScript, no build step)."""
    if not (INBOX_DIR / "index.html").is_file():
        return

    @app.get("/inbox", include_in_schema=False)
    async def inbox_page() -> FileResponse:
        return FileResponse(INBOX_DIR / "index.html", media_type="text/html")

    app.mount("/inbox/static", StaticFiles(directory=INBOX_DIR), name="inbox-static")


def mount_dashboard_app(app: FastAPI, directory: Path = DASHBOARD_DIR) -> None:
    """The manager dashboard app at /dashboard. A path under it that is not a file serves index.html, so the app's
    own routes (/dashboard/conversations, ...) can be opened or reloaded. Without a build it says how to make one."""

    @app.get("/dashboard", include_in_schema=False)
    @app.get("/dashboard/{path:path}", include_in_schema=False)
    def dashboard_page(path: str = "") -> Response:  # sync: it reads files, so FastAPI runs it in a worker thread
        root = directory.resolve()
        wanted = (root / path).resolve()
        if path and wanted.is_file() and root in wanted.parents:
            return FileResponse(wanted)
        if (root / "index.html").is_file():
            return FileResponse(root / "index.html", media_type="text/html")
        return PlainTextResponse(
            "The dashboard is not built yet: run `npm ci && npm run build` in apps/dashboard/.", 503
        )


def create_app(*, settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    """Build the app. The container is built at startup from settings (or the environment) unless one is given."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        built = container
        if built is None:
            resolved = settings or Settings.from_env()
            configure_logging(json_logs=resolved.log_json)
            for warning in unknown_setting_warnings():
                log.warning(warning)
            # Initialize Langfuse if keys are provided
            if resolved.langfuse_public_key and resolved.langfuse_secret_key and resolved.langfuse_host:
                secret = resolved.langfuse_secret_key.get_secret_value() if resolved.langfuse_secret_key else ""
                if init_langfuse(resolved.langfuse_public_key, secret, resolved.langfuse_host):
                    log.info("langfuse_enabled", host=resolved.langfuse_host)
            built = build_container(resolved)
            # Phase 2: per-tenant Langfuse routing (no-op when disabled)
            if resolved.langfuse_tenant_routing:
                tenant_ids = list(built.tenants.tenant_ids())
                routing_map = init_tenant_routing(resolved, tenant_ids)
                log.info("langfuse_tenant_routing", routing=routing_map)
            else:
                log.info("langfuse_tenant_routing_off", note="all tenants use shared project")
        app.state.container = built
        app.state.events = built.events
        if built.bundles is not None:
            await built.bundles.load()  # the active bundle of every business replaces its tenant file
        app.state.rate_limiter = RateLimiter(built.settings.rate_limit_per_minute)
        log.info("started", backends=built.settings.backends, tenants=list(built.tenants.tenant_ids()))
        retention = asyncio.create_task(retention_loop(built))
        tasks = [retention]
        if built.alert_engine is not None:
            tasks.append(
                asyncio.create_task(alert_loop(built.alert_engine, interval_s=built.settings.alert_interval_s))
            )
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if built.tools is not None:
                await built.tools.aclose()  # stop the tools service MCP server processes
            flush_langfuse()  # Flush pending Langfuse events on shutdown
            log.info("shutdown_complete")

    app = FastAPI(title="Ticket-Easy agent service", version="0.1.0", lifespan=lifespan)
    install_error_handlers(app)
    auth_api.install(app)  # sign-in, and the deny-by-default guard in front of every route below
    app.include_router(chat.router)
    app.include_router(traces.router)
    app.include_router(inbox.router)
    app.include_router(alerts_api.router)
    chosen = container.settings if container is not None else (settings or Settings.from_env())
    if chosen.enable_test_admin:  # sandbox-only endpoints, off unless AGENT_ENABLE_TEST_ADMIN=1
        testadmin.install(app)
    app.include_router(dashboard.router)
    app.include_router(capabilities.router)
    app.include_router(business_tools.router)
    app.include_router(bundles_api.router)
    app.include_router(tool_setup.router)
    app.include_router(knowledge.router)
    app.include_router(onboarding.router)
    mount_chat_page(app)
    mount_shared_ui(app)
    mount_inbox_page(app)
    mount_dashboard_app(app)

    @app.middleware("http")
    async def request_context(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
        request.state.request_id = request_id
        clear_context()
        bind_context(request_id=request_id)
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = request_id
        built: Container | None = getattr(request.app.state, "container", None)
        if (
            built is not None
        ):  # the service's own now: a pinned demo clock differs from the browser's, ages must follow it
            response.headers[SERVER_TIME_HEADER] = built.clock.now().isoformat()
        return response

    @app.get("/health")
    async def health(request: Request) -> dict[str, object]:
        built: Container = request.app.state.container
        return {"status": "ok", "mode": built.settings.backends, "tenants": list(built.tenants.tenant_ids())}

    return app


app = create_app()
