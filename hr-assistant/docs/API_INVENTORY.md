# hr-assistant endpoint inventory

> **Approved 6 Dec 2026:** Option B (keep the lightweight Django bridge) · **assistant database on its own PostgreSQL container** (ADR-002, 6 Dec; replaces the first decision, a second database on Horilla's instance) · Horilla's Postgres holds nothing of the assistant · no salary or payroll in Phase 1 · holiday API restriction respected.

Every FastAPI route that exists today, plus the only ones the integration needs. Inspected from
`app/main.py` and `app/api/routes/` on 5 Dec 2026. "Auth" below assumes **Option A**; under
**Option B** the chat route additionally requires `X-Assistant-Secret` and reads the user token from
`X-Horilla-Token` instead of `Authorization` (AUTHENTICATION_FLOW.md §3).

## Summary

| Method | Path | Status | Group |
|---|---|---|---|
| GET | `/health` | Existing, works | Health |
| GET | `/ready` | **Dropped** (Ponytail: no consumer; `/health` + controlled 503s cover the tests) | Health |
| POST | `/v1/chat` | **Implemented 6 Dec** (was broken, RC-1); adds `route`, `tools_used` (Phase 2) | Chat |
| POST | `/v1/voice` | **Implemented 6 Dec** (Phase 1 voice): raw WebM/Ogg/MP4 body, <= 1 MB, <= 30 s; returns `outcome`, `transcript` + chat fields. See VOICE_AND_CLAUDE.md | Voice |
| GET | `/v1/conversations/current` | **Implemented 6 Dec** (reached through bridge `GET /ai-assistant/history/`) | Conversations |
| * | `/v1/policies...` | **Implemented 9 Dec** (Phase 3): publish and manage policy documents. See RAG.md, section 2 | Policies |
| GET | `/docs`, `/openapi.json` | Existing (FastAPI default) | Diagnostics, see note |

Considered and **not** proposed (no current responsibility): `/v1/me` (the widget already has the
login response under Option A; Option B never shows identity), `/v1/feedback` (no feedback feature yet),
`/v1/conversations` list and `DELETE` (one running conversation per user is the Phase 1 scope),
any endpoint that proxies Horilla data to the browser (Horilla already serves its own UI).

## Details

### GET /health

| Attribute | Value |
|---|---|
| Status | Existing, works (`{"status":"ok"}`, verified from host and from the Horilla container) |
| Purpose | liveness: the process is up. Must not touch the DB or Horilla, so a dependency outage never restarts the container |
| Authentication / authorization | none (returns no data) |
| Request / response | none / `HealthResponse {status: "ok"}` |
| Horilla dependency / assistant DB | none / none |
| Errors | none expected |
| Tests | `tests/test_health.py::test_health_is_ok` (exists, passes) |
| Source | `app/api/routes/health.py:health` |

### GET /ready (proposed)

| Attribute | Value |
|---|---|
| Purpose | readiness for Compose healthcheck and the Stage 10 failure tests: reports each dependency |
| Authentication | none; response holds only `ok`/`down` flags, no details |
| Response | `{"status": "ok" \| "degraded", "horilla": "ok" \| "down", "database": "ok" \| "down" \| "behind"}`; HTTP 200 if Horilla is ok (chat can work), 503 otherwise |
| Horilla dependency | `GET /health/` on Horilla (no token) |
| Assistant DB | `SELECT 1` and the Alembic revision check, 2 s timeout |
| Tests | T-UNIT-20, T-RES-02/03 |
| Source | `app/api/routes/health.py:ready` (new) |

### POST /v1/chat

| Attribute | Value |
|---|---|
| Status | Existing, broken (RC-1) |
| Purpose | answer one HR question for the signed-in user |
| Authentication | `Authorization: Bearer <Horilla access JWT>` (Option A) or secret + `X-Horilla-Token` (Option B); validated via Horilla `GET /api/v1/mobile/home/` |
| Authorization | per intent: only allowlisted, read-only Horilla calls with the user's token; Horilla enforces object-level permissions |
| Request schema | `ChatRequest {message: str (1-2000)}`, `extra="forbid"` (an `employee_id` or `role` field gives 422). Messages go to the user's latest conversation, so no conversation id is accepted from clients |
| Response schema | `ChatResponse {reply: str, intent: str, conversation_id: UUID \| None, history_saved: bool}` |
| Horilla dependency | `/mobile/home/` always; then per intent (HORILLA_API_MAPPING.md) |
| Assistant DB | read/create the user's conversation; insert two messages. DB failure → still answers, `history_saved=false` |
| Errors | 401 missing/wrong secret, missing/invalid/expired token; 413 body over 16 KiB; 422 schema; 503 Horilla unreachable, timed out or unreadable. Permission refusals are 200 with a refusal sentence. Error bodies are `{"detail": "<plain sentence>"}`, never upstream text |
| Tests | existing: `test_chat.py` (3 tests, secret checks). Planned: T-UNIT-01..19, T-SEC-01..10, T-INT-03..09 |
| Source | `app/api/routes/chat.py:chat` → `app/services/assistant.py:answer` → `app/tools/hr.py` → `app/clients/horilla.py` |

### GET /v1/conversations/current (proposed)

| Attribute | Value |
|---|---|
| Purpose | let the panel show the user's own recent messages after a page reload (E2E rows "Retrieve own conversation history") |
| Authentication | same as chat |
| Authorization | `WHERE horilla_employee_id = <verified id>`; there is no id parameter, so another user's conversation cannot be requested at all |
| Request / response | none / `{conversation_id: UUID \| None, messages: [{role, content, created_at}]}` (last 50) |
| Horilla dependency | `/mobile/home/` only |
| Assistant DB | read |
| Errors | 401; 503 if the DB is down |
| Tests | T-DB-07, T-SEC-05, T-E2E-07/08 |
| Source | `app/api/routes/conversations.py` (new) |
| Option B note | needs one more bridge route (`/ai-assistant/history/`), more backend code |

### GET /docs and /openapi.json

FastAPI's defaults. Useful in development; in production set `docs_url=None, openapi_url=None` through a
setting so the schema is not public. Not counted as a feature endpoint.

## Router layout

Matches the existing scaffold and the FastAPI skill ("Apply shared dependencies at the router level via
`dependencies=[Depends(...)]`", `Annotated` dependency aliases such as `CurrentUserDep`):

```text
app/api/routes/health.py         /health, /ready              no auth
app/api/routes/chat.py           /v1/chat                     router dependency: CurrentUserDep
app/api/routes/conversations.py  /v1/conversations/current    router dependency: CurrentUserDep
```
