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
- Server instructions (7.2): *Horilla HR tools for the employee who signed in. They show that person's own profile,
  leave balance and leave requests and nothing about anyone else. request_leave only prepares a leave request: nothing
  reaches Horilla until the employee opens the confirm link and clicks Confirm there, signed in to Horilla. No tool
  can approve, reject, cancel or delete leave.*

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
    S-->>C: OUR token: random, 11 h 55 min, for this server only (stored as a SHA-256 hash). No refresh token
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
  `/oauth/bridge/logout`, which ends every sign-in of that person), or 11 h 55 min.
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
| Sign-in | 11 h 55 min (Horilla token 12 h), no refresh | `MCP_SESSION_MINUTES` |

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

## request_leave (Phase 7.2)

Versions checked 16 Dec 2026: MCP specification **2026-07-28** (tools: annotations are hints that clients MUST treat as
untrusted unless the server is trusted; elicitation: form mode and URL mode, both still in 2026-07-28, sent in a
stateless server as an `input_required` result); ChatGPT developer docs, *Add custom MCP server*: "Write actions by
default require confirmation", ChatGPT reads `readOnlyHint` only, and says nothing about elicitation. The page that
lists each annotation with its default could not be reached; ours are set explicitly.

```text
ChatGPT / Claude ── tools/call request_leave {leave_type, start_date, end_date, reason} ──► hr-mcp :8200
                                                       │ token checked, hr.leave.request scope, limits
                                                       ▼
                          registry.request_leave ─► Actions.propose (Phase 6, in hr-mcp's process)
                                                       │ same open card for the same details? return it
                                                       ▼
                          graph: understand (no Claude: the details are structured) ─► check (dates, type,
                          working days, balance, overlap, with Maya's own Horilla token) ─► card + hash,
                          10-minute expiry, pause.                       NOTHING SENT TO HORILLA
                                                       │
         ◄── "Annual Leave, Mon 21 Dec to Tue 22 Dec, 2 working days, balance 12 → 10. Open <link> to confirm"
Maya's browser ── <HORILLA>/ai-assistant/mcp/confirm/<thread>/?card=<card id>  (Horilla login first)
                                                       │ bridge: GET hr-assistant /v1/actions/<thread> with HER token
                                                       │   (owner only: anyone else 403 + audit refused_not_yours)
                                                       ▼ shows the card: Confirm | Cancel   (CSRF, no framing)
Confirm ── bridge: POST /v1/actions/<thread> {card_id, hash, "yes"} = the panel's own press route
                                                       ▼ Phase 6: owner, hash, expiry, one claim, request key
                          send ─► Horilla POST /api/v1/leave/user-request/ with HER token ─► waiting for Jordan
Jordan approves in the panel (Phase 6). ChatGPT: list_my_requests → requested; get_leave_balance → 10.
```

**Input** (strict, `additionalProperties: false`): `leave_type` (default Annual Leave, ≤ 40 characters), `start_date`
(YYYY-MM-DD, required), `end_date` (YYYY-MM-DD, only for more than one day), `reason` (≤ 200 characters). No person,
id, role, URL, SQL or HTTP field; an identity key, an extra field, a number for a date, an impossible date or a long
reason is refused with one sentence and nothing is prepared.

**Output**: `{"status": "waiting_for_your_confirmation", "leave_type", "dates", "working_days", "balance": "12 → 10",
"confirm_url", "expires_at", "message"}` or `{"status": "not_opened", "message": <one question or reason>}`. Never the
person's name (a surname does not reach a model) and never the hash.

**Annotations**: `readOnlyHint: false` (so ChatGPT asks before running it), `destructiveHint: false`,
`idempotentHint: true` (the same details return the same card), `openWorldHint: false`.

**Scopes**: `hr.leave.read` (every call) and `hr.leave.request` (this tool). Both are listed in the resource metadata;
the MCP SDK lists only the required one there, so our own metadata route comes first. A sign-in with only
`hr.leave.read` gets "Sign in again and allow leave requests". The consent page names leave requests only when they
are asked for. The Agent SDK trial's internal token has `hr.leave.read` only, and its `can_use_tool` and PreToolUse
hook deny `request_leave` and log it.

**Without a Claude key** the Phase 6 actions are off (the panel offers none, so nobody could confirm a card), and
`request_leave` answers "Please use the Leave page in Horilla".

**The confirm design, and what was rejected**

| Option | Why not |
|---|---|
| Trust the client's own confirmation (ChatGPT's dialog) | It is the client's word, not Maya's: a client with the token, or a model talked into it, could send |
| MCP elicitation, form mode (the client shows Confirm) | Same: the "accept" comes back from the client; no proof Maya herself, signed in to Horilla, agreed |
| MCP elicitation, URL mode | Would carry the same link; ChatGPT does not document it, and Claude clients differ. The link in the answer works in every client; URL mode can be added later without changing the page |
| A second write tool `confirm_leave(card_id)` | The model could call it: the yes would again be the client's |
| Copy the Phase 6 checks into the MCP server | Two copies to keep the same; the panel and MCP cards could drift |

What we keep as proof: the click on a Horilla page, behind Horilla's login and CSRF, by the owner of the card, on the
exact card id and hash, within 10 minutes, claimed once; the audit has `proposed (mcp)`, `card_shown`, `repeated`,
`refused_not_yours:view`, `confirmed:yes`, `sending`, `sent`, `waiting`, `approved`, `recorded`.

## Remaining limitations

- **No "of 18".** Horilla does not show the yearly entitlement to an employee; we answer with what Maya may see.
- **Dynamic Client Registration only.** Deprecated in spec 2026-07-28 (supported ≥ 12 months); `mcp` 2.3.0 has no
  Client ID Metadata Documents yet. Any client on a loopback redirect may register; the consent page is the gate.
- **The MCP SDK's `/revoke` wants a `client_secret` field** even from a public client (an empty one is accepted).
- **The rate limit is per process.** One `hr-mcp` process today; several would need a shared counter.
- **Horilla tokens at rest.** `ai_assistant_db` holds, encrypted, the Horilla access tokens of people who clicked
  Authorise, for at most 12 hours. A Horilla access token stays valid in Horilla after logout until it expires
  (Horilla's own limitation); `hr-mcp` forgets it at once.
- **No refresh token:** a client signs in again after 12 hours (55 minutes until 17 Dec 2026: Codex kept an
  expired sign-in and never asked again, so a demo broke every hour).
- **A model can still word an answer badly.** Asked for Ravi's leave, Claude Code said it had no access but also
  showed Maya's own balance (no other person's data can come back; the wording is the model's). A line in the server
  instructions could steer it; not changed yet.
- **ChatGPT needs a public HTTPS address** and a Business, Enterprise or Edu plan; not done (MCP_DEMO.md).
- **Writes stay in the panel.** A write tool with a confirm step and the manager's approval is a later step.
- **The normal stack starts `hr-mcp` only with `COMPOSE_PROFILES=mcp`** in `hr-assistant/.env`.
