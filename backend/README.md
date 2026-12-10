# NEXUS AI Control Tower — Backend

Centralized FastAPI backend for **NEXUS AI Control Tower**, providing multi-agent orchestration, real-time monitoring, failure analysis, cost tracking, and human-in-the-loop governance for the frontend dashboard (`../tower.html`).

## Current Implementation Status

- **Phase 1 (Completed):** Backend Architecture & Project Initialization
  - Modular Clean Architecture layout under `app/`
  - Environment-driven configuration (`pydantic-settings` + `.env` / `.env.example`)
  - Centralized structured logging (`text` and `json`) with `X-Request-ID` correlation
  - Global exception handling with a consistent JSON error schema
  - CORS middleware configured for the frontend dashboard
  - Swagger UI (`/docs`), ReDoc (`/redoc`), and OpenAPI (`/openapi.json`)
  - Health-check endpoints (`/api/v1/health`, `/api/v1/health/ready`, `/health`)
  - Automated unit and integration tests

- **Phase 2 (Completed):** Database Design & Integration
  - SQLAlchemy 2.0 engine, session management, and `SELECT 1` connectivity validation ([database.py](app/core/database.py))
  - 14 normalized ORM models with UUID primary keys, foreign keys, indexes, and UTC timestamps ([models/](app/models/))
  - Alembic migration setup ([alembic.ini](alembic.ini), [alembic/env.py](alembic/env.py)) and initial schema revision
  - Readiness endpoint (`GET /api/v1/health/ready`) wired to live database checks
  - Database setup & migration documentation ([DATABASE.md](DATABASE.md))
  - Automated migration, connectivity, constraint, and full CRUD tests ([tests/test_database_models.py](tests/test_database_models.py))

- **Phase 3 (Completed):** Mock AI Agent Simulation & Agent Integration Layer
  - Standardized communication contract (`AgentTaskRequest`, `AgentExecutionState`, `AgentHealthStatus`, `AgentRegistrationPayload`, `TokenUsage`, `AgentLogEntry`, `AgentEventMessage`) ([contract.py](app/integrations/agents/contract.py))
  - Reusable `BaseAgentAdapter` interface, `ExternalFrameworkAdapter` bridge for LangChain/AutoGen/CrewAI, and `AgentAdapterRegistry` ([base.py](app/integrations/agents/base.py), [adapters.py](app/integrations/agents/adapters.py), [registry.py](app/integrations/agents/registry.py))
  - Three isolated simulated mock agents (`RequirementAnalysisMockAgent`, `ProjectPlanningMockAgent`, `ArchitectureDesignMockAgent`) ([mock/agents.py](app/integrations/agents/mock/agents.py))
  - Decoupled core integration gateway (`AgentIntegrationGateway`) ([agent_gateway.py](app/services/agent_gateway.py))
  - Integration tests covering registration, execution, progress/logs/events, simulated failures, cooperative stop, health checks, and framework replacement ([tests/test_agent_integration.py](tests/test_agent_integration.py))

- **Phase 4 (Completed):** Agent Management API Development
  - 10 documented REST endpoints under `/api/v1/agents` ([agents.py](app/api/v1/agents.py))
  - Pydantic request/response schemas ([schemas/agent.py](app/schemas/agent.py)), repository layer ([repositories/agent_repository.py](app/repositories/agent_repository.py)), and domain service ([services/agent_service.py](app/services/agent_service.py))
  - PostgreSQL persistence for agents, capabilities, execution history, logs, events, cost records, and failures
  - Pagination, search & status/framework filtering, soft-deactivation & hard delete, and Swagger/OpenAPI docs
  - Full API integration test suite ([tests/test_agents_api.py](tests/test_agents_api.py))

