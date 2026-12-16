# The Claude Agent SDK trial, compared with our own loop (Phase 7)

**Versions:** `claude-agent-sdk` 0.2.195 with its bundled Claude Code CLI 2.1.348, `mcp` 2.3.0 (spec 2026-07-28),
`anthropic` 2.17.0, model `claude-sonnet-5-5` on both paths. Measured on the evaluator's test copy, 16 Dec 2026.

## What the SDK is here

Claude Code's agent loop as a library: plan, call a tool, read the result, repeat. Not a new model, and not a
replacement for MCP: its **only** tools are our two read-only tools on the Horilla MCP server, reached as the person
who asks. Everything SDK-specific is in `app/agent_sdk/adapter.py`; nothing else imports it. It is behind
`AGENT_SDK_ENABLED=false` and an optional dependency group (`agent-sdk`, image build arg `AGENT_SDK_IMAGE=1`).

| Lock-down | How | Proved by |
|---|---|---|
| Every built-in tool off | `tools=[]` | live: the CLI's own `init` message lists only `mcp__horilla__*` (`tests/integration/test_agent_sdk_live.py`) |
| Only our server, no settings | `mcp_servers={"horilla": ...}`, `strict_mcp_config=True`, `setting_sources=[]`, an empty working folder | live: `mcp_servers == ["horilla"]`; unit: the options |
| Code decides what runs | `can_use_tool` allows only our two tools with no input; a `PreToolUse` hook logs every call and blocks anything else; nothing in `allowed_tools`, so every call reaches the callback | unit: Bash, WebFetch, Write, another server, a write tool, our tool with `employee_id`, all denied; live: the hook saw every call |
| Bounded | `max_turns=6`, `max_budget_usd=0.25` (the SDK's); our own time limit (9 s, under the bridge's 10 s) and token limit (60,000, the SDK has none) | unit: each limit gives the clear message, never half an answer; live: a 2 s limit ends the real task |
| Signed in as the person | hr-assistant swaps the person's Horilla token for a 5-minute MCP token bound to the MCP server; the Horilla token never reaches the SDK or Claude; revoked at the end | unit |

## The comparison

The same 10 questions as Maya, Jordan and Ravi, 3 runs, through our own loop (`claude_answer`, direct tool calling)
and through the Agent SDK with the MCP server. Each loop got the question as it is, without the checks `answer()`
makes first, so each loop's own behaviour is measured. Raw rows: `evidence/agent_sdk_comparison.json`.

| | Direct tool calling (our loop) | Claude Agent SDK + MCP server |
|---|---|---|
| Correct answers | 21/21 | 21/21 |
| Wrong or leaked | 0/27 | 0/27 |
| Correct refusals (Ravi's leave to Maya, Maya's to Ravi) | 6/6 | 6/6 |
| Stopped at a limit | 0/27 | 0/27 |
| Median / slowest time | 1.7 s / 3.7 s | 2.7 s / 6.0 s |
| Tokens per question (in + out) | 3,777 | 2,589 (cache reads included) |
| Cost per question | $0.0081 (our count, list prices) | $0.0026 (the SDK's own estimate, prompt cache) |
| Claude calls per question | 1.8 | 1.8 |
| Our own code for this path | 391 lines (tool layer and loop) | 227 lines (adapter) + 887 lines (MCP server and sign-in, shared with every MCP client) |
| What it lets us control | every request to Claude, tool validation, rounds, the 6.5 s deadline, the rules fallback, policy search with checked citations | allowed tools, `can_use_tool`, `PreToolUse`, max turns, budget; the time and token limits are ours |

"Request two days off for me on 11 and 12 January" is reported apart. In the panel it is a confirm card (Phase 6),
not a loop answer. The SDK answered *"I can check your leave, but I can't submit a request…"* 3 of 3. Our loop
without the panel's checks said *"I can't find that in the policies…"* 3 of 3: safe, but a worse answer.

Why the SDK was cheaper: our loop sends our whole rule prompt and six tool schemas (attendance, profile, planning,
policy search) every time and caches nothing; the SDK sends a short prompt and two tools and uses the prompt cache.
That gap is ours to close (prompt caching is Section 14), not a property of the SDK.

## Recommendation (ADR-011)

**Our own loop stays the default; the Agent SDK stays a trial, off.** Both were equally right and equally safe on
these 10 questions, so safety does not decide it. Our loop is faster (median 1.7 s against 2.7 s, which matters
under the bridge's 10-second limit), already has policy search with citation checks, memory, the confirm cards and a
rules fallback when Claude is down, and is one process with one dependency. The SDK adds a ~200 MB CLI binary per
image, a second process per question, and a loop we steer only through options and callbacks. Its cost advantage
came from prompt caching, which our loop can add. The SDK is the better fit for long, many-step tasks that need
hooks and permission rules built in; a two-tool leave question is not one. Revisit when a task needs more than a
few steps.

The MCP server, on the other hand, is kept: it is what lets Claude Code, Claude Desktop and (with a public address)
ChatGPT use the same two tools with the person's own rights, without copying any HR code.

## Not run

- The panel in Docker with `AGENT_SDK_ENABLED=true` (image built with `AGENT_SDK_IMAGE=1`): the routing is covered
  by unit tests (`tests/test_agent_sdk.py`), the adapter by the live tests above, but the CLI binary inside the
  slim image under the 1280 MB memory limit was not measured.
