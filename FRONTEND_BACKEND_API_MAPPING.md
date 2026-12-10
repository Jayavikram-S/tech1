# NEXUS AI Control Tower — Frontend / Backend API Mapping

This document aligns the existing frontend dashboard ([tower.html](tower.html)) with the FastAPI backend ([backend/app/](backend/app/)) and PostgreSQL database models ([backend/app/models/](backend/app/models/)).

---

## 1. API & Transport Foundation

- **REST Base Prefix:** `/api/v1` (configured via `API_V1_PREFIX` in [config.py](backend/app/core/config.py))
- **WebSocket Base Prefix:** `/api/v1/ws` (configured via `WS_V1_PREFIX` in [config.py](backend/app/core/config.py))
- **Frontend Client Foundation:** `window.nexusApi` in [tower.html](tower.html) resolves the API/WebSocket base URL from `<meta name="nexus-api-base">`, `window.NEXUS_API_BASE`, `?apiBase=`, `localStorage.nexus_api_base`, or local dev fallback (`http://127.0.0.1:8000/api/v1`).
- **CORS:** Configured in [main.py](backend/app/main.py) for local dev ports (`3000`, `5173`, `5500`, `8000`, `8080` on `localhost` and `127.0.0.1`), `null` (`file://` opening of `tower.html`), and `expose_headers=["X-Request-ID"]`.

### Standardized Error Envelope (`ErrorResponse`)

All `4xx`/`5xx` HTTP errors from [exceptions.py](backend/app/core/exceptions.py) and [common.py](backend/app/schemas/common.py) follow:

```json
{
  "request_id": "b4d7c12a8e414b88",
  "timestamp": "2026-12-10T06:45:00Z",
  "path": "/api/v1/agents/unknown",
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "Agent 'unknown' was not found.",
    "details": null
  }
}
```

### Currently Implemented Discovery & Health Endpoints (Phase 1–2)

| Endpoint | Method | Purpose | Status |
|---|---|---|---|
| `/` | `GET` | Service metadata, `api_v1_prefix`, `ws_v1_prefix`, `docs_url`, `health_url` | Implemented |
| `/api/v1/health` | `GET` | Liveness check consumed by `window.nexusApi.checkBackendHealth()` | Implemented |
| `/api/v1/health/ready` | `GET` | Readiness check verifying API + PostgreSQL (`SELECT 1`) | Implemented |
| `/health` | `GET` | Container probe alias to `/api/v1/health` | Implemented |

---

## 2. Feature-by-Feature Frontend / Backend Mapping

### 1. Dashboard — Overview Statistics

- **Frontend Component:**
  - Header project selector (`#project-selector`, `switchProject(val)`)
  - 4 KPI Cards (`#kpi-projects`, `#kpi-workflows`, `#kpi-agents`, `#kpi-failures`)
  - Sidebar notification/approval badges (`#sidebar-approval-badge`, Failure Analysis badge)
- **Required Backend Endpoints:**
  - `GET /api/v1/dashboard/overview` (optionally scoped by `?project_key=fintech`)
  - `GET /api/v1/projects` (list client projects for `#project-selector`)
- **HTTP Method:** `GET`
- **Request Format:**
  - Headers: `Authorization: Bearer <jwt>`, `Accept: application/json`
  - Query params: `project_key?: string` (`fintech | erp | medsync | retail`)
- **Response Format:**
  ```json
  {
    "project_key": "fintech",
    "project_name": "FinTech Core Migration",
    "kpis": {
      "total_client_projects": 12,
      "active_workflows": 28,
      "total_ai_agents": 10,
      "active_failures": 1,
      "pending_approvals": 3
    },
    "failure_summary": {
      "severity_label": "P1 Alert",
      "primary_agent": "Coding Agent",
      "downstream_impacted_count": 4
    }
  }
  ```
- **Real-Time Update Requirements:**
  - WebSocket channel `WS /api/v1/ws/dashboard` (or `?project_key=...`) pushing `dashboard.kpi_updated` when workflow, agent, failure, or approval counts change.
- **Database Entities Involved:**
  - `workflows` (`Workflow`)
  - `agents` (`Agent`)
  - `failure_records` (`FailureRecord`)
  - `human_approval_requests` (`HumanApprovalRequest`)
  - `notifications` (`Notification`)