- **Phase 5 (Completed):** Multi-Agent Workflow Orchestration Engine
  - NetworkX DAG dependency validation, topological parallel layers, and downstream blocked-stage detection ([dependency_manager.py](app/orchestration/dependency_manager.py))
  - Asynchronous dependency-aware parallel `TaskScheduler` ([scheduler.py](app/orchestration/scheduler.py)) and 10-stage SDLC template ([engine.py](app/orchestration/engine.py))
  - Workflow persistence, stage assignment, pause/resume/cancel, prerequisite gating, and failure rollup ([workflow_repository.py](app/repositories/workflow_repository.py), [workflow_service.py](app/services/workflow_service.py))
  - Workflow REST API endpoints under `/api/v1/workflows` ([workflows.py](app/api/v1/workflows.py)) and automated orchestration tests ([tests/test_workflows_api.py](tests/test_workflows_api.py))

- **Phase 6 (Completed):** Centralized Logging and Real-Time Agent Monitoring
  - Normalized log ingestion & querying (`POST/GET /api/v1/logs`, `GET /api/v1/events`) with agent/task/workflow correlation and time-range filters ([logs.py](app/api/v1/logs.py))
  - Batched SQL agent monitoring metrics (`GET /api/v1/monitoring/agents`, `/monitoring/agents/{agent_id}`) avoiding repeated N+1 queries ([monitoring_repository.py](app/repositories/monitoring_repository.py), [monitoring/service.py](app/monitoring/service.py))
  - Heartbeat recording and stale/disconnected agent detection (`POST /api/v1/monitoring/agents/{agent_id}/heartbeat`, `POST /api/v1/monitoring/heartbeats/sweep`) ([monitoring.py](app/api/v1/monitoring.py))
  - Channel-based WebSocket connection manager and live streams (`WS /api/v1/ws/dashboard`, `WS /api/v1/ws/logs`) ([websocket/manager.py](app/websocket/manager.py), [ws.py](app/api/v1/ws.py))
  - Automated monitoring, logging, heartbeat, and WebSocket tests ([tests/test_monitoring_and_ws.py](tests/test_monitoring_and_ws.py))

- **Phase 7 (Completed):** Failure Detection and Dependency Analysis
  - NetworkX downstream impact analysis, critical-path computation, and safe-to-continue branch identification ([dependency_analysis.py](app/orchestration/dependency_analysis.py))
  - Operational failure detection covering execution errors, task timeouts, missing heartbeats (with anti-flapping transient miss tolerance), failed stages, dependency blocks, and repeated failures ([failure_detector.py](app/monitoring/failure_detector.py))
  - Failure & dependency REST endpoints (`/api/v1/failures`, `/api/v1/failures/{failure_id}`, `/api/v1/failures/{failure_id}/impact`, `/api/v1/failures/detect`, `/api/v1/dependencies`, `/api/v1/workflows/{workflow_id}/dependency-graph`) ([failures.py](app/api/v1/failures.py), [workflows.py](app/api/v1/workflows.py))
  - Automated failure detection & dependency analysis tests ([tests/test_failures_and_dependencies.py](tests/test_failures_and_dependencies.py))

- **Phase 8 (Completed):** AI Agent Cost Monitoring and Analytics
  - `CostCalculatorService` preserving adapter-reported costs and operator-configured provider pricing without inventing third-party rates ([cost_calculator.py](app/monitoring/cost_calculator.py))
  - Alembic migration extending `cost_records` with `cost_type`, `pricing_source`, and `pricing_config` ([de8ba25cd092_add_cost_pricing_metadata.py](alembic/versions/de8ba25cd092_add_cost_pricing_metadata.py))
  - Aggregated SQL cost repository and analytics service (`simulated` vs `reported` breakdown, cost per task, duration, trends) ([cost_repository.py](app/repositories/cost_repository.py), [cost_analytics.py](app/monitoring/cost_analytics.py))
  - Cost & Analytics endpoints (`/api/v1/costs`, `/costs/agents`, `/costs/workflows`, `/costs/summary`, `/analytics/overview`) ([costs.py](app/api/v1/costs.py))
  - Automated cost & analytics tests ([tests/test_costs_and_analytics.py](tests/test_costs_and_analytics.py))

