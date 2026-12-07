# Horilla API mapping

Every Horilla interface the assistant may call. **Verified** means a request with a real token for that
role returned the result shown, on 5 Dec 2026, Horilla 2.4.0, seeded Northwind data.
Roles: Maya and Ravi (`employee`), Jordan (`manager` of Maya, Leo, Aisha), Priya (`hrexec`, HR Manager group),
Sam (`employee`, other company). The superuser was not probed.

## 1. Mapping

| FastAPI use | Horilla endpoint | Method | Purpose | Who gets data (verified) | Data used | Status |
|---|---|---|---|---|---|---|
| identity (every request) | `/api/v1/mobile/home/` | GET | who is the token's user | everyone: own `employee.id`, `name`, `role`, `permissions` | id, name, role, permission flags | **Verified** 200 for all five |
| intent `my_leave_balance` | `/api/v1/leave/available-leave/` | GET | own leave balances | own rows only (Maya 2, Sam 1) | leave type name, available days | **Verified** |
| intent `my_leave_requests` | `/api/v1/leave/user-request/` | GET | own leave requests | own rows only (Maya 2 approved, Ravi 1) | type, dates, days, status | **Verified** |
| intent `team_leave_requests` | `/api/v1/leave/request/` | GET | requests the user may approve or oversee | Jordan 200 (his team), Priya 200 (all); Maya/Ravi/Sam **403** | employee name, type, dates, status | **Verified** |
| intent `my_profile` | `/api/v1/employee/employees/{own id}/` | GET | own job, department, manager | own record 200; another employee: Maya→Jordan **403**, Sam→Jordan **404** (other company) | job position, department, manager name | **Verified** |
| intent `my_work_info` | `/api/v1/employee/employee-work-information/` | GET | work details | Maya 1 row (own), Jordan 4 (team, **with `basic_salary`**), Priya 10 | job, department, location, joining date. **`basic_salary` dropped** unless a salary intent is approved | **Verified** |
| (Option A widget, not FastAPI) | `/api/v1/auth/login/` | POST | get the user's JWT | any valid user; throttle 12/min, axes lockout | access, refresh, employee, capabilities | **Verified** |
| (Option A widget) | `/api/v1/auth/refresh/` | POST | rotate tokens | holder of a valid refresh token | access, refresh | Source-verified, not probed |
| (Option A widget) | `/api/v1/auth/logout/` | POST | blacklist the refresh token | token holder | none | **Verified** (access still valid after) |
| `/ready` | `/health/` | GET | liveness of Horilla | no auth | status code | **Verified** 200 (with `Host: localhost:8000`) |

## 2. How each call is made

- **Construction:** one shared `httpx.AsyncClient` (created in the app lifespan), `base_url=HORILLA_BASE_URL`,
  `headers={"Host": HORILLA_HOST_HEADER}`, timeouts connect 3 s / read 10 s, no retries on non-idempotent
  calls (all calls here are GET; one retry on connect error only).
- **Credentials:** `Authorization: Bearer <the user's token>` per request, never stored, never logged.
  Requests built with `client.get(path, headers=...)`; paths come from code constants, and the only
  path parameter (`{own id}`) comes from `/mobile/home/`, never from the user or the LLM.
- **Permissions:** enforced by Horilla. The assistant adds the allowlist: an intent maps to exactly one
  endpoint. Horilla 403 or 401-with-`message` becomes a polite refusal; 401 `token_not_valid` becomes HTTP 401.
- **Validation:** each response is parsed into a small Pydantic model holding only the fields in column
  "Data used". Unknown or missing fields → 502 "unexpected answer from Horilla", logged with status only.
- **Errors and timeouts:** connect error / timeout → 503 "HR system unavailable"; 5xx → 503; 404 → "not found".
- **Before the LLM (Phase 2):** only the reduced model goes into the prompt. No emails, phone numbers,
  bank fields or salaries unless an approved intent needs them.
- **Persistence:** nothing from Horilla is stored except what ends up in the assistant's own reply text
  inside `message.content` (e.g. "You have 12 days left"). Retention 30 days (DATABASE_DESIGN.md §9).

## 3. Interfaces that exist but are not used

