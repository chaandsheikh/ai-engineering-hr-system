# Architecture: Horilla HR + hr-assistant

Read in this order: ROOT_CAUSE_ANALYSIS.md (what is wrong today), this file (the shape),
AUTHENTICATION_FLOW.md (who may see what, and the **Option A / Option B decision**),
DATABASE_DESIGN.md (ADR-001 and blockers), API_INVENTORY.md, HORILLA_API_MAPPING.md, TEST_PLAN.md,
IMPLEMENTATION_PLAN.md. BASELINE.md holds the Git state captured before any change.

> **Approved 6 Dec 2026:** Option B (keep the lightweight Django bridge) · **assistant database on its own PostgreSQL container** (ADR-002, 6 Dec; replaces the first decision, a second database on Horilla's instance) · Horilla's Postgres holds nothing of the assistant · no salary or payroll in Phase 1 · holiday API restriction respected.

## 1. Principles (approved, not reopened)

- Horilla stays the system of record and keeps its own Django backend. hr-assistant is an independent
  FastAPI service and never replaces any Horilla function.
- HR data reaches the assistant **only through Horilla's REST API, with the signed-in user's own token**.
  No direct DB access, no service account, no copied HR records.
- The assistant owns one thing: its conversations, in its own database on its own PostgreSQL container (ADR-002).
- Smallest design that meets the brief (Ponytail skill: "the smallest change that fully solves the task";
  "No abstraction, wrapper ... nobody asked for"). No Redis, Celery, Kafka, Kubernetes or extra services.

## 2. High-level system architecture (diagram 1)

Trust boundaries are the boxes. **Approved design: Option B**: the browser talks only to Horilla; the bridge
forwards to FastAPI over the Docker network.

```mermaid
flowchart LR
    subgraph Browser["Trust zone: user's browser"]
        UI["Horilla pages<br/>+ floating AI panel (static JS)"]
    end
    subgraph HorillaZone["Trust zone: Horilla (system of record)"]
        DJ["Django web + REST API :8000<br/>sessions, JWT, permissions"]
        BR["ai_assistant bridge<br/>/ai-assistant/ask/, /history/<br/>session → 5-min JWT"]
        HDB[("horilla_db")]
    end
    subgraph AssistantZone["Trust zone: hr-assistant"]
        FA["FastAPI :8100<br/>identity, intents, tools"]
        ADB[("ai_assistant_db")]
    end
    LLM["LLM provider (Claude)<br/>Phase 2"]
    UI -- "HTML, session cookie" --> DJ
    UI -- "POST /ai-assistant/ask/ (session + CSRF)" --> BR
    BR -- "POST /v1/chat, X-Assistant-Secret + X-Horilla-Token" --> FA
    FA -- "GET /api/v1/... Bearer user JWT" --> DJ
    DJ --> HDB
    FA --> ADB
    FA -- "minimised, authorised facts only" --> LLM
```

## 3. Component architecture (diagram 2)

```mermaid
flowchart TB
    subgraph Horilla["horilla-hr (unchanged backend)"]
        T["templates/index.html<br/>+ include ai-assistant widget (UI only)"]
        S["static/ai_assistant/assistant.js, .css"]
        AUTH["/api/v1/auth/login, refresh, logout"]
        WHO["/api/v1/mobile/home/ (who am I)"]
        LEAVE["/api/v1/leave/available-leave, user-request, request"]
        EMP["/api/v1/employee/employees/&lt;id&gt;, employee-work-information"]
    end
    subgraph App["hr-assistant (FastAPI)"]
        R1["api/routes/health.py<br/>GET /health, GET /ready"]
        R2["api/routes/chat.py<br/>POST /v1/chat"]
        R3["api/routes/conversations.py<br/>GET /v1/conversations/current"]
        ID["core/identity.py<br/>CurrentUserDep: token → Horilla /mobile/home/"]
        INT["services/intent_service.py<br/>rules (Phase 1) or LLM tool choice (Phase 2)"]
        TOOLS["tools/leave.py, tools/profile.py<br/>allowlisted, read-only"]
        CL["clients/horilla.py<br/>one shared httpx.AsyncClient, timeouts"]
        PROV["providers/claude.py (Phase 2)"]
        DB["db/models.py, db/session.py<br/>SQLModel + Alembic"]
        LOG["core/logging.py<br/>JSON logs, request id, redaction"]
    end
    T --> S
    R2 --> ID --> CL
    R2 --> INT --> TOOLS --> CL
    INT -.-> PROV
    R2 --> DB
    R3 --> ID
    R3 --> DB
    CL --> WHO
    CL --> LEAVE
    CL --> EMP
    S --> AUTH
```

## 4. Request-response lifecycle (diagram 4)

"How many annual leave days do I have remaining?", Option A. The database column shows which store is touched.

```mermaid
sequenceDiagram
    autonumber
    actor M as Maya
    participant W as AI panel (JS)
    participant F as FastAPI
    participant H as Horilla API
    participant A as ai_assistant_db
    participant L as LLM (Phase 2)
    M->>W: types the question
    W->>F: POST /v1/chat {message, conversation_id?} Bearer token
    F->>H: GET /mobile/home/ (identity, cached 60 s)
    H-->>F: employee 25, role employee
    F->>A: load or create conversation WHERE horilla_employee_id = 25
    F->>F: intent = my_leave_balance (allowlist check)
    F->>H: GET /leave/available-leave/
    H-->>F: Maya's rows only
    F->>F: reduce to {Annual Leave: 12, Sick Leave: 10}
    opt Phase 2
        F->>L: question + reduced facts
        L-->>F: wording
    end
    F->>A: insert user + assistant messages
    F-->>W: {reply, conversation_id, history_saved: true}
    Note over F: log: request_id, employee 25, intent, upstream 200, ms (no text, no token)
```

**Which database at each step:** steps 3-4 Horilla's DB via its API (read); step 5 `ai_assistant_db`
(read/insert); steps 7-8 Horilla's DB via API (read); step 12 `ai_assistant_db` (insert). FastAPI never
connects to `horilla_db`.

## 5. Docker networking (diagram 9)

Development, after Stage 5. hr-assistant gets its own `compose.yaml` that joins Horilla's network as
**external**, so no Horilla file changes.

```mermaid
flowchart LR
    subgraph Host["Windows host"]
        BR["Browser<br/>localhost:8000 / localhost:8100"]
    end
    subgraph Net["Docker network horilla-hr_default (created by Horilla's compose)"]
        WEB["web (gunicorn) :8000"]
        SCH["scheduler"]
        DBC[("db: Horilla's PostgreSQL :5432<br/>not published")]
        RED["redis"]
        AST["hr-assistant :8100<br/>(own compose, external network)"]
    end
    subgraph Own["Docker network assistant (internal, hr-assistant only)"]
        ADB[("assistant-db: PostgreSQL :5432<br/>not published")]
    end
    BR -- "8000:8000" --> WEB
    WEB -- "bridge: http://hr-assistant:8100" --> AST
    AST -- "http://web:8000 + Host: localhost:8000" --> WEB
    AST -- "ai_assistant role" --> ADB
    WEB --> DBC
    WEB --> RED
    SCH --> DBC
```

`Host: localhost:8000` is needed because Horilla's `ALLOWED_HOSTS` does not include `web`
(measured: 400 without, 200 with). The alternative is adding `web` to Horilla's `ALLOWED_HOSTS`
environment variable, which is a Horilla configuration change.

## 6. Failure isolation (diagram 10)

```mermaid
flowchart TB
    subgraph S1["hr-assistant stopped"]
        a1["Horilla pages, login, leave: work"] --> a2["AI panel: 'assistant unavailable'"]
    end
    subgraph S2["ai_assistant_db down / pool full"]
        b1["Horilla: works"] --> b2["chat answers, history_saved false; history 503"]
    end
    subgraph S3["LLM provider down (Phase 2)"]
        c1["Horilla: works"] --> c2["rule answers still work; free questions 503 'try later'"]
    end
    subgraph S4["Horilla down"]
        d1["identity check fails"] --> d2["assistant 503 'HR system unavailable'"]
    end
    subgraph S5["Horilla's PostgreSQL down"]
        e1["Horilla: down"] --> e2["assistant: 503 (no identity); its own data intact"]
    end
```

Two PostgreSQL servers (ADR-002): S2 leaves Horilla untouched, S5 leaves the assistant's data untouched.
Resource guards keep the assistant from starving Horilla: role `CONNECTION LIMIT 10`, pool max 5,
`statement_timeout 5s`, httpx timeouts (connect 3 s, read 10 s), `max_body_size` on the app, and Horilla's
own API throttle (600 requests/min per user).

## 7. Configuration and secrets

| Variable | Where | Secret? |
|---|---|---|
| `HORILLA_BASE_URL` (`http://web:8000`), `HORILLA_HOST_HEADER` (`localhost:8000`) | `hr-assistant/.env` | no |
| `ASSISTANT_DATABASE_URL` | `hr-assistant/.env` | yes |
| `ALLOWED_ORIGINS` (`http://localhost:8000`), Option A only | `hr-assistant/.env` | no |
| `ASSISTANT_SHARED_SECRET`, Option B only | `hr-assistant/.env` **and** a gitignored `horilla-hr/.env` | yes |
| `ANTHROPIC_API_KEY`, `CLAUDE_MODEL` | `hr-assistant/.env` | key: yes |

`.env` files are gitignored in both projects, typed by hand, and never printed. `pydantic.SecretStr`
keeps secrets out of logs and reprs (tested in `tests/test_config.py`).

## 8. What deliberately does not exist

No API gateway, no message queue, no cache server (the 60-second identity cache is a dict in process memory,
fine for one container; `shortcut: per-process cache, move to Redis only if hr-assistant runs more than one replica`),
no copy of employee data, no admin UI for the assistant, no write operations to Horilla.
