# Root cause analysis: Horilla HR ↔ hr-assistant

Stage 2 of the roadmap. Investigated 5 Dec 2026 against the running stack
(`horilla-hr-*` containers, Horilla 2.4.0 at upstream `6c15617b8`, hr-assistant on port 8100).
Every claim below names its evidence; the commands are in [Evidence commands](#evidence-commands).

## Summary

The transport between Horilla and FastAPI **works today**. A real browser-style session as Maya
reaches the AI button, the Django bridge forwards to FastAPI, and FastAPI answers with HTTP 200.
What does not work is everything after that: FastAPI never looks at who is asking, never calls
Horilla, and returns the same fixed sentence to every question. Around that core defect sit a
configuration trap that makes the button say "not available", a conflict with the "UI only"
constraint, and the missing database.

> **Question for you:** no transport failure could be reproduced. If you saw a specific error
> (a message in the chat panel, a status code, a log line), tell us which, so it can be matched
> to RC-3 or RC-4 or investigated separately.

## Status of each capability

| Capability | Status | Evidence |
|---|---|---|
| Floating AI button and chat panel on signed-in pages | **Implemented** (uncommitted) | E2E probe: `widget on page: True` |
| Browser → Django bridge `/ai-assistant/ask/` (login + CSRF) | **Implemented** (uncommitted) | E2E probe: `ask -> 200` |
| Bridge → FastAPI `/v1/chat` with shared secret | **Implemented** | container probe: `chat with container secret: 200` |
| Bridge mints a 5-minute user token (`X-Horilla-Token`) | **Implemented and verified valid** | `bridge-style token with the real key -> 200` on `/api/v1/mobile/home/` |
| FastAPI validates the user / resolves identity | **Missing** | `app/api/routes/chat.py` never reads the token |
| FastAPI calls Horilla as the user | **Missing** | `app/clients/horilla.py` is never imported by a route |
| Answers from real HR data | **Broken** (always canned) | E2E probe: leave and salary questions give the same reply |
| Assistant database | **Missing** | `pg_database` lists only `horilla_db`, `postgres`, templates |
| Conversation history | **Missing** | no storage code |
| Integration within the "UI only" constraint | **Not met** | RC-2 |

## Findings

### RC-1 FastAPI ignores the user's identity; every reply is canned (core defect)

1. **Issue:** `/v1/chat` answers every question with "The HR assistant is running. Answers come in the next steps."
2. **Location:** `hr-assistant/app/api/routes/chat.py:11-14`, `app/services/intent_service.py:1-3`,
   `app/services/reply_service.py:1-3`, `app/clients/horilla.py` (unused).
3. **Evidence:** signed in as Maya, "How many annual leave days do I have left?" and
   "What is Jordan's salary?" both return `{"reply": "The HR assistant is running...", "intent": "unknown"}`.
   The bridge sends `X-Horilla-Token`, but no FastAPI code reads that header.
4. **Root cause:** the app is still the prompt 1.1 scaffold. Prompts 1.4 (scoped Horilla tools) and
   1.5 (intents) were never implemented.
5. **Proposed solution:** an identity dependency that validates the forwarded token by calling
   Horilla's `GET /api/v1/mobile/home/` with it, then intent handlers that call Horilla's user-scoped
   endpoints with the same token (see AUTHENTICATION_FLOW.md, HORILLA_API_MAPPING.md).
6. **Impact:** FastAPI only. No Horilla change.
7. **Verification:** T-INT-03, T-SEC-01..04, T-E2E-03 in TEST_PLAN.md.

### RC-2 The integration modifies the Horilla backend (constraint conflict)

1. **Issue:** the current integration is a new Django app plus changes to Horilla's settings, URL
   configuration and Compose file. §3 allows only the UI integration.
2. **Location:** `horilla-hr/ai_assistant/` (new app: view, URL, template, static files, tests),
   `horilla/settings/base.py:104,441-445` (`INSTALLED_APPS`, two settings),
   `horilla/urls.py:158` (route), `docker-compose.yml:28-34` (env, `extra_hosts`),
   `templates/index.html`, `horilla_theme/templates/index.html` (widget include). Full diff in BASELINE.md.
3. **Evidence:** `git diff --stat` shows 5 Horilla files changed plus the untracked app.
4. **Root cause:** Horilla's REST API accepts **JWT only**
   (`horilla/settings/base.py:114-121`, `TenantScopedJWTAuthentication`). The browser's session
   cookie cannot be reused by FastAPI. The bridge was the way to turn the session into a token
   server-side without asking the user to sign in again.
5. **Proposed solution:** a decision for you, see AUTHENTICATION_FLOW.md §3:
   **Option A** (widget signs in through Horilla's own login API, zero backend change) or
   **Option B** (keep the bridge as an approved, additive exception).
6. **Impact:** Option A removes the Django app, settings and URL changes; Option B keeps them.
7. **Verification:** Stage 12 diff against BASELINE.md.

### RC-3 A plain `docker compose up` silently disables the assistant

1. **Issue:** if Horilla is started any way other than through `.claude/launch.json`, the AI button
   answers "The assistant is not available right now".
2. **Location:** `docker-compose.yml:31` (`ASSISTANT_SHARED_SECRET=${ASSISTANT_SHARED_SECRET:-}`),
   `horilla/settings/base.py:445` (default `""`), `ai_assistant/views.py:57-59` (empty secret → 503),
   `.claude/launch.json` (`--env-file D:/Py/ai-eng-hr-retail-system/hr-assistant/.env`).
3. **Evidence:** `docker compose config` resolves the secret to length **0** without `--env-file`
   and to a non-empty value with it. There is no `horilla-hr/.env`.
4. **Root cause:** Horilla reads its secret from the FastAPI project's private `.env`, passed only by
   one launcher. Every other start (README command, `make dev`, a restart after a reboot) gets an
   empty secret. Note also that the configured secret is shorter than the 43 characters that step 1.2
   (`secrets.token_urlsafe(32)`) produces.
5. **Proposed solution:** Option A needs no shared secret. Option B: a gitignored
   `horilla-hr/.env` holding only `ASSISTANT_SHARED_SECRET`, which Compose reads on every start.
   Regenerate it at full length.
6. **Impact:** configuration only.
7. **Verification:** T-RES-08 (restart Horilla with plain `docker compose up -d`, the button still answers).

### RC-4 Network placement: FastAPI on the host cannot reach the shared PostgreSQL instance

1. **Issue:** the approved Option C database lives in the `horilla-hr-db-1` container, but that
   container publishes no port (`{"5432/tcp":null}`). FastAPI is configured to run on the Windows host
   (`.claude/launch.json`: `uv run ... uvicorn`), so it cannot connect to it. (Port 8100 answers, but
   Windows `netstat` showed no owning process, so the runtime placement is taken from `launch.json`.)
2. **Location:** `docker-compose.yml` (`db` service has no `ports`); `.claude/launch.json` runs FastAPI on the host.
3. **Evidence:** `docker inspect horilla-hr-db-1` → `{"5432/tcp":null}`.
4. **Root cause:** the database decision came after the "FastAPI on the host" setup.
5. **Proposed solution:** run hr-assistant in its own container with its own Compose file that joins
   Horilla's existing network `horilla-hr_default` as an external network. No Horilla file changes.
   Two side facts measured: inside that network Horilla rejects the host name `web`
   (`Host=web:8000 -> 400`, because `ALLOWED_HOSTS=localhost,127.0.0.1,0.0.0.0`) and accepts
   `Host: localhost:8000` (`-> 200`). The client therefore sends `Host: localhost:8000`,
   a documented workaround, or you approve adding `web` to Horilla's `ALLOWED_HOSTS` environment variable.
6. **Impact:** a new `hr-assistant/compose.yaml` and `Dockerfile`; the dev loop changes from `uv run` to `docker compose up`.
7. **Verification:** T-INT-01, T-INT-02.

### RC-5 The approved database isolation cannot be fully enforced without touching Horilla's DB role (blocker)

1. **Issue:** §7.5 requires "Horilla credentials cannot access the assistant database".
2. **Location:** `docker-compose.yml` `db.environment.POSTGRES_USER: horilla_user`;
   `docker-compose.prod.yml:65` defaults to the same user.
3. **Evidence:** `pg_roles`: `horilla_user | rolsuper=t | createdb=t | createrole=t`.
   It is the only role. The official `postgres` image makes `POSTGRES_USER` a superuser.
4. **Root cause:** Horilla's stack uses one superuser role for everything. A superuser bypasses every
   `GRANT`/`REVOKE` and can connect to any database in the instance.
5. **Proposed solution, needs your approval:** see DATABASE_DESIGN.md §5. Options:
   (a) accept and document for development (FastAPI → Horilla DB is still blocked);
   (b) create a separate admin role and make `horilla_user` `NOSUPERUSER` (a change to Horilla's DB infrastructure);
   (c) put the assistant DB in its own PostgreSQL container (departs from shared-instance Option C).
6. **Impact:** (a) none; (b) Horilla's DB role, needs a regression check of migrations and backups; (c) one more container.
7. **Verification:** T-DB-03, T-DB-04.

### RC-6 Provisioning and network isolation need superuser and a privilege change on `horilla_db`

1. **Issue:** creating `ai_assistant_db` and its role needs a privileged role, and by default
   every role can `CONNECT` to `horilla_db` (PostgreSQL grants `CONNECT` to `PUBLIC`).
2. **Location:** PostgreSQL defaults; no repo file.
3. **Evidence:** `horilla_user` is the only role able to create databases.
4. **Root cause:** PostgreSQL defaults.
5. **Proposed solution, needs approval:** a one-time, idempotent bootstrap SQL script run as
   `horilla_user` that creates role `ai_assistant` and database `ai_assistant_db`, and runs
   `REVOKE CONNECT ON DATABASE horilla_db FROM PUBLIC`. The revoke is a privilege change on Horilla's
   database (not its schema or data). `horilla_user` keeps access as owner and superuser. Without it,
   `ai_assistant` can connect to `horilla_db` but still cannot read its tables (they are not granted to `PUBLIC`).
6. **Impact:** one privilege on `horilla_db`.
7. **Verification:** T-DB-02.

### RC-7 Horilla API behaviours the client must handle (limitations, not bugs we can fix)

| # | Behaviour (verified) | Consequence for the assistant |
|---|---|---|
| a | `GET /api/v1/base/departments/` returns **401** `{"message":"No permission"}` for a valid token without the right permission | 401 does not always mean "token invalid". Treat as "not permitted" when the body has `message`, and re-validate identity via `/mobile/home/` |
| b | `GET /api/v1/employee/employee-bank-details/<id>/` returns **302** to the web login for JWT callers | not usable through the API; out of scope anyway |
| c | `GET /api/v1/leave/holiday/` and `/leave/company-leave/` return **403** for employees and managers (Maya, Ravi, Sam, Jordan; Priya 200) | an employee cannot list public holidays through the API. "Do I have enough leave for Christmas?" (Phase 2) cannot read holidays as Maya, see HORILLA_API_MAPPING.md §4 |
| d | `POST /api/v1/auth/logout/` blacklists the refresh token only; the access token kept working (`access after API logout: 200`) | access tokens live up to 60 minutes (`SIMPLE_JWT.ACCESS_TOKEN_LIFETIME`) |
| e | `GET /api/v1/employee/list/employees/` lists **all colleagues' names and emails** to any employee | Horilla's own visibility rule; the assistant will not expose a directory in Phase 1 |
| f | Managers see their team's `basic_salary` in `/employee/employee-work-information/` (Jordan: 4 rows with salaries) | Horilla's own permission. The assistant inherits it; whether the assistant should answer salary questions at all is a scope decision (IMPLEMENTATION_PLAN.md) |
| g | The web container generates its real `SECRET_KEY` at start (`docker/entrypoint.sh:25-40`, stored in the media volume). `docker exec` shells get the placeholder | tokens minted from a `docker exec ... manage.py shell` are invalid. This is a testing trap, not a production issue; the bridge runs inside gunicorn and its tokens validate |

### RC-8 Smaller defects in the current code

| Item | Location | Note |
|---|---|---|
| `launch.json` starts FastAPI with `--host 0.0.0.0` and only a shared secret | `.claude/launch.json` | reachable from the LAN. Docker can reach a `127.0.0.1` bind via `host.docker.internal` (measured), so `0.0.0.0` is not needed |
| `HorillaClient` builds a new `httpx.AsyncClient` per instance | `app/clients/horilla.py:10-14` | fine once per request with `aclose()`; a shared client from the app lifespan is simpler |
| No request body limit | `app/main.py` | FastAPI skill: use `max_body_size`. The schema caps `message` at 2000 characters, but the raw body is unlimited |
| `.claude/launch.json` has absolute machine paths | repo root | correctly left out of Git; keep it out |

## Evidence commands

All read-only against the running dev stack. Side effects: logins created sessions and tokens for
the seeded users; one refresh token (Leo) was blacklisted by the logout probe; a throwaway HTTP server
ran on `127.0.0.1:8101` for one test and was stopped.

```powershell
# Secret resolution without and with the launcher's env file (prints lengths only)
cd D:\Py\ai-eng-hr-retail-system\horilla-hr
docker compose config | Select-String ASSISTANT_SHARED_SECRET
docker compose --env-file ..\hr-assistant\.env config | Select-String ASSISTANT_SHARED_SECRET

# Database roles and databases
docker exec horilla-hr-db-1 psql -U horilla_user -d horilla_db -Atc "select rolname, rolsuper from pg_roles where rolname not like 'pg\_%'; select datname from pg_database;"

# Published ports of the database container
docker inspect horilla-hr-db-1 --format "{{json .NetworkSettings.Ports}}"

# Host-name check inside the Compose network
docker exec horilla-hr-scheduler-1 curl -s -o /dev/null -w "%{http_code}" http://web:8000/health/
docker exec horilla-hr-scheduler-1 curl -s -o /dev/null -w "%{http_code}" -H "Host: localhost:8000" http://web:8000/health/
```

The per-role API probe (`probe.py`) and the browser-session probe (`e2e.py`) are short httpx scripts
that sign in as the seeded users (`Northwind@2026`) and print status codes; they are reproduced in TEST_PLAN.md §7.

## Resolution (6 Dec 2026)

| Finding | Resolution | Verified by |
|---|---|---|
| RC-1 canned replies, identity ignored | `app/core/identity.py` validates the forwarded token with Horilla `GET /api/v1/mobile/home/`; `app/tools/hr.py` reads leave, profile and team data with that token; replies are built only from Horilla's answers | `test_maya_gets_her_real_leave_balance`, `test_identity_is_the_session_user`, E2E for 4 roles (TEST_REPORT.md) |
| RC-2 backend modification | **Accepted by decision (Option B)**: the bridge stays, limited to UI, one isolated app with no models/migrations/HR logic, 2 settings, 1 URL include, Compose env | Stage 12 diff: 5 tracked Horilla files, +18 lines; no model, migration, API, auth or business file touched |
| RC-3 plain `docker compose up` disabled the assistant | secret now lives in gitignored `horilla-hr/.env`, read on every start; regenerated at 43 characters; `launch.json` no longer passes `--env-file` | `test_docker_restart_without_ide` |
| RC-4 FastAPI on host could not reach PostgreSQL | hr-assistant runs in its own container on `horilla-hr_default`; reaches `web:8000` and `db:5432` internally; port 8100 published on loopback only for local tests | integration suite runs against the container |
| RC-4 `ALLOWED_HOSTS` and the `web` name | investigated: the Host header only changes absolute URLs that Horilla writes into responses (emails, links); the assistant only reads JSON. Kept as setting `HORILLA_HOST_HEADER` = Horilla's own public host name (a normal virtual-host pattern), no Horilla change | `test_request_carries_user_token_and_host_header`, all live tests |
| RC-5 `horilla_user` superuser | **No longer relevant (ADR-002):** the assistant's data is on its own PostgreSQL server | `test_horilla_cannot_reach_assistant_db` |
| RC-6 provisioning and CONNECT | `db/bootstrap.sql` now runs only on the assistant's own server; Horilla's `horilla_db` privileges restored to PostgreSQL's default (ADR-002) | `test_assistant_credentials_cannot_reach_horilla_db` |
| RC-7 Horilla API behaviours | handled in `app/clients/horilla.py` (401-with-message = not allowed, 302/5xx = unavailable); holidays not used; logout limitation documented | unit `test_error_mapping[...]`, `test_logout_ends_bridge_access_but_issued_jwt_lives_until_expiry` |
| RC-8 small defects | one shared httpx client from the lifespan; `max_body_size=16 KiB`; no `0.0.0.0` host server | `test_oversized_body_is_rejected` |

Found during implementation:

| Item | Detail |
|---|---|
| `pg_dump` fingerprints change every run | PostgreSQL 16.10+ writes a random `\restrict` token; schema comparisons strip those lines. The pre-bootstrap fingerprint was therefore unusable; the `django_migrations` count (328 before and after) and a stable fingerprint taken after bootstrap are the evidence |
| Alembic migration silently rolled back | the safety check (`select current_database()`) opened a transaction Alembic then joined; fixed with an explicit commit after the check |
| Old host server on port 8100 | `uv run uvicorn --reload` in a PyCharm terminal (and an orphaned reload worker) held the port; stopped so the container could bind |
| Horilla first-visit tour overlay | Horilla's guided tour (driver.js) covers the page, including the AI button, until it is closed. UI behaviour of Horilla, not changed |
