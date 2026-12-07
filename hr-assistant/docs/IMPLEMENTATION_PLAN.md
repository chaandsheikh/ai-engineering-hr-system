# Implementation plan (Stages 5-12)

> **Approved 6 Dec 2026:** Option B (keep the lightweight Django bridge) · **assistant database on its own PostgreSQL container** (ADR-002, 6 Dec; replaces the first decision, a second database on Horilla's instance) · Horilla's Postgres holds nothing of the assistant · no salary or payroll in Phase 1 · holiday API restriction respected.

**Progress 6 Dec:** Stage 6 code, Docker files and unit tests are written (50 FastAPI unit tests and 14 bridge tests pass). **Stage 5 (database provisioning) is waiting for review of `db/bootstrap.sql`.** Integration, security, resilience and E2E stages follow after it.

## 1. Starting point (measured 5 Dec 2026)

- Repo at `4238e62`; uncommitted work by someone else recorded in BASELINE.md (bridge app, Horilla
  settings/URL/Compose changes, two FastAPI test edits, `.claude/launch.json`).
- hr-assistant: `uv run pytest` → **7 passed**; `ruff check` → clean. FastAPI 0.165.1.
- Horilla running from `D:\Py\ai-eng-hr-retail-system\horilla-hr`, seeded Northwind data.

## 2. Decisions needed before Stage 5

| # | Decision | Options | Recommendation |
|---|---|---|---|
| **1** | How the user token reaches FastAPI (AUTHENTICATION_FLOW.md §3) | **A** widget sign-in (UI only, complies with §3) · **B** keep the bridge (needs an exception to §3) | A under strict §3; B is stronger if you allow the exception |
| 2 | D1: `horilla_user` is a superuser | (a) accept for dev, document · (b) make it NOSUPERUSER + new admin role · (c) separate PostgreSQL container | (a) now, (b) before any production use |
| 3 | D2: run `bootstrap.sql` once as `horilla_user` | yes / you run it yourself | yes, with the script shown first |
| 4 | D3: `REVOKE CONNECT ON DATABASE horilla_db FROM PUBLIC` | approve / skip | approve (no effect on Horilla, which owns the DB) |
| 5 | Horilla `ALLOWED_HOSTS` and the `web` host name | client sends `Host: localhost:8000` · add `web` to Horilla's env | `Host` header (no Horilla change) |
| 6 | Salary questions | no salary intent · intent that relies on Horilla's manager rule | no salary intent in Phase 1 |
| 7 | Admin E2E column | short-lived in-process token for the existing superuser (minted inside the web process, no password, no new account) · create a test superuser · skip admin rows | in-process token |
| 8 | What happens to the uncommitted bridge work | keep (Option B) · remove from the tree (Option A; files archived to `_archive/bridge-<date>.patch` first) | follows decision 1 |

## 3. Stages

### Stage 5: assistant database (after approval of 2-4)

1. `hr-assistant/db/bootstrap.sql` (DATABASE_DESIGN.md §4), shown to you, then run once:
   `docker cp db\bootstrap.sql horilla-hr-db-1:/tmp/bootstrap.sql`, then
   `docker exec -it horilla-hr-db-1 psql -U horilla_user -d postgres -f /tmp/bootstrap.sql` (psql prompts for the password).
2. Snapshot `pg_dump -s horilla_db` hash before and after (T-DB-06).
3. Verify T-DB-01..04.

### Stage 6: FastAPI changes (Ponytail: smallest complete change; FastAPI skill: `Annotated`, router dependencies, lifespan, SQLModel, HTTPX)

| File | Change |
|---|---|
| `pyproject.toml` | add `sqlmodel`, `alembic`, `psycopg[binary]`; `[tool.fastapi] entrypoint = "app.main:app"` (skill: prefer the `fastapi` CLI) |
| `app/core/config.py` | add `ASSISTANT_DATABASE_URL`, `HORILLA_HOST_HEADER`, `ALLOWED_ORIGINS` [A]; make `ASSISTANT_SHARED_SECRET` optional [A] |
| `app/main.py` | lifespan: one `httpx.AsyncClient`, one DB engine; `max_body_size=16 KiB`; CORS for `ALLOWED_ORIGINS` only, `allow_credentials=False`, headers `Authorization, Content-Type` [A]; docs off when not DEBUG |
| `app/clients/horilla.py` | reuse the lifespan client; `get_identity(token)`, `get(path, token)`; maps 401/403/404/timeouts as in HORILLA_API_MAPPING.md §2 |
| `app/core/identity.py` (new) | `CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]`: reads the Bearer token [A] or `X-Horilla-Token` after the secret check [B]; 60 s cache keyed by SHA-256 |
| `app/tools/leave.py`, `app/tools/profile.py` (new) | the five allowlisted intents in HORILLA_API_MAPPING.md §1, each a small function returning a reduced Pydantic model |
| `app/services/intent_service.py`, `reply_service.py` | rule intents (prompt 1.5) mapped to tools; refusal texts |
| `app/db/models.py`, `app/db/session.py` (new) | `Conversation`, `Message` (SQLModel); `get_session` dependency with `yield`, `max_concurrency=5` |
| `alembic.ini`, `migrations/` (new) | one initial revision; `alembic upgrade head` runs only against `ASSISTANT_DATABASE_URL` |
| `app/api/routes/chat.py` | `CurrentUserDep` at router level; conversation load/create; `history_saved` |
| `app/api/routes/conversations.py` (new) | `GET /v1/conversations/current` |
| `app/api/routes/health.py` | add `/ready` |
| `app/db/purge.py` (new) | delete conversations older than 30 days |
| `compose.yaml`, `Dockerfile` (new, in hr-assistant) | joins external network `horilla-hr_default`, publishes `127.0.0.1:8100:8100` |

**Horilla side, Option A:** the widget's `assistant.js`/`.css` move to `horilla-hr/static/ai_assistant/`,
`widget.html` to `horilla-hr/templates/ai_assistant/`; the two `index.html` includes stay. The `ai_assistant`
app, `INSTALLED_APPS` entry, URL, settings and Compose env are removed. The widget gains a small
sign-in form that posts to `/api/v1/auth/login/`, keeps tokens in memory, sends `Authorization` to FastAPI,
refreshes on 401, and calls `/api/v1/auth/logout/` when the user signs out of the panel.
**Horilla side, Option B:** unchanged code; add a gitignored `horilla-hr/.env` with a 43-character secret
(RC-3); point `AI_ASSISTANT_URL` at `http://hr-assistant:8100` once hr-assistant runs on the shared network;
add a `/ai-assistant/history/` bridge route only if history is wanted.

### Stage 7: unit tests: TEST_PLAN.md §2, until all pass and `ruff` is clean.

### Stage 8: integration: TEST_PLAN.md §3 with both stacks running.

### Stage 9: database and security: TEST_PLAN.md §4 and §5.

### Stage 10: resilience: TEST_PLAN.md §6 first table, dev stack only.

### Stage 11: end-to-end: TEST_PLAN.md §6 second table through the Horilla UI.

### Stage 12: regression

- `git diff 4238e62 -- horilla-hr` shows only the approved UI integration (Option A) or the approved bridge (Option B).
- `pg_dump -s horilla_db` hash equals the Stage 5 baseline.
- Horilla's own test module for the touched area passes; Horilla login, leave request and approval clicked through once.
- Write TEST_REPORT.md, SECURITY_VALIDATION_REPORT.md, INTEGRATION_REPORT.md, DATABASE_ISOLATION_REPORT.md,
  RESILIENCE_TEST_REPORT.md from real output; anything not run is marked *not executed*.

## 4. Known limitations carried forward

- Shared PostgreSQL instance is a shared failure domain (ADR-001).
- With D1(a), Horilla's superuser can read the assistant DB.
- Horilla access tokens cannot be revoked before expiry (Option A: ≤ 60 min).
- Employees cannot read public holidays through Horilla's API (affects the Phase 2 Christmas question).
- No superuser was tested so far.
- Per-process identity cache: fine for one hr-assistant container only.

## 5. Course impact

`prompts.md` prompts 1.3-1.5 describe the bridge (Option B). If you choose Option A, prompts 1.3 and 1.4
are rewritten to match before recording, and `prompts.html`/`.pdf` are rebuilt.


## 6. Outcome (6 Dec 2026)

All stages ran. Results: TEST_REPORT.md. Nothing is committed or pushed.

### Modified files and why

**Horilla (`horilla-hr/`)**: only the bridge, its UI and its configuration.

| File | Change | Why |
|---|---|---|
| `ai_assistant/` (new app: `views.py`, `urls.py`, `apps.py`, template, JS, CSS, tests) | bridge views `ask/` (POST, login + CSRF) and `history/` (GET, login); widget | the approved authentication bridge and UI. No models, no migrations, no HR logic |
| `horilla/settings/base.py` | `"ai_assistant"` in `INSTALLED_APPS`; `AI_ASSISTANT_URL`, `ASSISTANT_SHARED_SECRET` from env | minimal configuration for the bridge |
| `horilla/urls.py` | `path("ai-assistant/", include("ai_assistant.urls"))` | URL registration for the bridge |
| `templates/index.html`, `horilla_theme/templates/index.html` | include the widget for signed-in users | UI integration |
| `docker-compose.yml` (web env) | `AI_ASSISTANT_URL=http://hr-assistant:8100`, `ASSISTANT_SHARED_SECRET=${...}`; `host.docker.internal` workaround removed | the bridge reaches the assistant on the Docker network |
| `horilla-hr/.env` (new, gitignored) | the shared secret | RC-3 |

**hr-assistant/**

| File | Why |
|---|---|
| `app/core/config.py`, `security.py`, `identity.py` | settings with clear errors; secret check; identity from Horilla |
| `app/clients/horilla.py` | the single Horilla API client with the user's token |
| `app/tools/hr.py`, `app/services/*` | Phase 1 read-only HR answers, no salary/payroll |
| `app/db/*`, `migrations/*`, `alembic.ini`, `db/bootstrap.sql` | the assistant's own database, migrations and provisioning |
| `app/api/routes/*`, `app/schemas/chat.py`, `app/main.py` | endpoints, schemas, lifespan, body limit |
| `Dockerfile`, `compose.yaml`, `.dockerignore`, `.env.example` | container on Horilla's network, loopback-only port |
| `pyproject.toml`, `uv.lock` | `sqlmodel`, `alembic`, `psycopg[binary]`, `sqlalchemy[asyncio]`; dev: `playwright`; ruff and pytest config |
| `tests/*` | 50 unit, 30 live (integration, security, DB, E2E), 8 resilience |
| `docs/*`, `README.md` | updated documentation and reports |

**Repo root:** `.claude/launch.json` (untracked, local): `--env-file` removed; hr-assistant entry uses `docker compose`.

### Remaining limitations and production release blockers

| # | Item | Severity |
|---|---|---|
| ~~B1~~ | ~~`horilla_user` superuser can read `ai_assistant_db`~~. **Closed 6 Dec (ADR-002):** the assistant has its own PostgreSQL; nothing of it is left on Horilla's server | closed |
| B2 | Published port `127.0.0.1:8100` is for local tests; remove it in production (only the bridge needs the service) | production blocker (config) |
| B3 | Shared secret and DB password live in `.env` files; production needs a secrets manager or Docker secrets | production blocker (ops) |
| ~~L1~~ | ~~Shared PostgreSQL instance~~. **Closed 6 Dec (ADR-002):** separate servers, tested both ways | closed |
| L7 | The app container joins Horilla's network to reach `web:8000`, so it can open a TCP connection to Horilla's `db:5432` (no login there). Closing it would need a Horilla compose change | accepted |
| L2 | A JWT already issued stays valid after Horilla logout until it expires (5 min for the bridge; Horilla design) | accepted, tested |
| L3 | Employees and managers cannot read public holidays via Horilla's API (403); holiday-aware answers deferred | deferred (Phase 2 decision) |
| L4 | Salary and payroll questions refused in Phase 1 | by decision |
| L5 | Horilla's first-visit tour overlay hides the AI button until closed | Horilla UI behaviour |
| L6 | Retention purge is manual (`python -m app.db.purge`); no scheduler added | accepted |