---

### 2. Agent Monitoring — Agent Status and Execution

- **Frontend Component:**
  - `#agents-grid` (10 SDLC agent cards: Requirement Analysis, Project Planning, Architecture Design, UI/UX Design, Coding, Code Review, Testing, Security, Deployment, Monitoring)
  - Header search bar (`input[type="search"]`)
  - Sidebar link `a[href="#agent-monitoring"]`
- **Required Backend Endpoints:**
  - `GET /api/v1/agents` (list registered agents with current status, framework, capabilities, active stage progress, and latest duration)
  - `POST /api/v1/agents` (register a new mock or framework agent)
  - `GET /api/v1/agents/{agent_id}` (agent details, capabilities, and recent executions)
  - `POST /api/v1/agents/{agent_id}/execute` (trigger simulated or framework task execution)
  - `POST /api/v1/agents/{agent_id}/control` (`pause`, `resume`, `retry`, `stop`)
- **HTTP Method:** `GET`, `POST`
- **Request Format:**
  - `GET /api/v1/agents?project_key=fintech&status=&framework=&q=`
  - `POST /api/v1/agents/{agent_id}/control`:
    ```json
    {
      "action": "retry",
      "reason": "Re-run after webhook HMAC configuration fix"
    }
    ```
- **Response Format (`GET /api/v1/agents`):**
  ```json
  {
    "items": [
      {
        "id": "uuid",
        "slug": "coding-agent",
        "name": "Coding",
        "framework": "mock",
        "role": "coding",
        "status": "failed",
        "progress_percent": 64,
        "status_summary": "API Integration Failed",
        "duration_seconds": 252,
        "last_heartbeat_at": "2026-12-10T06:40:00Z",
        "capabilities": ["code_generation", "patch_application"]
      }
    ],
    "total": 10
  }
  ```
- **Real-Time Update Requirements:**
  - WebSocket channel `WS /api/v1/ws/dashboard` emitting `agent.status_changed`, `agent.progress`, and `agent.heartbeat` so progress bars (`.agent-bar`) and status badges update live.
- **Database Entities Involved:**
  - `agents` (`Agent`)
  - `agent_capabilities` (`AgentCapability`)
  - `workflow_stages` (`WorkflowStage`)
  - `tasks` (`Task`)
  - `agent_execution_history` (`AgentExecutionHistory`)

---

### 3. Workflow Visualization — Workflow Stages and Progress

- **Frontend Component:**
  - Section 2 (`Live SDLC Workflow Pipeline` 10-node connected graph + `#workflow-subtitle`)
  - `View Full Workflow` button and `#workflow-modal`
  - Sidebar link `a[href="#workflow-visualization"]`
- **Required Backend Endpoints:**
  - `GET /api/v1/workflows` (filterable by `project_key`, `status`)
  - `POST /api/v1/workflows` (create/start a workflow)
  - `GET /api/v1/workflows/{workflow_id}` (detailed stages, DAG edges, and summary)
  - `POST /api/v1/workflows/{workflow_id}/run` (execute orchestrated DAG workflow)
- **HTTP Method:** `GET`, `POST`
- **Request Format:**
  - `GET /api/v1/workflows?project_key=fintech`
  - `POST /api/v1/workflows`:
    ```json
    {
      "project_key": "fintech",
      "project_name": "FinTech Core Migration",
      "name": "Release v3 Pipeline",
      "stage_agent_slugs": ["requirement-analysis", "project-planning", "architecture-design"]
    }
    ```
- **Response Format (`GET /api/v1/workflows/{workflow_id}`):**
  ```json
  {
    "id": "uuid",
    "project_key": "fintech",
    "project_name": "FinTech Core Migration",
    "name": "End-to-end 10-agent orchestration",
    "status": "paused",
    "progress_percent": 48,
    "stages": [
      {
        "id": "uuid",
        "stage_key": "requirement",
        "name": "Requirement",
        "stage_order": 1,
        "status": "completed",
        "progress_percent": 100,
        "agent_id": "uuid"
      }
    ],
    "edges": [
      {
        "source_agent_id": "uuid",
        "target_agent_id": "uuid",
        "dependency_type": "hard"
      }
    ]
  }
  ```