| Endpoint | Why not |
|---|---|
| `/api/v1/employee/list/employees/` | returns every colleague's name and email to any employee (verified for Maya: 10 rows). A directory is not in scope |
| `/api/v1/payroll/payslip/` | returns 200 with 0 rows for everyone (no payslips in the seed). Possible later "my payslip" intent, not in Phase 1 |
| `/api/v1/attendance/my-attendance/` | works (200, 0 rows in the seed). Candidate intent once attendance data exists |
| `/api/v1/base/departments/` | 401 `{"message":"No permission"}` for everyone except Priya |
| `/api/v1/employee/employee-bank-details/{id}/` | 302 redirect to the web login for JWT callers: not an API in practice |
| all `POST/PUT/DELETE` (apply leave, approve, clock in ...) | the integration stays **read-only** (§9 of the brief) |

## 4. Limitations (documented, no Horilla change made)

| Need | Limitation | Alternative |
|---|---|---|
| "Do I have enough leave for Christmas?" (Phase 2) | `/api/v1/leave/holiday/` and `/leave/company-leave/` are **403** for employees and managers (verified) | (a) count calendar weekdays and say "public holidays not counted"; (b) the user's own HR contact answers; (c) a holiday list in the assistant's config, maintained by HR (data duplication, small and public). Decision needed in Phase 2 |
| Superuser / "admin" behaviour | not probed (personal password) | needs a test superuser account, see TEST_PLAN.md |
| Salary questions | Horilla lets managers see their team's `basic_salary` | approve or refuse a salary intent; default in this plan: **no salary intent** |
| Instant revocation of access tokens | not supported by Horilla (logout blacklists refresh only) | Option B's 5-minute tokens, or accept ≤ 60 min (Option A) |

## 5. Implemented mapping (6 Dec 2026)

Every row was exercised against the running Horilla with real tokens (TEST_REPORT.md).
FastAPI receives the token from the bridge as `X-Horilla-Token` (after `X-Assistant-Secret`) and sends it
to Horilla as `Authorization: Bearer`. All calls are `GET`. Horilla enforces permissions; the assistant
maps 401 `token_not_valid` → 401, 403 or 401-with-`message` → refusal sentence, 404 → refusal,
timeout/connect/5xx/302/non-JSON → 503.

| FastAPI endpoint / intent | Horilla endpoint | Auth | Who gets data (Horilla's rule) | Response fields kept | Tests |
|---|---|---|---|---|---|
| every protected call (identity) | `GET /api/v1/mobile/home/` | user JWT | everyone, own record | `employee.id`, `name`, `capabilities.role`, `capabilities.permissions` | unit `test_identity.py`; live `test_identity_is_the_session_user`, `test_invalid_and_expired_jwt_rejected`, `test_deactivated_employee_is_rejected` |
| `POST /v1/chat` · `my_leave_balance` | `GET /api/v1/leave/available-leave/` | user JWT | own rows | leave type name, available days | `test_maya_gets_her_real_leave_balance`, E2E all roles |
| `POST /v1/chat` · `my_leave_requests` | `GET /api/v1/leave/user-request/` | user JWT | own rows | type, dates, days, status | `test_maya_leave_requests_match_horilla` |
| `POST /v1/chat` · `team_leave` | `GET /api/v1/leave/request/` | user JWT | manager: team; HR: all; employee: **403** | employee name, type, dates, days, status | `test_jordan_sees_team_leave_maya_does_not`, `test_priya_hr_sees_all_requests`, `test_permission_change_is_enforced_immediately` |
| `POST /v1/chat` · `my_profile`, `my_team`, colleague | `GET /api/v1/employee/employee-work-information/` | user JWT | employee: self; manager: team; HR: all | job, department, manager name, location, joining date (**salary, email, phone dropped**) | `test_maya_profile_matches_horilla`, `test_jordan_team_members_match_horilla`, `test_cross_user_lookup_denied_for_maya_allowed_for_jordan` |
| names for the above | `GET /api/v1/employee/list/employees/` | user JWT | Horilla lists colleagues' names to employees of the same company | first and last name only, used to label rows the work-info call already allowed and to recognise a name in a question | `test_other_company_is_invisible` |
| `POST /v1/chat` · salary, payroll, bank | none | n/a | refused before any HR call | none | `test_salary_is_refused_without_reading_hr_data`, `test_salary_and_injection_refused` |
| `GET /v1/conversations/current` | `GET /api/v1/mobile/home/` only | user JWT | own conversation (assistant DB) | n/a | `test_conversation_persisted_and_isolated` |
