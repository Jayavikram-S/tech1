"""Phase 1 unit and integration tests for startup, config, health, CORS, and error handling."""

from pathlib import Path
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.main import create_app


def _make_test_app(*, debug: bool = False, database_url: str = ""):
    settings = Settings(
        _env_file=None,
        ENVIRONMENT="test",
        DEBUG=debug,
        LOG_LEVEL="WARNING",
        LOG_FORMAT="json",
        DATABASE_URL=database_url,
        CORS_ORIGINS=["http://localhost:3000", "null"],
    )
    return create_app(settings_override=settings)


def test_root_discovery_endpoint() -> None:
    app = _make_test_app()
    with TestClient(app) as client:
        response = client.get("/")

    assert response.status_code == 200
    body = response.json()
    assert body["service"] == "NEXUS AI Control Tower"
    assert body["environment"] == "test"
    assert body["api_v1_prefix"] == "/api/v1"
    assert body["ws_v1_prefix"] == "/api/v1/ws"
    assert body["docs_url"] == "/docs"
    assert body["health_url"] == "/api/v1/health"
    assert "X-Request-ID" in response.headers


def test_health_check_endpoints(tmp_path: Path) -> None:
    db_path = tmp_path / "health_ready.db"
    ready_app = _make_test_app(database_url=f"sqlite:///{db_path.as_posix()}")
    with TestClient(ready_app) as client:
        v1_resp = client.get("/api/v1/health")
        root_alias_resp = client.get("/health")
        ready_resp = client.get("/api/v1/health/ready")

    assert v1_resp.status_code == 200
    v1_body = v1_resp.json()
    assert v1_body["status"] == "healthy"
    assert v1_body["checks"] == {"api": "ok"}
    assert v1_body["uptime_seconds"] >= 0.0

    assert root_alias_resp.status_code == 200
    assert root_alias_resp.json()["status"] == "healthy"

    assert ready_resp.status_code == 200
    ready_body = ready_resp.json()
    assert ready_body["status"] == "ready"
    assert ready_body["checks"] == {"api": "ok", "database": "ok"}

    degraded_app = _make_test_app(database_url="")
    with TestClient(degraded_app) as client:
        degraded_resp = client.get("/api/v1/health/ready")

    assert degraded_resp.status_code == 503
    degraded_body = degraded_resp.json()
    assert degraded_body["status"] == "degraded"
    assert degraded_body["checks"]["database"] == "unavailable"


def test_swagger_and_openapi_docs_available() -> None:
    app = _make_test_app()
    with TestClient(app) as client:
        docs_resp = client.get("/docs")
        openapi_resp = client.get("/openapi.json")

    assert docs_resp.status_code == 200
    assert "Swagger UI" in docs_resp.text
    assert openapi_resp.status_code == 200
    schema = openapi_resp.json()
    assert schema["info"]["title"] == "NEXUS AI Control Tower"
    assert "/api/v1/health" in schema["paths"]


def test_cors_headers_for_frontend_origin() -> None:
    app = _make_test_app()
    with TestClient(app) as client:
        for origin in ("http://localhost:3000", "null"):
            response = client.options(
                "/api/v1/health",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert response.status_code == 200
            assert response.headers.get("access-control-allow-origin") == origin

        get_resp = client.get("/api/v1/health", headers={"Origin": "http://localhost:3000"})
        assert get_resp.status_code == 200
        assert get_resp.headers.get("access-control-allow-origin") == "http://localhost:3000"
        assert "X-Request-ID" in get_resp.headers.get("access-control-expose-headers", "")


def test_global_exception_handlers_and_request_id() -> None:
    app = _make_test_app(debug=False)

    @app.get("/_test/domain-error")
    async def raise_domain_error() -> None:
        raise NotFoundError("Agent 'coding-01' was not found.", details={"agent_id": "coding-01"})

    @app.get("/_test/unhandled-error")
    async def raise_unhandled_error() -> None:
        raise RuntimeError("Unexpected boom")

    with TestClient(app, raise_server_exceptions=False) as client:
        domain_resp = client.get("/_test/domain-error", headers={"X-Request-ID": "req-test-123"})
        not_found_resp = client.get("/api/v1/nonexistent-route")
        unhandled_resp = client.get("/_test/unhandled-error")

    assert domain_resp.status_code == 404
    assert domain_resp.headers["X-Request-ID"] == "req-test-123"
    domain_body = domain_resp.json()
    assert domain_body["request_id"] == "req-test-123"
    assert domain_body["error"]["code"] == "RESOURCE_NOT_FOUND"
    assert domain_body["error"]["details"] == {"agent_id": "coding-01"}

    assert not_found_resp.status_code == 404
    assert not_found_resp.json()["error"]["code"] == "HTTP_404"

    assert unhandled_resp.status_code == 500
    unhandled_body = unhandled_resp.json()
    assert unhandled_body["error"]["code"] == "INTERNAL_SERVER_ERROR"
    assert unhandled_body["error"]["details"] is None


def test_settings_parses_comma_and_json_cors_lists() -> None:
    comma_settings = Settings(_env_file=None, CORS_ORIGINS="http://localhost:3000, http://localhost:5173")
    json_settings = Settings(_env_file=None, CORS_ORIGINS='["http://localhost:8080", "null"]')

    assert comma_settings.CORS_ORIGINS == ["http://localhost:3000", "http://localhost:5173"]
    assert json_settings.CORS_ORIGINS == ["http://localhost:8080", "null"]
