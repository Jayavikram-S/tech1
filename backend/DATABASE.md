# NEXUS AI Control Tower — Database Design & Setup

## Overview

The persistence layer uses **PostgreSQL**, **SQLAlchemy 2.0**, and **Alembic** migrations.
All 14 normalized tables use `UUID` primary keys, `TIMESTAMP WITH TIME ZONE` (`created_at`, `updated_at`) audit timestamps, foreign keys with explicit `ON DELETE` behaviors, and indexes on frequently queried columns.

## Normalized Schema (14 Tables)

| # | Table | Model | Key Purpose |
|---|-------|-------|-------------|
| 1 | `users` | `User` | Operators, delivery leads, and reviewers (stores `hashed_password` only) |
| 2 | `agents` | `Agent` | Registered AI agents (`mock`, `langchain`, `autogen`, `crewai`) |
| 3 | `agent_capabilities` | `AgentCapability` | Normalized capability descriptors and I/O schemas per agent |
| 4 | `workflows` | `Workflow` | Orchestrated multi-agent workflows per client project |
| 5 | `workflow_stages` | `WorkflowStage` | Ordered SDLC pipeline stages mapped to agents |
| 6 | `tasks` | `Task` | Dispatched agent tasks, payloads, priorities, and retry counts |
| 7 | `agent_execution_history` | `AgentExecutionHistory` | Per-attempt execution audit trail and timing |
| 8 | `logs` | `Log` | Centralized structured log records |
| 9 | `agent_events` | `AgentEvent` | Real-time lifecycle events for timeline & WebSocket streaming |
| 10 | `failure_records` | `FailureRecord` | Detected failures, root causes, impacted agents, recovery steps |
| 11 | `agent_dependencies` | `AgentDependency` | Directed DAG dependency edges (`source_agent_id -> target_agent_id`) |
| 12 | `cost_records` | `CostRecord` | Token usage and `NUMERIC(12, 6)` USD cost attribution |
| 13 | `human_approval_requests` | `HumanApprovalRequest` | Human-in-the-loop approval gates and reviewer decisions |
| 14 | `notifications` | `Notification` | Operator alerts for failures, approvals, and system events |

## Configuration

Set `DATABASE_URL` in `backend/.env` (never hardcode credentials in code or `alembic.ini`):

```env
DATABASE_URL="postgresql+psycopg2://postgres:YOUR_PASSWORD@localhost:5432/nexus_control_tower"
```

Optional pool settings in `.env`:
- `DB_ECHO=false`
- `DB_POOL_SIZE=10`
- `DB_MAX_OVERFLOW=20`
- `DB_CONNECT_TIMEOUT=3`

## Running Migrations with Alembic

Ensure PostgreSQL is running and the target database (`nexus_control_tower`) exists, then run from `backend/`:

```bash
# Apply all migrations
python -m alembic upgrade head

# Inspect generated PostgreSQL DDL without connecting
python -m alembic upgrade head --sql

# Create a new migration after model changes
python -m alembic revision --autogenerate -m "describe_change"

# Roll back one revision
python -m alembic downgrade -1
```

## Connectivity & Readiness Check

- `app.core.database.validate_database_connection()` executes a lightweight `SELECT 1` probe and masks credentials in log output.
- `GET /api/v1/health/ready` reports `200 ready` when the database is reachable and `503 degraded` when unavailable.