- **Real-Time Update Requirements:**
  - WebSocket events `workflow.stage_updated` and `workflow.status_changed` to animate pipeline nodes and connector lines without full page reload.
- **Database Entities Involved:**
  - `workflows` (`Workflow`)
  - `workflow_stages` (`WorkflowStage`)
  - `tasks` (`Task`)
  - `agent_dependencies` (`AgentDependency`)

---

### 4. Logs & Activity — Centralized Logs

- **Frontend Component:**
  - Section 5 Left (`Recent Activities` live stream `<ol>`)
  - Header search bar (`Search agents, traces...`)
  - Sidebar link `a[href="#logs-activity"]`
- **Required Backend Endpoints:**
  - `GET /api/v1/logs` (paginated, filterable centralized logs)
  - `GET /api/v1/events` (chronological agent lifecycle events for the `Recent Activities` timeline)
- **HTTP Method:** `GET`
- **Request Format:**
  - Query params: `workflow_id?`, `agent_id?`, `level?` (`DEBUG|INFO|WARNING|ERROR|CRITICAL`), `q?`, `limit=50`, `offset=0`
- **Response Format:**
  ```json
  {
    "items": [
      {
        "id": "uuid",
        "timestamp": "2026-12-10T06:25:00Z",
        "level": "ERROR",
        "source": "coding-agent",
        "event_type": "agent.failed",
        "message": "Coding Agent encountered an error",
        "workflow_id": "uuid",
        "agent_id": "uuid",
        "context_data": {"http_status": 401}
      }
    ],
    "total": 124
  }
  ```
- **Real-Time Update Requirements:**
  - WebSocket channel `WS /api/v1/ws/logs` (or `WS /api/v1/ws/dashboard`) streaming `log.appended` and `agent.event` records in real time.
- **Database Entities Involved:**
  - `logs` (`Log`)
  - `agent_events` (`AgentEvent`)
  - `agent_execution_history` (`AgentExecutionHistory`)

---

### 5. Failure Analysis — Errors and Dependency Failures

- **Frontend Component:**
  - Section 4 Left (`Failure & Cross-Agent Impact` card)
  - `View Failure Details` modal (`#failure-modal` stack trace)
  - Section 4 Right (`AI Recovery Recommendation` panel)
  - Sidebar link `a[href="#failure-analysis"]`
- **Required Backend Endpoints:**
  - `GET /api/v1/failures` (active & historical failures)
  - `GET /api/v1/failures/{failure_id}` (full stack trace, root cause, recovery steps, and NetworkX-computed downstream impact graph)
  - `POST /api/v1/failures/{failure_id}/resolve` (mark resolved after recovery)
  - `GET /api/v1/dependencies/impact/{agent_id}` (downstream impact traversal)
- **HTTP Method:** `GET`, `POST`
- **Request Format:**
  - `GET /api/v1/failures?workflow_id=&is_resolved=false`
  - `POST /api/v1/failures/{failure_id}/resolve`:
    ```json
    {
      "resolution_notes": "Patched Stripe HMAC verifier and verified retry"
    }
    ```
- **Response Format:**
  ```json
  {
    "id": "uuid",
    "workflow_id": "uuid",
    "agent_id": "uuid",
    "agent_name": "Coding Agent",
    "severity": "high",
    "error_code": "HTTP_401",
    "error_message": "Error: Stripe v3 webhook signature verification failed (HTTP 401)",
    "stack_trace": "POST /v3/webhooks/stripe -> 401 Unauthorized\nReason: Webhook HMAC-SHA256 header mismatch",
    "root_cause": "Webhook HMAC secret mismatch in generated signature verifier",
    "impacted_agents": [
      {"agent_id": "uuid", "name": "Code Review", "impact": "direct", "status": "blocked"},
      {"agent_id": "uuid", "name": "Testing", "impact": "indirect", "status": "blocked"},
      {"agent_id": "uuid", "name": "Security", "impact": "indirect", "status": "waiting_for_code"},
      {"agent_id": "uuid", "name": "Deployment", "impact": "indirect", "status": "blocked"}
    ],
    "recovery_steps": [
      "Inspect API integration error",
      "Correct generated code",
      "Retry Coding Agent",
      "Validate the output",
      "Resume dependent agents after successful completion"
    ],
    "is_resolved": false
  }
  ```
