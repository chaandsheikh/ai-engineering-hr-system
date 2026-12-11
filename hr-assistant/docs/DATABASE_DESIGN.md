# Database design: the assistant's own PostgreSQL

## ADR-002: The assistant gets its own PostgreSQL container (supersedes ADR-001)

**Status:** decided and implemented 6 Dec 2026, at Chaand's request.

**Context.** Horilla HR is an open-source project that we upgrade from upstream. Anything of ours inside
its stack (a database, a role, a privilege change on `horilla_db`) is one more thing that can conflict with
an upstream upgrade, a Horilla backup/restore or a change of its PostgreSQL image. ADR-001 put
`ai_assistant_db` on Horilla's instance and needed one privilege change on `horilla_db`.

**Decision.** Option B of ADR-001: the assistant runs its own PostgreSQL 16 container `assistant-db` in
`hr-assistant/compose.yaml`, with its own volume `assistant-pgdata`, on a private Docker network
(`internal: true`) that only the assistant app joins. Horilla's PostgreSQL is returned to exactly its
original roles and databases. The only contact between the two applications stays the authentication
bridge and Horilla's REST API.

**Consequences.**
- Horilla can be upgraded, restored or re-imaged without touching anything of ours, and the other way round.
- Horilla's `horilla_user` being a superuser no longer matters to the assistant: it is a different server.
  Old blocker B1 is closed.
- No shared failure domain: stopping either PostgreSQL leaves the other application's data working
  (tested: `test_assistant_database_unavailable`).
- One more container to run and back up (small: 256 MB limit, one volume).
- The app container still joins Horilla's network (it must reach `web:8000`), so it could open a TCP
  connection to Horilla's `db:5432`; it holds no credentials there and its login does not exist there.
  Closing that path fully would need a change to Horilla's compose file, which we avoid on purpose.

