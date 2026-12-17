# ADR-010: How an MCP client signs in as the employee

**Status:** accepted at stop 1 of prompt 7.1 (16 Dec 2026). **Context:** Phase 7 puts two read-only HR tools behind
an MCP server. Claude Code, Claude Desktop or ChatGPT must read Maya's leave **with Maya's own Horilla rights**.

## Constraints

- The MCP authorization rules (2026-07-28): the server is an OAuth 2.1 resource server; tokens are bound to it
  (RFC 8707); PKCE; it **must not pass a client's token through** to another service.
- Horilla has no OAuth server, only its web login (session) and a JWT login API. Its core, database, login and
  permissions must not change; nothing is written to `horilla_db`.
- No admin or service account for Horilla: Horilla checks every permission, as in every phase.

## Decision

A small OAuth authorization server **inside the MCP service** (`hr-mcp`), with its state in the **assistant's own
database**, and the consent step in **our existing bridge** after Horilla's normal login:

1. The client registers and opens `/authorize` (PKCE S256, `resource` = this server's `/mcp`). The request is kept
   10 minutes and the browser goes to `horilla/ai-assistant/mcp/authorize/`.
2. Horilla's own `login_required`; the page shows the app, what it may read and where the answer goes. Maya clicks
   **Authorise access** (CSRF-protected, cannot be framed).
3. The bridge mints a 60-minute Horilla access token **for `request.user` only** (exactly what it already does for
   the chat panel, with 5 minutes) and posts it server-to-server, with the shared secret, to `hr-mcp`. `hr-mcp`
   asks Horilla who it is (`/api/v1/mobile/home/`), and issues a one-time code.
4. `/token` swaps code + PKCE verifier for **our** token: random, 11 h 55 min (55 minutes before 17 Dec 2026), bound to `hr-mcp`'s `/mcp`, stored as
   a hash. Maya's Horilla token is stored encrypted next to it and used only by `hr-mcp` to call Horilla as her.
5. Revoke, Horilla logout (bridge signal) or expiry end access. No refresh token: after an hour she signs in again.

## Rejected

| Option | Why not |
|---|---|
| Pass the client's token to Horilla (or accept a Horilla JWT from the client) | Token passthrough: forbidden by the MCP rules; the client would hold a Horilla credential; no audience binding |
| Admin or service account, filter by employee id in our code | Horilla would no longer check permissions; one bug and Maya reads Ravi. Explicitly forbidden |
| The MCP server asks for Maya's password and calls `/api/v1/auth/login/` | Teaches people to type their HR password into a third-party page; the server would handle passwords |
| A full OAuth server inside Horilla (Django, e.g. django-oauth-toolkit) | Needs new tables and migrations in `horilla_db` and new settings in Horilla's core |
| Keep a Horilla **refresh** token in `hr-mcp` | 30-day lifetime; creating one writes to Horilla's `token_blacklist` tables |
| A bridge endpoint that mints a Horilla token whenever `hr-mcp` asks | Anyone with the shared secret could get a token for any person who is not there: a service account in disguise. Our bridge mints only at the person's own click |
| A separate identity server (Keycloak) in front of Horilla | A whole new service and a second login for two read-only tools |

## Consequences

- `ai_assistant_db` holds Horilla access tokens of people who clicked Authorise, encrypted, for at most 12 hours.
  A leak of the database **and** the shared secret could read their leave until those tokens expire.
- The shared secret now also lets the bridge hand over a token at a click, and lets hr-assistant swap the token of
  the person it is answering for a 5-minute MCP token (the Agent SDK trial). It still gives no way to act as
  somebody who is not taking part.
- Horilla logout ends MCP access through our signal; a Horilla *access* token already handed to `hr-mcp` stays valid
  in Horilla itself until it expires (Horilla limitation RC-7d), but `hr-mcp` forgets it at once.
- Dynamic Client Registration is deprecated in the 2026-07-28 spec (supported ≥ 12 months). Client ID Metadata
  Documents need SDK support that `mcp` 2.3.0 does not have yet.

## Update for Phase 7.2 (request_leave), 16 Dec 2026

- A second scope, `hr.leave.request`, for the one write tool. `hr.leave.read` stays required for every call, so a
  token is never write-only; a read-only sign-in cannot prepare a request and is told to sign in again. Both scopes
  are in the protected resource metadata (our route before the SDK's, which lists only the required scope) and in
  the authorization server metadata. Unknown scopes (`hr.leave.approve`) are refused at `/authorize`.
- The consent page says "Prepare leave requests for you: nothing is sent until you click Confirm on a Horilla page"
  only when that scope is asked for.
- The MCP token is still never the proof of consent for a write. The confirm page in Horilla is: Horilla's login,
  CSRF, the card's owner, its id and hash, its expiry, one claim (docs/MCP.md, *request_leave*).
- The Agent SDK's internal token keeps `hr.leave.read` only.