- **Phase 9 (Completed):** Human-in-the-Loop Approval and Intervention
  - `bcrypt` password hashing, JWT authentication, and RBAC dependencies (`admin`, `delivery_lead`, `operator`, `viewer`) ([security.py](app/core/security.py), [auth.py](app/api/v1/auth.py))
  - Authorized human control endpoints (pause/resume/stop agent, retry failed task, cancel workflow, audit trail) ([human_control.py](app/api/v1/human_control.py), [human_control_service.py](app/services/human_control_service.py))
  - Non-auto-approved governance gates (`/api/v1/approvals/*`), operator notifications (`/api/v1/notifications/*`), and WebSocket control/approval broadcasts
  - Automated auth, RBAC, approval, intervention, notification, and audit tests ([tests/test_human_control_and_auth.py](tests/test_human_control_and_auth.py))

- **Phase 10 (Completed):** Complete Backend Integration, QA, Security Hardening & Deployment
  - Dashboard overview, project selector, settings, and telemetry AI query endpoints ([dashboard.py](app/api/v1/dashboard.py), [seed_service.py](app/services/seed_service.py))
  - Sliding-window rate limiting, HTTP security headers, and startup production security guardrails ([rate_limit.py](app/core/rate_limit.py), [config.py](app/core/config.py))
  - Full live REST + WebSocket hydration, JWT sign-in modal, loading/empty/error states, and offline demo fallback in `../tower.html`
  - Docker packaging ([Dockerfile](Dockerfile), `../docker-compose.yml`) and operations guide ([DEPLOYMENT.md](DEPLOYMENT.md))

## Frontend Integration Notes (`../tower.html`)

The existing dashboard in `tower.html` models:
- **Client projects:** `fintech`, `erp`, `medsync`, `retail`
- **10 SDLC agents:** Requirement Analysis, Project Planning, Architecture Design, UI/UX Design, Coding, Code Review, Testing, Security, Deployment, Monitoring
- **Control Tower views:** Workflow pipeline, agent progress, failure & cross-agent impact analysis, AI recovery guidance, live activity timeline, pending human approvals, cost monitoring, and AI assistant Q&A.

## Project Structure

```text
backend/
  app/
    main.py                # FastAPI factory, middleware, lifespan, root & docs config
    core/
      config.py            # Environment settings via pydantic-settings
      logging.py           # Structured text/JSON logging + request_id context
      exceptions.py        # Domain exceptions & global HTTP error handlers
    api/
      router.py            # Versioned API router aggregator
      v1/
        health.py          # Health & readiness endpoints
    models/                # SQLAlchemy ORM models (upcoming phases)
    schemas/               # Pydantic request/response contracts
    services/              # Business logic layer (upcoming phases)
    repositories/          # Data access layer (upcoming phases)
    integrations/
      agents/              # Reusable mock & framework agent adapters (upcoming phases)
    orchestration/         # Workflow & DAG engine (upcoming phases)
    monitoring/            # Telemetry, failure & cost tracking (upcoming phases)
    websocket/             # Real-time dashboard streaming (upcoming phases)
    utils/                 # Shared helpers
  tests/
    test_health.py         # Phase 1 startup, health, CORS, config, and error tests
  .env.example
  requirements.txt
  README.md
```

## Setup & Running Locally

1. Navigate to the `backend` directory:
   ```bash
   cd backend
   ```

2. Create your `.env` from `.env.example` (if not already present):
   ```bash
   cp .env.example .env
   ```

3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

4. Start the FastAPI server:
   ```bash
   uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
   ```

5. Open interactive API docs and health endpoints:
   - Swagger UI: `http://localhost:8000/docs`
   - ReDoc: `http://localhost:8000/redoc`
   - Health Check: `http://localhost:8000/api/v1/health`

## Running Tests

```bash
cd backend
pytest -v
```