- **Real-Time Update Requirements:**
  - WebSocket events `failure.detected` and `failure.resolved` updating the failure card, downstream impact pills, and sidebar failure badge count.
- **Database Entities Involved:**
  - `failure_records` (`FailureRecord`)
  - `agent_dependencies` (`AgentDependency`)
  - `agents` (`Agent`)
  - `agent_execution_history` (`AgentExecutionHistory`)

---

### 6. Cost Monitoring — Token Usage and Execution Costs

- **Frontend Component:**
  - Sidebar link `a[href="#cost-monitoring"]`
  - AI Assistant cost query (`Which agent has the highest AI cost?`)
- **Required Backend Endpoints:**
  - `GET /api/v1/costs/summary` (aggregated 24h / workflow / project spend + highest-cost agent breakdown)
  - `GET /api/v1/costs/records` (detailed per-execution token and USD records)
- **HTTP Method:** `GET`
- **Request Format:**
  - Query params: `project_key?`, `workflow_id?`, `window=24h` (`24h | 7d | 30d | all`)
- **Response Format:**
  ```json
  {
    "window": "24h",
    "total_cost_usd": "1084.000000",
    "total_tokens": 18420000,
    "highest_cost_agent": {
      "agent_id": "uuid",
      "name": "Coding Agent",
      "cost_usd": "412.000000",
      "share_percent": 38.0
    },
    "by_agent": [
      {
        "agent_id": "uuid",
        "agent_name": "Coding Agent",
        "model_name": "simulated-gpt",
        "prompt_tokens": 4200000,
        "completion_tokens": 2800000,
        "total_tokens": 7000000,
        "cost_usd": "412.000000",
        "share_percent": 38.0
      }
    ]
  }
  ```
- **Real-Time Update Requirements:**
  - WebSocket event `cost.recorded` emitted after each agent execution completes.
- **Database Entities Involved:**
  - `cost_records` (`CostRecord`)
  - `agents` (`Agent`)
  - `workflows` (`Workflow`)
  - `tasks` (`Task`)

---

### 7. Human Control — Approval and Agent Control

- **Frontend Component:**
  - Section 5 Right (`Pending Human Approvals` cards + `#sidebar-approval-badge`)
  - `AI Recovery Recommendation` `Request Approval` button
  - `#approval-modal` (`openApprovalModal(title, agent)`)
  - Sidebar link `a[href="#human-control"]`
- **Required Backend Endpoints:**
  - `GET /api/v1/approvals` (list pending/decided human approval gates)
  - `POST /api/v1/approvals` (request human-in-the-loop approval)
  - `POST /api/v1/approvals/{approval_id}/decision` (approve or reject with reviewer notes, triggering downstream resume or retry)
- **HTTP Method:** `GET`, `POST`
- **Request Format (`POST /api/v1/approvals/{approval_id}/decision`):**
  ```json
  {
    "decision": "approved",
    "decision_notes": "Confirmed Stripe webhook secret rotation; proceed with retry."
  }
  ```
- **Response Format:**
  ```json
  {
    "id": "uuid",
    "workflow_id": "uuid",
    "agent_id": "uuid",
    "title": "Coding Agent retry request",
    "description": "Apply Stripe webhook HMAC patch and re-run build.",
    "action_type": "retry_agent",
    "status": "approved",
    "reviewed_by_id": "uuid",
    "decision_notes": "Confirmed Stripe webhook secret rotation; proceed with retry.",
    "decided_at": "2026-12-10T06:46:00Z"
  }
  ```
- **Real-Time Update Requirements:**
  - WebSocket events `approval.requested` and `approval.decided` synchronizing pending counts (`#sidebar-approval-badge`) and card state across connected operators.
- **Database Entities Involved:**
  - `human_approval_requests` (`HumanApprovalRequest`)
  - `users` (`User`)
  - `workflows` (`Workflow`)
  - `agents` (`Agent`)
  - `tasks` (`Task`)
  - `notifications` (`Notification`)

