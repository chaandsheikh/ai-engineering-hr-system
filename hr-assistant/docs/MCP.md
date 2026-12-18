# The Horilla MCP server (Phase 7)

Three read-only HR tools behind one MCP server, so that Claude Code, Claude Desktop, ChatGPT or another agent can read
**the signed-in person's own leave** with that person's own Horilla rights, without copying any HR code.

Versions used (checked 15–16 Dec 2026): MCP specification **2026-07-28** (stateless, OAuth 2.1 authorization),
official Python SDK **`mcp` 2.3.0** (2 Oct 2026; v2 renamed `FastMCP` to `MCPServer`, which we do not use, see
below), Claude Agent SDK **`claude-agent-sdk` 0.2.195** (bundles the Claude Code CLI 2.1.x).

## One tool layer, two adapters

```text
app/tools/registry.py   the ONE tool layer: validate(), run(); each HR tool written once
   ├─ app/services/assistant.py   direct path: our own Claude loop (Phases 2-6), registry.execute()
   └─ app/mcp/server.py           MCP adapter: the same validate() and run(), MCP names and schemas
```

`tests/test_mcp.py::test_1_*` proves both return exactly the same data for Maya, Jordan and Ravi.

## The tools

| MCP tool | Shared tool | Input | Output (structured content, with an output schema) |
|---|---|---|---|
| `get_leave_balance` | `get_my_leave_balance` | `{}` | `{"balances": [{"leave_type": str, "available_days": number}]}` |
| `get_my_profile` | `get_my_profile` | `{}` | `{"job", "department", "manager", "location", "joined"}` (strings or null). No name, pay, bank or contact data: like the panel, a surname never reaches a model |
| `list_my_requests` | `get_my_leave_requests` | `{}` | `{"requests": [{"leave_type", "start_date", "end_date", "days", "status"}], "truncated": bool}` (newest first, at most 20) |

Input schema of both, exactly: `{"type": "object", "properties": {}, "additionalProperties": false}`.
Annotations: `readOnlyHint: true`, `destructiveHint: false`, `idempotentHint: true`, `openWorldHint: false`.
No tool takes an employee id, a name, a role, a URL, SQL or anything HTTP: **who** is always the verified token.

Descriptions (read by the model, reviewed like code: they say what comes back and nothing the model should do):

- `get_leave_balance`: *Remaining leave days per leave type for the signed-in employee, as Horilla reports them.
  Takes no input. Read-only.*
- `list_my_requests`: *The signed-in employee's own leave requests: leave type, start and end date, days and status,
  newest first, at most 20. Takes no input. Read-only: it cannot create, change or cancel a request.*
- Server instructions: *Read-only Horilla HR tools for the employee who signed in. They show that person's own leave
  balance and leave requests and nothing about anyone else. They cannot request, approve, cancel or change leave:
  leave requests are made in the AI assistant panel inside Horilla, where a confirm card asks first.*

**Not "12 of 18".** Horilla does not show the yearly entitlement (18) to Maya: `/leave/available-leave/` returns
`available_days` and `total_leave_days` = available + carried forward, and `/leave/leave-type/` hides `total_days`
from an employee (checked 16 Dec 2026). With her own rights we can say **12**; we do not hard-code 18.

**The annual leave policy as a resource: not in this phase.** Which handbook applies depends on the person's
company, office and contract, and policy answers go through the search with citations checked by our code. A fixed
resource would hand a model the wrong office's text, without citations. A per-person, read-only policy resource is a
later step.

## One call, from the second client to Horilla and back

```mermaid
sequenceDiagram
    autonumber
    actor M as Maya
    participant C as Claude Code / Desktop (MCP client)
    participant S as hr-mcp :8200 (MCP server + OAuth)
    participant B as Horilla bridge (consent page)
    participant H as Horilla API
    C->>S: POST /mcp (no token)
    S-->>C: 401, WWW-Authenticate: resource_metadata=.../.well-known/oauth-protected-resource/mcp
    C->>S: metadata, POST /register, GET /authorize (PKCE S256, resource=http://localhost:8200/mcp)
    S-->>M: browser to Horilla /ai-assistant/mcp/authorize/?request=...
    M->>B: Horilla login (if needed), then "Authorise access"
    B->>B: mint a Horilla token for Maya (60 min), the same way the chat panel does
    B->>S: POST /oauth/bridge/approve (shared secret, Maya's Horilla token)
    S->>H: GET /api/v1/mobile/home/ (Maya's token): who is this?
    H-->>S: employee 25, Maya Collins
    S-->>M: browser back to the client: ?code=...&state=...&iss=http://localhost:8200
    C->>S: POST /token (code + PKCE verifier)
    S-->>C: OUR token: random, 55 min, for this server only (stored as a SHA-256 hash). No refresh token
    C->>S: tools/call get_leave_balance {} + Bearer our token
    S->>S: check token (hash, expiry, resource, not revoked), rate limit, input = {}
    S->>H: GET /api/v1/leave/available-leave/ (Maya's own Horilla token)
    H-->>S: Maya's rows only (Horilla checks the permission)
    S->>S: audit line "Maya Collins / get_leave_balance / ok"
    S-->>C: {"balances": [{"leave_type": "Annual Leave", "available_days": 12}, ...]}
    C-->>M: "You have 12 days of Annual Leave left."
```