| Item | Value |
|---|---|
| Container | `assistant-db` (`postgres:16`), healthcheck `pg_isready`, no published port |
| Network | `assistant` (internal, private to hr-assistant); the DB never joins `horilla-hr_default` |
| Admin | `assistant_admin`, password `ASSISTANT_DB_ADMIN_PASSWORD` in `hr-assistant/.env`, used only by the container |
| App login | `ai_assistant` (`rolsuper=f, createdb=f, createrole=f, connlimit=10`), password `ASSISTANT_DB_PASSWORD` |
| Provisioning | `db/bootstrap.sql`, run automatically once on an empty volume (`/docker-entrypoint-initdb.d`) |
| Migrations | one-shot service `migrate` (`alembic upgrade head`) before the app starts |
| Data move | 6 conversations / 504 messages copied with `pg_dump --data-only` + `pg_restore`; counts checked |
| Horilla clean-up | on `horilla-hr-db-1`: `DROP DATABASE ai_assistant_db`, `DROP ROLE ai_assistant`, `GRANT CONNECT ON DATABASE horilla_db TO PUBLIC` (PostgreSQL's default access restored). Full dump kept in `db/backup/` (gitignored) |

---

## ADR-001: Separate logical database for the assistant (Option C)

**Superseded 6 Dec 2026 by ADR-002.** Kept for the record.

**Status:** approved (6 Dec 2026). D1 resolved as option (a) for local development, recorded as a **production release blocker**: while `horilla_user` is a superuser, isolation holds in one direction only (FastAPI cannot reach Horilla's data; Horilla's admin role can reach the assistant's). Provisioning script: `hr-assistant/db/bootstrap.sql`, awaiting review before it runs.

**Context.** Horilla HR stores HR data in PostgreSQL 16 (`postgres:16-alpine`, container
`horilla-hr-db-1`, database `horilla_db`, verified). The assistant needs to store its own
conversations. Three options were considered:

| Option | Description | Isolation | Cost |
|---|---|---|---|
| A | assistant tables inside `horilla_db` | weak: shared schema, shared migrations, coupling to Horilla upgrades | lowest |
| B | separate PostgreSQL server for the assistant | strongest, including infrastructure failures | an extra server to run, back up, patch |
| **C** | **second logical database `ai_assistant_db` on the same instance, own role** | data, credentials, migrations and backups separate; infrastructure shared | low |

**Decision.** Option C.

**Consequences.**
- Independent migrations (Alembic in hr-assistant only), independent `pg_dump`, an independent connection pool.
- **Shared failure domain:** if the PostgreSQL container stops, both applications lose their databases.
  Separate logical databases isolate data and permissions, not the server process, disk, CPU or `max_connections`.
- Moving to Option B later is a configuration change (`ASSISTANT_DATABASE_URL`) plus a dump/restore (§9).
- In this stack the Horilla role is a superuser, which limits isolation in one direction (§5, needs a decision).

## 1. Verified current state

| Item | Value | Evidence |
|---|---|---|
| Engine | PostgreSQL 16.16 (Alpine) | `select version()` |
| Databases | `horilla_db`, `postgres`, `template0/1` | `pg_database` |
| Roles | `horilla_user` only: **superuser, createdb, createrole** | `pg_roles` |
| Network exposure | port 5432 **not published**; reachable only inside `horilla-hr_default` | `docker inspect` |
| Production compose | same pattern, `POSTGRES_USER` defaults to `horilla_user` | `docker-compose.prod.yml:65` |
| Assistant storage | none | |

## 2. Data ownership

| Data | Owner | Copied to the assistant DB? |
|---|---|---|
| Employees, users, credentials, roles, permissions, departments, managers | Horilla (`horilla_db`) | **No** |
| Leave balances, leave requests, attendance, payroll, salaries | Horilla | **No** (read live through the API per request) |
| Conversations and messages | assistant (`ai_assistant_db`) | stored, see retention |
| External identity reference (`horilla_employee_id`) | assistant | stored as a plain integer, no foreign key |
| LLM usage, cost, feedback, evals, tool audit | assistant | **not now** (Phase 2+, §6) |

```mermaid
flowchart LR
    subgraph PGH["Horilla's PostgreSQL (horilla-hr-db-1), unchanged"]
        HDB[("horilla_db<br/>owner: horilla_user<br/>employees, leave, payroll ...")]
    end
    subgraph PGA["hr-assistant's own PostgreSQL (assistant-db), private network"]
        ADB[("ai_assistant_db<br/>owner: ai_assistant<br/>conversation, message")]
    end
    HORILLA["Horilla (Django)"] -- "horilla_user (existing)" --> HDB
    FAPI["hr-assistant (FastAPI)"] -- "ai_assistant role, pool max 5" --> ADB
    FAPI -. "HR data only via Horilla REST API, user's token" .-> HORILLA
    FAPI -. "no login on this server" .-x HDB
    HORILLA -. "cannot reach (other server, other network)" .-x ADB
```

## 3. Names, roles and permissions

| Object | Name | Properties |
|---|---|---|
| Database | `ai_assistant_db` | owner `ai_assistant`, `REVOKE CONNECT ... FROM PUBLIC`, `GRANT CONNECT ... TO ai_assistant` |
| Role | `ai_assistant` | `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT CONNECTION LIMIT 10` |
| Schema | `public` inside `ai_assistant_db` | owned by `ai_assistant` (PostgreSQL 15+ already removes `CREATE` from `PUBLIC`) |
| Statement timeout | `ALTER ROLE ai_assistant SET statement_timeout = '5s'` | a runaway assistant query cannot hold locks for long |

`CONNECTION LIMIT 10` is enforced by PostgreSQL itself, so even a bug in the assistant cannot take more
than 10 of the instance's `max_connections` (default 100) away from Horilla.

## 4. Bootstrap (Stage 5, after approval)

One idempotent SQL file, `hr-assistant/db/bootstrap.sql`, run once as the instance's admin role
(today `horilla_user`). psql reads the new role's password from the environment variable
`AI_ASSISTANT_DB_PASSWORD` (`\getenv`), so it is never in the repo, a command line or psql history.
The file in the repo is the source of truth; the excerpt below is the shape:

```powershell
docker cp db\bootstrap.sql horilla-hr-db-1:/tmp/bootstrap.sql
docker exec -e AI_ASSISTANT_DB_PASSWORD horilla-hr-db-1 psql -v ON_ERROR_STOP=1 -U horilla_user -d postgres -f /tmp/bootstrap.sql
```


```sql
-- runs as the instance admin, once; safe to re-run
\getenv ai_password AI_ASSISTANT_DB_PASSWORD
SELECT 'CREATE ROLE ai_assistant LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT CONNECTION LIMIT 10'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ai_assistant')\gexec
ALTER ROLE ai_assistant PASSWORD :'ai_password';
ALTER ROLE ai_assistant SET statement_timeout = '5s';
SELECT 'CREATE DATABASE ai_assistant_db OWNER ai_assistant'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'ai_assistant_db')\gexec
REVOKE CONNECT ON DATABASE ai_assistant_db FROM PUBLIC;
GRANT CONNECT ON DATABASE ai_assistant_db TO ai_assistant;
-- needs approval (RC-6): stops other roles connecting to Horilla's database
REVOKE CONNECT ON DATABASE horilla_db FROM PUBLIC;
```

## 5. Blockers that need your decision

| # | Blocker | Options |
|---|---|---|
| D1 | `horilla_user` is a **superuser**, so it can connect to `ai_assistant_db` whatever we grant | **(a)** accept for development and document (recommended now: the requirement that matters most, FastAPI cannot reach Horilla's data, still holds); **(b)** create an admin role `pg_admin`, then `ALTER ROLE horilla_user NOSUPERUSER` (a change to Horilla's DB infrastructure; Horilla owns its DB so normal operation should not need superuser, but migrations and `pg_backup` must be regression-tested); **(c)** separate PostgreSQL container for the assistant (Option B infrastructure, more to run) |
| D2 | Provisioning needs the superuser once | run `bootstrap.sql` as `horilla_user` once, by you or with your OK |
| D3 | `REVOKE CONNECT ON DATABASE horilla_db FROM PUBLIC` is a privilege change on Horilla's database | approve, or skip it (then `ai_assistant` can connect to `horilla_db` but reads nothing: Horilla's tables are not granted to `PUBLIC`) |
| D4 | Port 5432 is not published | hr-assistant runs in a container on `horilla-hr_default` (RC-4). No Horilla change |

## 6. Tables: now and later (SQLModel)

**ORM choice.** The installed FastAPI skill says: "When working with SQL databases, prefer using SQLModel
... Prefer it over SQLAlchemy" (`.claude/skills/fastapi/references/other-tools.md`). SQLModel models are
SQLAlchemy tables and Pydantic models at once, so the same class validates and persists.
**Alembic** (SQLAlchemy's migration tool, which works with SQLModel metadata) owns the schema of
`ai_assistant_db` only. Driver: `psycopg` 3 (async). New dependencies: `sqlmodel`, `alembic`, `psycopg[binary]`.

**Required now (Phase 1 conversation history):**

```mermaid
erDiagram
    CONVERSATION ||--o{ MESSAGE : contains
    CONVERSATION {
        uuid id PK
        int horilla_employee_id "from /api/v1/mobile/home/, no FK"
        timestamptz created_at
        timestamptz updated_at
    }
    MESSAGE {
        bigint id PK
        uuid conversation_id FK
        varchar role "user | assistant"
        text content "max 2000 chars for user"
        varchar intent "nullable"
        timestamptz created_at
    }
```

| Table | Constraints and indexes |
|---|---|
| `conversation` | PK `id` (UUID v4, not guessable); index `(horilla_employee_id, updated_at DESC)` for "my latest conversation" |
| `message` | PK `id`; FK `conversation_id → conversation.id ON DELETE CASCADE`; `CHECK (role IN ('user','assistant'))`; index `(conversation_id, created_at)` |

Every read is `WHERE horilla_employee_id = :verified_id`. A conversation id from the client is never
trusted alone (T-SEC-05: another user's id returns 404, not 403, so ids cannot be probed).

**Later, only when the feature lands:** `llm_usage` (tokens, cost, model, Phase 2.3), `feedback`,
`eval_run` (Phase 2.4), `tool_audit` (if logs prove insufficient). Not created now.

## 7. Connections and pooling

| Setting | Value | Why |
|---|---|---|
| `ASSISTANT_DATABASE_URL` | `postgresql+psycopg://ai_assistant:***@db:5432/ai_assistant_db` | one variable; moving servers is a config change |
| pool | `pool_size=5`, `max_overflow=0`, `pool_timeout=3`, `pool_pre_ping=True` | small and bounded |
| connect timeout | `connect_args={"connect_timeout": 3}` | fail fast when the DB is down |
| statement timeout | 5 s (role setting) | |
| request concurrency | `Depends(get_session, max_concurrency=5)` (FastAPI skill: "When concurrent dependency calls could exhaust a shared resource, use `Depends(max_concurrency=...)`") | waiting requests do not pile onto the pool |
| engine lifetime | created in the FastAPI lifespan, disposed on shutdown | |

## 8. Failure handling

| Situation | Behaviour |
|---|---|
| Assistant DB down or pool exhausted | the chat still answers (identity and Horilla data do not need it); the response carries `"history_saved": false`; a structured log line records the failure. History endpoints return 503. Authentication and Horilla's authorization are unaffected |
| Horilla's DB down | Horilla's API fails → identity check fails → assistant returns 503 "HR system unavailable". Nothing is cached to answer from |
| Assistant's PostgreSQL down (ADR-002) | Horilla unaffected; chat still answers with `history_saved=false`, history 503 (tested) |
| Migration fails | Alembic runs in a transaction on `ai_assistant_db` only; the role cannot touch `horilla_db` (T-DB-05). The app refuses to start if the DB revision is behind (`/ready` reports it) |
| Restored from backup | conversations after the backup are lost; nothing in Horilla changes; ids are UUIDs so no sequence clash for conversations |

## 9. Retention, backup, restore, future move

- **Retention:** messages may contain HR details. Kept 30 days, message by message; the app deletes
  older ones by itself every hour (`app/db/cleanup.py`). Since migration `0003` there is also
  `chat_memory` (MEMORY.md), emptied after 30 quiet minutes, at logout and by Clear chat.
  Message text is never logged.
- **Access:** only the `ai_assistant` role and the instance admin can read the database.
- **Backup:** `docker compose exec assistant-db pg_dump -U assistant_admin -d ai_assistant_db -Fc -f /tmp/ai.dump`, then `docker compose cp assistant-db:/tmp/ai.dump .`
  (independent of Horilla's `pg_backup` app).
- **Restore (test environment):** `pg_restore -U ai_assistant -d ai_assistant_db --clean ai_assistant.dump`.
- **Move to its own server:** done 6 Dec 2026 (ADR-002), exactly as sketched here:

```mermaid
flowchart LR
    subgraph Now["Now: shared instance"]
        P1[("PostgreSQL 16<br/>horilla_db + ai_assistant_db")]
    end
    subgraph Later["Later: separate instances"]
        P2[("PostgreSQL A<br/>horilla_db")]
        P3[("PostgreSQL B<br/>ai_assistant_db")]
    end
    P1 -- "1. pg_dump ai_assistant_db" --> D[/"ai_assistant.dump"/]
    D -- "2. pg_restore + bootstrap.sql" --> P3
    P1 -- "unchanged" --> P2
    F["hr-assistant"] -- "3. change ASSISTANT_DATABASE_URL, restart" --> P3
    H["Horilla"] -- "no change" --> P2
```

## 10. As implemented (6 Dec 2026; provisioning and isolation rows replaced by ADR-002)

| Item | Value |
|---|---|
| Provisioning | `db/bootstrap.sql`, reviewed and run once as `horilla_user`. Result: role `ai_assistant` (`rolsuper=f, createdb=f, createrole=f, connlimit=10`, `statement_timeout=5s`, `idle_in_transaction_session_timeout=30s`); `ai_assistant_db` ACL `{ai_assistant=CTc}`; `horilla_db` ACL `{=T/horilla_user, horilla_user=CTc}` (PUBLIC kept only TEMP, lost CONNECT) |
| Migration | `migrations/versions/0001_conversations.py` (Alembic `0001`), run as `ai_assistant`: tables `conversation`, `message`, `alembic_version`, all owned by `ai_assistant`. `migrations/env.py` refuses to run when the connected database is `horilla_db` |
| Tables | `conversation(id uuid PK, horilla_employee_id int, created_at, updated_at)` + index `(horilla_employee_id, updated_at)`; `message(id bigint identity PK, conversation_id uuid FK ON DELETE CASCADE, role varchar(16) CHECK user/assistant, content text, intent varchar(32), created_at)` + index `(conversation_id, created_at)` |
| Pool | async SQLAlchemy engine via SQLModel, `psycopg` 3: `pool_size=5, max_overflow=0, pool_timeout=3, connect_timeout=3, pool_pre_ping`; session dependency `Depends(get_session, max_concurrency=5)`. Under 60 concurrent chats the role peaked at ≤ 5 connections (resilience report) |
| Horilla schema | `django_migrations` rows 328 before and after; stable schema fingerprint unchanged across bootstrap, migration and all tests (TEST_REPORT.md §6) |
| Isolation (ADR-002) | Two PostgreSQL servers. `ai_assistant` does not exist on Horilla's server; `ai_assistant_db` does not exist there either; Horilla's web container cannot resolve or reach `assistant-db` (tested both ways) |
