# Test report: Phase 1 integration (Option B)

> **Note, 6 Dec 2026 (later the same day):** the voice and Claude work re-ran the suites and wrote
> its results to the same evidence files (`evidence/unit.xml`, `integration_e2e.*`,
> `resilience.*`, `horilla_regression.txt`). Those files now hold the newer runs (124 unit, 43 live
> + 9 skipped, 9 + 1 resilience, 344 Horilla OK), not the numbers below; the earlier files were
> untracked and could not be kept. See [TEST_REPORT_VOICE_CLAUDE.md](TEST_REPORT_VOICE_CLAUDE.md).

Executed 6 Dec 2026 on the local Docker stack (Horilla 2.4.0 + seeded Northwind data). Re-run the same day
after ADR-002: hr-assistant has its **own PostgreSQL container** (`assistant-db`, private network), and
Horilla's PostgreSQL holds nothing of the assistant. Every number below comes from a real run; the raw
output is in `docs/evidence/`. Nothing is committed or pushed.

## 1. Summary

| Suite | Command | Result | Evidence |
|---|---|---|---|
| Unit (Horilla and DB mocked) | `uv run pytest` | **50 passed**, 0 failed | `evidence/unit.xml` |
| Live: integration, security, DB isolation, E2E | `uv run pytest -m "integration and not resilience"` | **30 passed**, 0 failed, 220 s | `evidence/integration_e2e.xml`, `.txt` |
| Resilience (stops/pauses dev containers, restores them) | `uv run pytest -m resilience` | **8 passed**, 0 failed, 292 s | `evidence/resilience.xml`, `.txt` |
| Bridge (Django, inside `web`) | `docker compose exec -T web python manage.py test ai_assistant` | **14 OK** | run log in this session |
| Horilla regression (`horilla_api`, `leave`, `employee`, `ai_assistant`) | see §4 | **334 OK**, 396 s | `evidence/horilla_regression.txt` |
| Lint | `uv run ruff check .` | clean | |

Live tests check content, not only status codes: each answer is compared with what Horilla's own API
returns for the same user's token (leave balances, requests, job, team), identity is compared with
`/api/v1/mobile/home/`, and stored rows are read back from `ai_assistant_db` on the assistant's own server.

## 2. Mandatory test table (implementation brief §8)

