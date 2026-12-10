"""FastAPI application entry point and factory for NEXUS AI Control Tower."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import time
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError

from app.api.router import api_router
from app.api.v1.health import health_check
from app.core.config import Settings, get_settings
from app.core.database import (
    clear_database_caches,
    get_engine,
    mask_database_url,
    session_scope,
    validate_database_connection,
)
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger, request_id_ctx
from app.core.rate_limit import SlidingWindowRateLimiter, build_rate_limit_response
from app.integrations.agents.contract import AgentFramework
from app.integrations.agents.mock.agents import create_mock_adapter, register_default_mock_agents
from app.models import Agent
from app.monitoring import HeartbeatMissTracker
from app.repositories.agent_repository import AgentRepository
from app.schemas.health import HealthResponse, RootInfoResponse
from app.services.agent_gateway import AgentIntegrationGateway
from app.services.agent_service import AgentService
from app.services.seed_service import seed_demo_control_tower_data
from app.services.workflow_service import WorkflowControlRegistry
from app.websocket.manager import WebSocketConnectionManager

OPENAPI_TAGS = [
    {
        "name": "System",
        "description": "Root discovery and service metadata endpoints.",
    },
    {
        "name": "Health",
        "description": "Liveness and readiness probes for monitoring and orchestration.",
    },
    {
        "name": "Authentication",
        "description": "User registration, JWT login, and role-based identity endpoints.",
    },
    {
        "name": "Dashboard & Settings",
        "description": "Unified dashboard overview, projects, non-secret runtime settings, and AI telemetry Q&A.",
    },
    {
        "name": "Agents",
        "description": "Agent registration, lifecycle execution, status, health, and execution history.",
    },
    {
        "name": "Workflows",
        "description": "10-stage SDLC workflow orchestration, NetworkX DAG dependencies, and task scheduling.",
    },
    {
        "name": "Monitoring & Logs",
        "description": "Centralized log ingestion/querying, agent telemetry, and heartbeat monitoring.",
    },
    {
        "name": "Failures & Dependencies",
        "description": "Operational failure detection, NetworkX impact analysis, and dependency graphs.",
    },
    {
        "name": "Costs & Analytics",
        "description": "Token accounting, simulated vs reported cost attribution, trends, and KPI analytics.",
    },
    {
        "name": "Human Control & Approvals",
        "description": "Authorized agent intervention, human-in-the-loop approval gates, notifications, and audit trail.",
    },
    {
        "name": "WebSockets",
        "description": "Real-time WebSocket streams for dashboard state and centralized logs.",
    },
]


def _default_mock_adapter_factory(agent: Agent):
    """Build a simulated mock adapter when an API-registered agent uses framework='mock'."""
    if agent.framework != AgentFramework.MOCK.value:
        return None
    caps = [cap.capability_name for cap in (agent.capabilities or []) if cap.is_enabled]
    return create_mock_adapter(
        agent_id=f"mock-{agent.slug}",
        slug=agent.slug,
        agent_name=agent.name,
        role=agent.role,
        description=agent.description,
        capabilities=caps,
        version=agent.version,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and graceful shutdown lifecycle."""
    settings = getattr(app.state, "settings", None) or get_settings()
    logger = get_logger("nexus.lifecycle")
    app.state.started_at = time.monotonic()
    logger.info(
        "Starting %s v%s (environment=%s)",
        settings.APP_NAME,
        settings.APP_VERSION,
        settings.ENVIRONMENT,
    )
    prod_issues = settings.validate_production_security()
    if prod_issues:
        raise RuntimeError("Unsafe production configuration: " + "; ".join(prod_issues))

    if settings.DATABASE_URL:
        db_ok, db_err = validate_database_connection(database_url=settings.DATABASE_URL)
        if db_ok:
            logger.info("Database connectivity verified (%s)", mask_database_url(settings.DATABASE_URL))
            try:
                engine = get_engine(settings.DATABASE_URL)
                if inspect(engine).has_table("agents"):
                    with session_scope(settings.DATABASE_URL) as db:
                        svc = AgentService(
                            repository=AgentRepository(db),
                            gateway=app.state.agent_gateway,
                            adapter_factory=app.state.mock_adapter_factory,
                        )
                        synced = svc.sync_gateway_agents_to_db()
                        if synced:
                            logger.info("Synced %s default agent(s) into database", synced)
                        if settings.SEED_DEMO_DATA and inspect(engine).has_table("workflows"):
                            if seed_demo_control_tower_data(
                                db,
                                app.state.agent_gateway,
                                app.state.mock_adapter_factory,
                            ):
                                logger.info("Seeded initial demo Control Tower workflows")
            except SQLAlchemyError as exc:
                logger.warning("Skipped startup agent sync: %s", exc)
        else:
            logger.warning(
                "Database not reachable at startup (%s): %s",
                mask_database_url(settings.DATABASE_URL),
                db_err,
            )
    yield
    clear_database_caches()
    logger.info("Shutting down %s", settings.APP_NAME)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    settings = settings_override or get_settings()
    configure_logging(log_level=settings.LOG_LEVEL, log_format=settings.LOG_FORMAT)
    logger = get_logger("nexus.http")

    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description=settings.APP_DESCRIPTION,
        docs_url=settings.DOCS_URL,
        redoc_url=settings.REDOC_URL,
        openapi_url=settings.OPENAPI_URL,
        openapi_tags=OPENAPI_TAGS,
        lifespan=lifespan,
    )
    app.state.started_at = time.monotonic()
    app.state.settings = settings
    gateway = AgentIntegrationGateway()
    if settings.REGISTER_DEFAULT_MOCK_AGENTS:
        register_default_mock_agents(gateway.registry, step_delay_seconds=0.005)
    app.state.agent_gateway = gateway
    app.state.mock_adapter_factory = _default_mock_adapter_factory
    app.state.workflow_controls = WorkflowControlRegistry()
    app.state.ws_manager = WebSocketConnectionManager()
    app.state.heartbeat_miss_tracker = HeartbeatMissTracker()
    app.state.rate_limiter = SlidingWindowRateLimiter(
        requests_per_minute=settings.RATE_LIMIT_REQUESTS_PER_MINUTE,
        auth_requests_per_minute=settings.RATE_LIMIT_AUTH_REQUESTS_PER_MINUTE,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
        allow_methods=settings.CORS_ALLOW_METHODS,
        allow_headers=settings.CORS_ALLOW_HEADERS,
        expose_headers=["X-Request-ID", "X-RateLimit-Limit", "Retry-After"],
    )

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-ID") or uuid4().hex[:16]
        request.state.request_id = request_id
        token = request_id_ctx.set(request_id)
        start_time = time.perf_counter()

        path = request.url.path
        if settings.RATE_LIMIT_ENABLED and path not in {"/health", f"{settings.API_V1_PREFIX}/health"}:
            client_ip = request.client.host if request.client else "unknown"
            is_auth = path.startswith(f"{settings.API_V1_PREFIX}/auth/")
            allowed, limit, retry_after = app.state.rate_limiter.check(client_ip, is_auth=is_auth)
            if not allowed:
                request_id_ctx.reset(token)
                return build_rate_limit_response(request, limit=limit, retry_after=retry_after)

        try:
            response = await call_next(request)
        finally:
            duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
            request_id_ctx.reset(token)

        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        logger.info(
            "%s %s -> %s (%.2fms)",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response

    register_exception_handlers(app, debug=settings.DEBUG)
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    @app.get(
        "/",
        response_model=RootInfoResponse,
        tags=["System"],
        summary="API Root Discovery",
        description="Returns basic service information and documentation endpoints.",
    )
    async def root() -> RootInfoResponse:
        return RootInfoResponse(
            service=settings.APP_NAME,
            version=settings.APP_VERSION,
            environment=settings.ENVIRONMENT,
            api_v1_prefix=settings.API_V1_PREFIX,
            ws_v1_prefix=settings.WS_V1_PREFIX,
            docs_url=settings.DOCS_URL,
            redoc_url=settings.REDOC_URL,
            health_url=f"{settings.API_V1_PREFIX}/health",
        )

    @app.get(
        "/health",
        response_model=HealthResponse,
        tags=["Health"],
        summary="Root Health Check Alias",
        description="Alias to the versioned health endpoint for standard container probes.",
    )
    async def root_health(request: Request) -> HealthResponse:
        return await health_check(request)

    return app


app = create_app()
