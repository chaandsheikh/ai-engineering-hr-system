# hr-assistant

The FastAPI service behind Horilla's AI button. Horilla's bridge (`horilla-hr/ai_assistant`) calls it on the
Docker network; the browser never calls it, and the user's token never reaches the browser.

**Separate backends. Separate databases. Independent migrations. API-only communication. Minimal authentication bridge.**

## Start everything (no IDE needed)

```powershell
# 1. Horilla (creates the Docker network horilla-hr_default)
cd D:\Py\ai-eng-hr-retail-system\horilla-hr
docker compose up -d

# 2. The assistant: its own PostgreSQL (assistant-db), migrations (migrate), then the app
cd ..\hr-assistant
docker compose up -d --build
```

Check: `docker compose ps` shows `assistant-db` and `hr-assistant` **healthy** and `migrate` exited 0;
sign in to http://localhost:8000 as `maya@northwind.example` / `Northwind@2026`, click **AI**, ask
"How many annual leave days do I have left?".

## What runs where

| Container | Compose project | Networks | Data |
|---|---|---|---|
| `horilla-hr-web-1`, `-db-1`, `-redis-1`, `-scheduler-1` | `horilla-hr` (upstream Horilla, untouched) | `horilla-hr_default` | `horilla_db` |
| `hr-assistant-hr-assistant-1` | `hr-assistant` | `horilla-hr_default` (to call `web:8000`, and be called by the bridge) + `assistant` | policy files in volume `policy-files` |
| `hr-assistant-assistant-db-1` | `hr-assistant` | `assistant` only (internal; Horilla cannot reach it) | `ai_assistant_db` in volume `assistant-pgdata` (PostgreSQL 16 + pgvector) |
| `hr-assistant-migrate-1` | `hr-assistant` | `assistant` | runs `alembic upgrade head`, then exits |

Horilla's PostgreSQL holds nothing of the assistant (DATABASE_DESIGN.md, ADR-002).

## Configuration (once)

| File (gitignored) | Keys |
|---|---|
| `hr-assistant/.env` | from `.env.example`: `HORILLA_BASE_URL`, `HORILLA_HOST_HEADER`, `ASSISTANT_SHARED_SECRET` (32+ chars), `ASSISTANT_DB_PASSWORD`, `ASSISTANT_DB_ADMIN_PASSWORD` |
| `horilla-hr/.env` | `ASSISTANT_SHARED_SECRET` (same value), read automatically by `docker compose` |

`compose.yaml` builds `ASSISTANT_DATABASE_URL` from `ASSISTANT_DB_PASSWORD` and passes each container
only the values it needs. Missing or short values stop the app with a plain message, e.g.
`hr-assistant configuration is incomplete: ASSISTANT_SHARED_SECRET (Field required)`.

## Database

```powershell
# Nothing to run by hand on a fresh volume: assistant-db runs db/bootstrap.sql once
# (role ai_assistant + database ai_assistant_db), and the migrate service runs Alembic.
# bootstrap.sql runs ONLY when the volume is empty; to start over: docker compose down -v

# Backup / restore the assistant database only
docker compose exec assistant-db pg_dump -U assistant_admin -d ai_assistant_db -Fc -f /tmp/ai.dump
docker compose cp assistant-db:/tmp/ai.dump ..\..\assistant-db-backups\ai.dump   # outside the repository
docker compose exec assistant-db pg_restore -U assistant_admin -d ai_assistant_db --clean --no-owner --role=ai_assistant /tmp/ai.dump

# Messages older than 30 days are deleted by the app itself, every hour. By hand:
docker compose exec hr-assistant python -m app.db.purge
```

### pgvector on a database from before Phase 3

The policy search needs the `vector` extension, which only the admin can create. See docs/RAG.md, section 5.

## Tests

```powershell
uv run pytest                                  # unit tests: Horilla, DB, speech model and Claude mocked
uv run --group eval python -m tests.voice_eval.generate_clips   # synthetic voice clips (gitignored)
uv run python -m tests.voice_eval.evaluate     # word + intent accuracy per clip -> docs/evidence/voice_eval.md
uv run pytest -m "integration and not resilience"   # live: real Horilla, bridge, DB, speech model, Claude, browser E2E
uv run pytest -m resilience                    # failure tests: stops/pauses DEV containers, restores them
docker compose -f ..\horilla-hr\docker-compose.yml exec -T web python manage.py test ai_assistant   # 38 bridge and logout tests
uv run python -m tests.rag_eval.answers        # policy answers with the real Claude -> docs/evidence/rag_answers.md
uv run ruff check .
```

## Layout

```text
app/main.py                  app factory, lifespan (one httpx client, one DB engine), 16 KiB body limit
app/core/config.py           settings from .env, clear error when incomplete
app/core/security.py         shared-secret check (the bridge is the only caller)
app/core/identity.py         CurrentUserDep: forwarded token -> Horilla /api/v1/mobile/home/
app/clients/horilla.py       Horilla REST API with the user's token; error mapping
app/tools/hr.py              allowlisted read-only HR calls, sensitive fields dropped
app/services/                intent rules (Phase 1), answer routing + Claude tool loop, replies, speech
app/llm/provider.py          the only module that imports the Anthropic SDK
app/tools/registry.py        the approved read-only Claude tools: schemas, validation, execution
app/prompts/system_v4.md     versioned system prompt (older versions kept); notes_v1.md for the chat notes
app/policies/                policy documents: read, chunk, index, hybrid search, versions, worker
app/services/context.py      what Claude is told about the earlier chat, and the token budget
app/services/memory.py       chat memory: read before a question, updated after the answer (docs/MEMORY.md)
app/db/                      SQLModel tables, async session (pool 5), repository, cleanup
app/api/routes/              /health, POST /v1/chat, POST /v1/voice, GET /v1/conversations/current, /v1/policies
migrations/                  Alembic, ai_assistant_db only (refuses horilla_db)
db/bootstrap.sql             one-time role + database provisioning
tests/conversation_eval/      fixed conversations for the chat memory, and their live run
tests/rag_eval/              fixed policy questions, retrieval and answer evaluation
sample_docs/                 the course handbooks, and synthetic documents for the tests
tests/voice_eval/             synthetic clip generator and transcription evaluation
docs/                        architecture, auth, database, API, tests, reports; VOICE_AND_CLAUDE.md; RAG.md
```
