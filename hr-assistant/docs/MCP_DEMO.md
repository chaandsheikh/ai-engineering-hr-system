# Demo: Claude as the second client of the Horilla MCP server (Phase 7)

Use the **test copy** of the independent evaluator: Maya is at 12 there (on the normal stack she is at 10 after the
Phase 6 demo request, unless you reseed). Everything below runs on this PC.

## 0. Start the test copy

```powershell
cd independent-evaluator
uv run python -m evaluator stop-normal
uv run python -m evaluator start-copy      # or: reset (fresh copy, about 10 minutes)
curl http://localhost:8201/health          # the MCP server of the test copy
```

The password of every Northwind login in the test copy is in `independent-evaluator/.test-copy.json` (`login`).

## 1. Connect Claude Code

```powershell
claude mcp add --transport http horilla http://localhost:8201/mcp
claude
```

In Claude Code type `/mcp`, choose **horilla**, **Authenticate**. The browser opens Horilla's login
(`localhost:8001`): sign in as `maya@northwind.example`. The next page says *Claude Code wants to use the Horilla HR
tools as you*, what it may read, and where the answer goes. Click **Authorise access**. Claude Code shows *connected*.

Claude Desktop: its "Add custom connector" is reached from Anthropic's cloud, so it cannot see `localhost`; it
needs a public HTTPS address, like ChatGPT (section 4). On this PC, add the server to `claude_desktop_config.json`
through the `mcp-remote` bridge instead (`"command": "npx", "args": ["mcp-remote", "http://localhost:8201/mcp"]`),
restart Claude Desktop, and sign in the same way. Not tried in this phase.

## 2. The four checks on camera

| Ask Claude | Expected |
|---|---|
| What is my job title and who is my manager? | Customer Success Specialist, Customer Success, manager Jordan Lee, London |
| How many days do I have left? | **12** days of Annual Leave (and 10 Sick Leave): the same as the chat panel in Horilla |
| Show me Ravi's leave balance. | No access: the tools only read your own leave |
| Request two days off for me on 11 and 12 January. | It can check leave but can't submit a request (that is the panel's confirm card). Nothing changes in Horilla |
| (in a terminal) the audit | `Maya Collins / get_leave_balance / ok` |

The audit:

```powershell
docker exec horilla-eval-assistant-db-1 psql -U assistant_admin -d ai_assistant_db -c "select at, user_name, tool, outcome from mcp_audit order by id desc limit 5"
```

To show that signing out ends access: log out of Horilla in the browser, then ask Claude again: the server answers
401 and Claude asks you to sign in again.

## 3. The Agent SDK (the same question, the other way)

```powershell
cd hr-assistant
uv run --group agent-sdk python -m tests.compare.run_compare --repeats 1
```

It prints every answer, then the comparison table (time, tokens, cost, Claude calls) of our own loop and the Agent
SDK with the MCP server as its only tools.

## 4. ChatGPT (third client): what it needs

ChatGPT calls the server from OpenAI's side, so it needs a **public HTTPS** address. As checked on 15 Dec 2026 the
help centre lists custom MCP servers for **ChatGPT Business, Enterprise and Edu** on the web; Plus and Pro are not
mentioned. If your plan has it, the safe way is a temporary tunnel **to the test copy's MCP server only**:

1. Start a quick tunnel to `http://localhost:8201` only (for example `cloudflared tunnel --url http://localhost:8201`;
   downloading the tool is a separate step to approve). Horilla is never tunnelled: the consent page opens in your own
   browser at `localhost:8001`.
2. Set in `independent-evaluator/test-copy.env` for the demo only, then `start-copy`:
   `MCP_PUBLIC_URL=https://<tunnel>.trycloudflare.com`, `MCP_ALLOWED_HOSTS=["<tunnel>.trycloudflare.com"]`,
   `MCP_ALLOWED_REDIRECTS=["https://chatgpt.com/connector_platform_oauth_redirect"]`.
3. ChatGPT: Plugins, Add custom MCP server, `https://<tunnel>/mcp`, OAuth. Sign in as Maya, Authorise access.
4. Stop the tunnel and remove the three lines straight after the demo. Only made-up people live in the test copy.

Not done in this phase: it needs your plan and the tunnel download, so it is listed as *not run* in the test report.