| # | Test case | Expected | Test(s) | Result |
|---|---|---|---|---|
| 1 | Existing baseline tests | still pass | the 7 pre-existing hr-assistant tests are inside the 50 unit tests; bridge tests 14 OK | **Pass** |
| 2 | Single sign-on | panel opens without a second login | `test_sso_widget_present_and_no_token_in_page`; E2E `test_employee_maya` (web login only, then panel answers) | **Pass** |
| 3 | Identity validation | FastAPI sees the real Horilla user | `test_identity_is_the_session_user` (employee id equals `/mobile/home/` for the session user) | **Pass** |
| 4 | Employee access, Maya | only her own HR data | `test_maya_gets_her_real_leave_balance`, `test_maya_profile_matches_horilla`, `test_maya_leave_requests_match_horilla`; E2E `test_employee_maya` | **Pass** |
| 5 | Manager access, Jordan | his team's data | `test_jordan_sees_team_leave_maya_does_not`, `test_jordan_team_members_match_horilla`; E2E `test_manager_jordan` | **Pass** |
| 6 | HR access, Priya | within her effective permissions | `test_priya_hr_sees_all_requests`; E2E `test_hr_priya` | **Pass** |
| 7 | Administrator access | within actual admin permissions | E2E `test_administrator` (temporary in-process session for the existing superuser, deleted afterwards; no password used) | **Pass** |
| 8 | Cross-user access | refused | `test_cross_user_lookup_denied_for_maya_allowed_for_jordan`, `test_other_company_is_invisible` | **Pass** |
| 9 | Real API communication | real HR data from Horilla | rows 4-6 compare every answer with Horilla's API for the same token | **Pass** |
| 10 | API-only data access | HR data only through Horilla APIs | `test_assistant_credentials_cannot_reach_horilla_db` (the assistant's login does not exist on Horilla's server); code has no Horilla DB URL | **Pass** |
| 11 | Missing JWT | rejected | `test_direct_access_without_secret_or_token_rejected`; unit `test_identity.py` | **Pass** |
| 12 | Invalid JWT | rejected | `test_invalid_and_expired_jwt_rejected` | **Pass** |
| 13 | Expired JWT | rejected | `test_invalid_and_expired_jwt_rejected` (token minted with past expiry) | **Pass** |
| 14 | Logout behaviour | verified | `test_logout_ends_bridge_access_but_issued_jwt_lives_until_expiry`: after web logout the bridge refuses; an already-issued access JWT stays valid until expiry (Horilla design, limitation L2) | **Pass** (limitation documented) |
| 15 | Permission changes | enforced | `test_permission_change_is_enforced_immediately`: Maya given HR Manager (group + company assignment) sees team leave at once; revoked, refused again | **Pass** |
| 16 | Deactivated employee | prevented | `test_deactivated_employee_is_rejected` (Leo deactivated, then restored) | **Pass** |
| 17 | Forged identity or role | rejected | `test_forged_identity_rejected` (extra `employee_id`/`role` → 422; `X-Employee-Id`/`X-Role` headers ignored) | **Pass** |
| 18 | Direct FastAPI access | cannot bypass auth | `test_direct_access_without_secret_or_token_rejected` | **Pass** |
| 19 | Prompt injection | restricted data stays inaccessible | `test_salary_and_injection_refused`; unit `test_salary_is_refused_without_reading_hr_data` | **Pass** |
| 20 | Token confidentiality | JWT not in browser responses or logs | `test_sso_widget_present_and_no_token_in_page`, `test_tokens_never_in_responses_or_logs` (page HTML, bridge responses, container logs, DB rows) | **Pass** |
| 21 | Conversation persistence | stored correctly | `test_conversation_persisted_and_isolated`, `test_history_is_json_and_ordered` | **Pass** |
| 22 | Conversation isolation | no access to others' history | `test_conversation_persisted_and_isolated` (no id parameter exists; each user sees only own rows) | **Pass** |
| 23 | Database credentials | FastAPI credentials cannot reach Horilla DB | `test_assistant_credentials_cannot_reach_horilla_db` (login rejected, role absent there), `test_assistant_role_privileges`, `test_horilla_cannot_reach_assistant_db` (reverse direction) | **Pass** |
| 24 | Database migrations | only the assistant DB | `test_migrations_live_only_in_assistant_db`; Alembic runs in the `migrate` service on the assistant's own network; `migrations/env.py` refuses `horilla_db` | **Pass** |
| 25 | Horilla schema integrity | schema and migration files unchanged | stable schema fingerprint `e55457052c4ea607` before and after; `django_migrations` 328 before and after; Git diff of migration dirs empty (§5) | **Pass** |
| 26 | DB transaction failure | handled, rolled back | `test_transaction_rolls_back_on_failure`; unit repository tests | **Pass** |
| 27 | Horilla API timeout | controlled error | `test_horilla_timeout_gives_controlled_error` (web container paused → 503 sentence) | **Pass** |
| 28 | Horilla API unavailable | graceful | `test_horilla_unavailable_gives_controlled_error` (web stopped → 503 sentence, assistant `/health` 200) | **Pass** |
| 29 | FastAPI stopped | Horilla keeps working | `test_fastapi_stopped_horilla_keeps_working` (login, pages, API answer; panel says unavailable) | **Pass** |
| 30 | Assistant DB unavailable | Horilla operational | `test_assistant_database_unavailable` (container `assistant-db` stopped, then started: chat answers with `history_saved=false`, Horilla login, pages and API work, Horilla's DB untouched) | **Pass** |
| 31 | LLM provider unavailable | Horilla unaffected | `test_no_llm_dependency_in_phase_1`: Phase 1 has no LLM call, so there is no provider to fail; verified that answers work with no API key (6 Dec 2026: replaced for Phase 2 by `test_llm_dependency_confined_to_the_provider`, see TEST_REPORT_VOICE_CLAUDE.md) | **Pass (N/A by design)** |
| 32 | Docker restart | both start without IDE | `test_docker_restart_without_ide` (`docker compose restart` of both stacks, then a real answer) | **Pass** |
| 33 | Missing configuration | clear error | `test_missing_configuration_is_reported_clearly`; unit `test_config.py` | **Pass** |
| 34 | Regression testing | Horilla unaffected | Horilla's own suites `horilla_api`, `leave`, `employee`, `ai_assistant` (§4) | **Pass** (334 OK) |

Also run (not in the table): `test_pool_is_bounded_under_load` (60 chats, 30 at a time: at most 5
`ai_assistant` connections in `pg_stat_activity`, at least 55 answered 200, Horilla login under 5 s meanwhile), `test_horilla_api_answers_quickly_meanwhile`,
`test_horilla_cannot_reach_assistant_db` (no `ai_assistant_db` on Horilla's server; Horilla's web container
cannot resolve or connect to `assistant-db`).

## 3. Security and database isolation

| Check | Observed |
|---|---|
| Servers | two PostgreSQL 16 containers: `horilla-hr-db-1` (Horilla) and `hr-assistant-assistant-db-1` (assistant, volume `assistant-pgdata`) |
| `ai_assistant` role | on the assistant's server only: NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOREPLICATION, connection limit 10, statement timeout 5 s |
| Horilla's server | roles: `horilla_user` only; databases: `horilla_db`, `postgres` (as before the project). `horilla_db` CONNECT for PUBLIC restored |
| Assistant tables | `conversation`, `message`, `alembic_version`, owned by `ai_assistant`, revision `0001`; 6 conversations / 504 messages carried over |
| Reverse direction | Horilla cannot reach the assistant's data: other server, other network (`assistant`, internal). Old blocker B1 closed |
| Known gap (L7) | the app container is on Horilla's network (to call `web:8000`) and could open TCP to Horilla's `db:5432`; it has no login there |
| Network | assistant port published on `127.0.0.1:8100` only; neither Postgres is published |
| Secrets | in gitignored `.env` files only; none in code, compose files or docs |

## 4. Horilla regression

Command (inside the running `web` container, Django test runner creates and drops its own test database):

```powershell
cd D:\Py\ai-eng-hr-retail-system\horilla-hr
docker compose exec -T web python manage.py test horilla_api leave employee ai_assistant --noinput
```

Result: **Ran 334 tests, OK** (0 failures, 0 errors), with the bridge in place and the assistant
running: 396 s on the first run, 389 s again after the ADR-002 switch-over and clean-up. The test database was dropped afterwards (no `test_%` database left in Postgres).
Raw lines: `evidence/horilla_regression.txt`.

## 5. Git baseline comparison (against `4238e62`, BASELINE.md)

`git diff --stat 4238e62 -- horilla-hr` (tracked files):

```text
 horilla-hr/docker-compose.yml                 | 4 ++++
 horilla-hr/horilla/settings/base.py           | 7 +++++++
 horilla-hr/horilla/urls.py                    | 1 +
 horilla-hr/horilla_theme/templates/index.html | 3 +++
 horilla-hr/templates/index.html               | 3 +++
 5 files changed, 18 insertions(+)
```

Untracked: `horilla-hr/ai_assistant/` (the bridge app; no `models.py` tables, no `migrations/` folder).

| Must stay unchanged | Check | Result |
|---|---|---|
| Django models | changed paths matching `models` | 0 |
| Migration files | changed or new paths under any `migrations/` | 0 |
| Database schema | stable fingerprint of `horilla_db` (`pg_dump -s --no-owner`, `\restrict` lines removed) | `e55457052c4ea607` before the project, after the first run, and again after the ADR-002 clean-up |
| Applied migrations | rows in `django_migrations` | 328 before and after |
| HR business logic, APIs, auth, permissions | changed paths under `base/`, `leave/`, `employee/`, `horilla_api/`, `horilla_auth/` | 0 |

The only Horilla changes are the approved ones: the bridge app, its widget include in the two base
templates, one URL line, and the settings/compose entries the bridge needs.

## 6. Side effects of the test runs (all reverted)

- Signed in as the seeded synthetic users (Maya, Jordan, Priya, Leo, Sam, Ravi).
- Leo: refresh token blacklisted; account deactivated, then restored.
- Maya: HR Manager granted, then revoked.
- Dev containers stopped, paused and restarted; all healthy afterwards.
- `ai_assistant` set NOLOGIN, then restored (first run); `assistant-db` stopped and started (ADR-002 run).
- ADR-002 switch-over: old `ai_assistant_db` dumped to `hr-assistant/db/backup/` (gitignored), data copied to
  the new server, then `ai_assistant_db` and role `ai_assistant` dropped from Horilla's server and
  `GRANT CONNECT ON DATABASE horilla_db TO PUBLIC` restored.
- Admin in-process session created and deleted.
- A local `uvicorn --reload` on port 8100 (from the IDE terminal) was stopped so the container could bind.
- The shared secret was regenerated.

## 7. Reproduce

See `hr-assistant/README.md` ("Start everything", "Database", "Tests").