## Sign-in design

See [ADR-010](ADR-010-mcp-sign-in.md) for the decision and what was rejected. In short:

- **Authorization server:** in `hr-mcp` itself (the MCP SDK's `/authorize`, `/token`, `/register`, `/revoke` and
  metadata routes, our provider `app/mcp/auth.py`). Its state lives in the assistant's own database
  (`mcp_client`, `mcp_pending`, `mcp_code`, `mcp_token`, `mcp_audit`, migration 0005), never in `horilla_db`.
- **Consent page:** in our bridge (`horilla-hr/ai_assistant/mcp_views.py`): `login_required` (Horilla's own login),
  CSRF on the buttons, `X-Frame-Options: DENY`, no cache. It shows the app's name, what it may read and where the
  answer goes.
- **Tokens:** our token is bound to `http://<host>:8200/mcp` (RFC 8707, checked with `validate_token_resource=True`,
  needed since CVE-2026-116684). Codes are single use (`DELETE ... RETURNING`), 5 minutes; requests 10 minutes.
  PKCE S256 only. `iss` in the answer (RFC 9207).
- **No token passthrough.** The client's token never leaves `hr-mcp`. Horilla receives the person's own Horilla
  token, minted for them by the bridge at their click and kept encrypted (Fernet, key derived from the shared
  secret with its own label) next to our token's hash.
- **Ending access:** `/revoke` (the app signs out), Horilla logout (the bridge's logout signal calls
  `/oauth/bridge/logout`, which ends every sign-in of that person), or 55 minutes.
- **Registration:** Dynamic Client Registration (deprecated in 2026-07-28 but supported for at least 12 months;
  Claude Code uses it). Redirects only to `http://localhost`/`127.0.0.1`, or an address in `MCP_ALLOWED_REDIRECTS`
  (for ChatGPT: `https://chatgpt.com/connector_platform_oauth_redirect`). Client ID Metadata Documents are not
  offered: the MCP SDK 2.3.0 has no support for them yet.

## Limits on every call

| Limit | Value | Setting |
|---|---|---|
| Input size | 1 KiB of arguments (and a 64 KiB request body) | `MCP_MAX_INPUT_BYTES` |
| Input shape | `{}` only: anything else refused before Horilla is asked | (code) |
| Timeout | 5 s for the Horilla calls of one tool | `MCP_TOOL_TIMEOUT_SECONDS` |
| Results | at most 20 requests, `truncated: true` when cut | (code) |
| Rate | 30 calls per person per minute (per process) | `MCP_CALLS_PER_MINUTE` |
| Sign-in | 55 minutes, no refresh | `MCP_SESSION_MINUTES` |

Errors are one short sentence (`MESSAGES` in `app/mcp/server.py`): never a token, a stack trace or another person's
data. Every call writes one audit line (table `mcp_audit` and the log): who, which tool, when, the outcome, the
time it took. No message text, no arguments, no token.

## Run it

```powershell
# hr-assistant/.env: COMPOSE_PROFILES=mcp (see .env.example)
docker compose up -d --build
curl http://localhost:8200/health
```

The test copy of the independent evaluator starts it too, on `127.0.0.1:8201` (`compose.assistant.yaml`), so it
cannot collide with the normal stack. A local stdio check with your own token: `HORILLA_TOKEN=... uv run python -m
app.mcp.stdio` (never deployed).

Connect only to servers you reviewed: this one is ours, and its tools and descriptions are pinned in
`tests/test_mcp.py::test_5_*`.

## Remaining limitations

- **No "of 18".** Horilla does not show the yearly entitlement to an employee; we answer with what Maya may see.
- **Dynamic Client Registration only.** Deprecated in spec 2026-07-28 (supported ≥ 12 months); `mcp` 2.3.0 has no
  Client ID Metadata Documents yet. Any client on a loopback redirect may register; the consent page is the gate.
- **The MCP SDK's `/revoke` wants a `client_secret` field** even from a public client (an empty one is accepted).
- **The rate limit is per process.** One `hr-mcp` process today; several would need a shared counter.
- **Horilla tokens at rest.** `ai_assistant_db` holds, encrypted, the Horilla access tokens of people who clicked
  Authorise, for at most 60 minutes. A Horilla access token stays valid in Horilla after logout until it expires
  (Horilla's own limitation); `hr-mcp` forgets it at once.
- **No refresh token:** a client signs in again after 55 minutes.
- **A model can still word an answer badly.** Asked for Ravi's leave, Claude Code said it had no access but also
  showed Maya's own balance (no other person's data can come back; the wording is the model's). A line in the server
  instructions could steer it; not changed yet.
- **ChatGPT needs a public HTTPS address** and a Business, Enterprise or Edu plan; not done (MCP_DEMO.md).
- **Writes stay in the panel.** A write tool with a confirm step and the manager's approval is a later step.
- **The normal stack starts `hr-mcp` only with `COMPOSE_PROFILES=mcp`** in `hr-assistant/.env`.
