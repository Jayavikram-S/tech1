# NEXUS AI Control Tower — Deployment, Migrations & Operations Guide

## 1. Environment Variables

Configure all secrets and infrastructure URLs via environment variables (or `backend/.env`, copied from [backend/.env.example](.env.example)). Never commit `.env` files or production secrets.

| Variable | Description | Example / Default |
|---|---|---|
| `ENVIRONMENT` | Runtime mode (`development`, `staging`, `production`) | `production` |
| `DEBUG` | Must be `false` in production (enforced at startup) | `false` |
| `DATABASE_URL` | PostgreSQL SQLAlchemy connection URL | `postgresql+psycopg2://postgres:<pw>@postgres:5432/nexus_control_tower` |
| `JWT_SECRET_KEY` | Signing secret for JWT tokens (startup refuses placeholder/weak values in `production`) | `<32+-char-random-secret>` |
| `JWT_ALGORITHM` | JWT signing algorithm | `HS256` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | JWT expiration window | `30` |
| `CORS_ORIGINS` | Allowed frontend origins (explicit origins only in production; wildcard `*` is rejected in `production`) | `http://localhost:8080,http://127.0.0.1:8080` |
| `SEED_DEMO_DATA` | Seed idempotent SDLC project data (`fintech`, `erp`, `medsync`, `retail`) when DB is empty | `false` (prod) / `true` (demo) |
| `RATE_LIMIT_ENABLED` | Enable sliding-window API rate limiter middleware | `true` |
| `RATE_LIMIT_REQUESTS_PER_MINUTE` | General API requests per client IP per minute | `240` |
| `RATE_LIMIT_AUTH_REQUESTS_PER_MINUTE` | Auth endpoint requests (`/api/v1/auth/*`) per client IP per minute | `30` |
| `LOG_FORMAT` | Structured logger output (`json` recommended for production, `text` for local dev) | `json` |

---

## 2. Database Migrations (PostgreSQL + Alembic)

All schema changes are managed in `backend/alembic/versions/`:

1. Verify `DATABASE_URL` points to your PostgreSQL instance.
2. Apply all migrations up to `head`:
   ```bash
   cd backend
   alembic upgrade head
   ```
3. Inspect current migration revision:
   ```bash
   alembic current
   ```
4. Preview SQL for PostgreSQL without modifying a database:
   ```bash
   alembic -x db_url=postgresql+psycopg2://postgres:secret@localhost:5432/nexus_control_tower upgrade head --sql
   ```

---

## 3. Docker Compose Deployment (PostgreSQL + Backend + Frontend)

From the repository root:

1. Provide required secrets via environment variables or a root `.env` file:
   ```bash
   export POSTGRES_PASSWORD="<strong-postgres-password>"
   export JWT_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
   ```
2. Start PostgreSQL, run Alembic migrations + FastAPI backend, and serve `tower.html` via Nginx:
   ```bash
   docker compose up --build -d
   ```
3. Verify services:
   - Frontend dashboard: `http://localhost:8080`
   - Backend Swagger UI: `http://localhost:8000/docs`
   - Backend readiness probe: `http://localhost:8000/health/ready`

---

## 4. Production Startup Instructions (Bare Metal / VM)

1. Set production environment variables (`ENVIRONMENT=production`, `DEBUG=false`, strong `JWT_SECRET_KEY`, explicit `CORS_ORIGINS`, PostgreSQL `DATABASE_URL`).
   - `Settings.validate_production_security()` runs during FastAPI lifespan startup and rejects `DEBUG=true`, default `JWT_SECRET_KEY`, or wildcard `CORS_ORIGINS=*` in `production`.
2. Run database migrations:
   ```bash
   cd backend
   alembic upgrade head
   ```
3. Start Uvicorn (or Gunicorn with Uvicorn workers behind a TLS reverse proxy):
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2
   ```

---

## 5. REST API & WebSocket Event Reference

Interactive OpenAPI schemas remain available at `/docs` and `/redoc`.

### Core REST Endpoints (`/api/v1`)
- **Health:** `GET /health`, `GET /api/v1/health`, `GET /api/v1/health/ready`
- **Auth & RBAC:** `POST /auth/register`, `POST /auth/login`, `POST /auth/token`, `GET /auth/me`
- **Dashboard & Settings:** `GET /projects`, `GET /dashboard/overview`, `GET /settings`, `POST /ai/query`
- **Agents:** `POST/GET /agents`, `GET/PATCH/DELETE /agents/{agent_id}`, `POST /agents/{agent_id}/start`, `POST /agents/{agent_id}/stop`, `GET /agents/{agent_id}/status`, `/health`, `/executions`
- **Workflows & Dependencies:** `POST/GET /workflows`, `GET /workflows/{workflow_id}`, `POST /workflows/{workflow_id}/start|pause|resume|cancel`, `GET /workflows/{workflow_id}/dependency-graph`, `GET /dependencies`
- **Monitoring & Logs:** `POST/GET /logs`, `GET /events`, `GET /monitoring/agents`, `POST /monitoring/agents/{agent_id}/heartbeat`, `POST /monitoring/heartbeats/sweep`
- **Failures & Impact:** `GET /failures`, `GET /failures/{failure_id}`, `GET /failures/{failure_id}/impact`, `POST /failures/detect`
- **Costs & Analytics:** `GET /costs`, `GET /costs/agents`, `GET /costs/workflows`, `GET /costs/summary`, `GET /analytics/overview`
- **Human Control & Approvals:** `POST /control/agents/{agent_id}/pause|resume|stop`, `POST /control/tasks/{task_id}/retry`, `POST /control/workflows/{workflow_id}/cancel`, `POST/GET /approvals`, `POST /approvals/{approval_id}/approve|reject`, `GET /notifications`, `PATCH /notifications/{id}/read`, `GET /audit-logs`

### WebSocket Streams (`/api/v1/ws`)
- `WS /api/v1/ws/dashboard`: Real-time dashboard state channel.
- `WS /api/v1/ws/logs`: Normalized centralized log stream.
- Send `"ping"` to receive `{"event_type": "pong", "channel": "<channel>"}`.
- Broadcast JSON envelope:
  ```json
  {
    "event_type": "<event_type>",
    "channel": "dashboard | logs",
    "timestamp": "2026-12-10T12:00:00+00:00",
    "data": {}
  }
  ```
- Published event types include: `agent.status_changed`, `agent.heartbeat`, `agent.disconnected`, `workflow.progress`, `workflow.status_changed`, `log.created`, `failure.detected`, `approval.requested`, `approval.decided`, `control.action_executed`, `notification.created`.