---

### 8. Settings — Application Configuration

- **Frontend Component:**
  - Sidebar link `a[href="#settings"]`
  - Theme toggle (`toggleTheme()`)
  - Sidebar footer status (`Demo Mode Active / FastAPI Ready`)
- **Required Backend Endpoints:**
  - `GET /api/v1/settings` (non-secret runtime info: active environment, demo/mock mode flag, supported agent frameworks, API/WS metadata)
  - `GET /api/v1/auth/me` (current authenticated user profile matching header `Alex Kim / Delivery Lead`)
- **HTTP Method:** `GET`
- **Request Format:**
  - Headers: `Authorization: Bearer <jwt>`
- **Response Format (`GET /api/v1/settings`):**
  ```json
  {
    "service": "NEXUS AI Control Tower",
    "version": "0.1.0",
    "environment": "development",
    "demo_mode": true,
    "supported_frameworks": ["mock", "langchain", "autogen", "crewai"],
    "human_approval_enforced": true
  }
  ```
- **Real-Time Update Requirements:**
  - Static/on-demand fetch; health/connectivity status polled or updated via WebSocket connection state.
- **Database Entities Involved:**
  - `users` (`User`) for authenticated user identity & role; runtime settings come from `app.core.config.Settings` (environment variables, never stored secrets).

---

### Supporting Frontend Features (Header Notifications & NEXUS AI Assistant)

- **Notifications Bell (`button[aria-label="Notifications"]`):**
  - `GET /api/v1/notifications?unread_only=true` & `PATCH /api/v1/notifications/{id}/read`
  - WebSocket event: `notification.created`
  - Entities: `notifications` (`Notification`), `users` (`User`)
- **NEXUS AI Assistant (`#ai-chat-panel`, `askAiQuestion(q)`):**
  - `POST /api/v1/ai/query` with `{ "project_key": "fintech", "question": "..." }`
  - Aggregates live database telemetry from `workflows`, `agents`, `failure_records`, and `cost_records` (or mock assistant in early phases).

---

## 3. Integration Delivery Status (Phases 3–10)

| Phase | Scope | Integration Deliverable | Status |
|---|---|---|---|
| **Phase 3** | Mock Agents & Adapter Contract | Standardized `AgentTaskRequest`/`AgentExecutionState`, `BaseAgentAdapter`, and 3 mock agents (`Requirement Analysis`, `Project Planning`, `Architecture Design`) | Implemented |
| **Phase 4** | Agent Registry API | 10 REST endpoints under `/api/v1/agents/*` backed by SQLAlchemy + mock adapters | Implemented |
| **Phase 5** | Workflow & Dependency DAG Engine | NetworkX DAG validation/topological execution, `/api/v1/workflows/*` & `/api/v1/dependencies` endpoints | Implemented |
| **Phase 6** | Monitoring, Logs & WebSockets | Centralized logs/events (`/api/v1/logs`, `/api/v1/events`), heartbeat monitoring (`/api/v1/monitoring/*`), `WS /api/v1/ws/dashboard`, `WS /api/v1/ws/logs` | Implemented |
| **Phase 7** | Failure Detection & Impact Analysis | Downstream NetworkX impact analysis, `/api/v1/failures/*` and `/api/v1/workflows/{id}/dependency-graph` | Implemented |
| **Phase 8** | Cost Monitoring & Analytics | `/api/v1/costs/*` and `/api/v1/analytics/overview` with simulated vs reported pricing provenance | Implemented |
| **Phase 9** | Auth, RBAC & Human Control | JWT auth (`/api/v1/auth/*`), RBAC, `/api/v1/control/*`, `/api/v1/approvals/*`, `/api/v1/notifications/*`, `/api/v1/audit-logs` | Implemented |
| **Phase 10** | Full Dashboard Integration, Security & Docker | `/api/v1/projects`, `/api/v1/dashboard/overview`, `/api/v1/settings`, `/api/v1/ai/query`, rate limiting, security headers, live hydration in `tower.html`, `backend/Dockerfile`, `docker-compose.yml` | Implemented |
