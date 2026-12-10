"""Top-level API router aggregating versioned route modules."""

from fastapi import APIRouter

from app.api.v1.agents import router as agents_router
from app.api.v1.auth import router as auth_router
from app.api.v1.costs import router as costs_router
from app.api.v1.dashboard import router as dashboard_router
from app.api.v1.failures import router as failures_router
from app.api.v1.health import router as health_router
from app.api.v1.human_control import router as human_control_router
from app.api.v1.logs import router as logs_router
from app.api.v1.monitoring import router as monitoring_router
from app.api.v1.workflows import router as workflows_router
from app.api.v1.ws import router as ws_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(dashboard_router)
api_router.include_router(agents_router)
api_router.include_router(workflows_router)
api_router.include_router(logs_router)
api_router.include_router(monitoring_router)
api_router.include_router(failures_router)
api_router.include_router(costs_router)
api_router.include_router(human_control_router)
api_router.include_router(ws_router)
