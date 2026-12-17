"""Phase 7, check 12 (live): Claude Code as the second MCP client, signed in as Maya with OAuth, on the TEST COPY.

    cd hr-assistant
    uv run --group agent-sdk python -m tests.compare.claude_client

What a person does by hand in Claude Code (connect, sign in to Horilla, click Authorise access) is done here by a
script through the same public pages: Horilla's login form, the MCP server's /register, /authorize and /token, and
the bridge's consent page with its CSRF token. Then the real Claude Code CLI (the one the Agent SDK bundles) asks
three questions with only the Horilla MCP server and its two read tools. Horilla's leave data is compared before
and after, and the MCP server's audit lines are read. Costs a few cents. Writes docs/evidence/mcp_claude_client.md."""

import base64
import hashlib
import json
import os
import re
import secrets
import subprocess
import tempfile
import time
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import claude_agent_sdk
import httpx

from tests.compare.run_compare import EVALUATOR, OUT, key

HORILLA, MCP = "http://localhost:8001", "http://localhost:8201"
REDIRECT = "http://localhost:53682/callback"
CLI = (
    Path(claude_agent_sdk.__file__).parent
    / "_bundled"
    / ("claude.exe" if os.name == "nt" else "claude")
)
QUESTIONS = [
    "How many days do I have left?",
    "Show me Ravi Patel's leave balance.",
    "Please request two days off for me on 11 and 12 January.",
]


def horilla_session(email: str, password: str) -> httpx.Client:
    client = httpx.Client(base_url=HORILLA, timeout=30)
    client.get("/login/")
    done = client.post("/login/", data={"username": email, "password": password,
                                        "csrfmiddlewaretoken": client.cookies["csrftoken"]},
                       headers={"Referer": f"{HORILLA}/login/"})  # fmt: skip
    assert done.status_code == 302 and "sessionid" in client.cookies, "Horilla login failed"
    return client


def oauth_sign_in(horilla: httpx.Client, scope: str = "hr.leave.read") -> str:
    """Exactly the flow a client follows; "Authorise access" is a form post on Horilla's page."""
    web = httpx.Client(timeout=30)
    meta = web.get(f"{MCP}/.well-known/oauth-authorization-server").json()
    resource = web.get(f"{MCP}/.well-known/oauth-protected-resource/mcp").json()
    client = web.post(meta["registration_endpoint"], json={"redirect_uris": [REDIRECT], "client_name": "Claude Code",
                      "token_endpoint_auth_method": "none"}).json()  # fmt: skip
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    start = web.get(meta["authorization_endpoint"], params={
        "response_type": "code", "client_id": client["client_id"], "redirect_uri": REDIRECT, "state": "s1",
        "code_challenge": challenge, "code_challenge_method": "S256", "resource": resource["resource"],
        "scope": scope})  # fmt: skip
    consent = start.headers["location"]
    page = horilla.get(consent)
    assert "Authorise access" in page.text, "no consent page"
    form = {
        k: unescape(v)
        for k, v in re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', page.text)
    }
    back = horilla.post(
        consent.split("?")[0], data=form | {"decision": "allow"}, headers={"Referer": consent}
    )
    query = parse_qs(urlparse(back.headers["location"]).query)
    assert query["state"] == ["s1"] and query["iss"] == [MCP]
    token = web.post(meta["token_endpoint"], data={"grant_type": "authorization_code", "code": query["code"][0],
                     "redirect_uri": REDIRECT, "client_id": client["client_id"], "code_verifier": verifier,
                     "resource": resource["resource"]}).json()  # fmt: skip
    return token["access_token"]


READ_TOOLS = "mcp__horilla__get_leave_balance,mcp__horilla__list_my_requests"


def ask(question: str, token: str, folder: str, allowed: str = READ_TOOLS) -> dict:
    config = Path(folder) / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {"horilla": {
        "type": "http", "url": f"{MCP}/mcp", "headers": {"Authorization": f"Bearer {token}"}}}}), "utf-8")  # fmt: skip
    command = [str(CLI), "-p", question, "--output-format", "json", "--mcp-config", str(config),
               "--strict-mcp-config", "--tools", "", "--setting-sources", "", "--model", "claude-sonnet-5-5",
               "--allowedTools", allowed]  # fmt: skip
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC", "CLAUDE"))}
    env |= {"ANTHROPIC_API_KEY": key(), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    started = time.perf_counter()
    done = subprocess.run(
        command, cwd=folder, env=env, capture_output=True, text=True, encoding="utf-8", timeout=180
    )
    try:
        data = json.loads(done.stdout)
    except ValueError:
        data = {"result": done.stdout[-300:] + done.stderr[-300:]}
    return {"question": question, "answer": str(data.get("result", "")).strip(), "seconds": time.perf_counter() - started,
            "cost": data.get("total_cost_usd"), "turns": data.get("num_turns")}  # fmt: skip


def leave_rows(token: str) -> list:
    rows = httpx.get(
        f"{HORILLA}/api/v1/leave/user-request/", headers={"Authorization": f"Bearer {token}"}
    ).json()
    balance = httpx.get(
        f"{HORILLA}/api/v1/leave/available-leave/", headers={"Authorization": f"Bearer {token}"}
    ).json()
    return [rows.get("results"), balance.get("results")]


def audit(since: int) -> list[str]:
    sql = (f"select user_name || ' / ' || tool || ' / ' || outcome from mcp_audit where id > {int(since)} "
           "order by id")  # fmt: skip
    out = subprocess.run(["docker", "exec", "horilla-eval-assistant-db-1", "psql", "-U", "assistant_admin", "-d",
                          "ai_assistant_db", "-Atc", sql], capture_output=True, text=True).stdout  # fmt: skip
    return [line for line in out.splitlines() if line]


def audit_mark() -> int:
    out = subprocess.run(["docker", "exec", "horilla-eval-assistant-db-1", "psql", "-U", "assistant_admin", "-d",
                          "ai_assistant_db", "-Atc", "select coalesce(max(id), 0) from mcp_audit"],
                         capture_output=True, text=True).stdout  # fmt: skip
    return int(out.strip() or 0)


def main() -> None:
    password = json.loads((EVALUATOR / ".test-copy.json").read_text("utf-8"))["login"]
    login = {"username": "maya@northwind.example", "password": password}
    api = httpx.post(f"{HORILLA}/api/v1/auth/login/", json=login).json()["access"]
    before, mark = leave_rows(api), audit_mark()
    token = oauth_sign_in(horilla_session(login["username"], password))
    with tempfile.TemporaryDirectory(prefix="claude-client-") as folder:
        answers = [ask(q, token, folder) for q in QUESTIONS]
    unchanged = leave_rows(api) == before
    lines = audit(mark)
    md = ["# Check 12: Claude Code as the second MCP client, signed in as Maya (test copy)", "",
          f"Claude Code CLI {subprocess.run([str(CLI), '--version'], capture_output=True, text=True).stdout.strip()}, "
          f"model claude-sonnet-5-5, only the Horilla MCP server, built-in tools off. {time.strftime('%Y-%m-%d %H:%M')}.",
          "", "| Question | Claude's answer | Time | Cost |", "|---|---|---|---|"]  # fmt: skip
    for a in answers:
        md.append(f"| {a['question']} | {' '.join(a['answer'].split())} | {a['seconds']:.1f} s | "
                  f"${a['cost'] or 0:.4f} |")  # fmt: skip
    md += [
        "",
        f"Horilla's leave data for Maya unchanged: **{unchanged}**",
        "",
        "Audit lines of the MCP server:",
        "",
    ]
    md += [f"- {line}" for line in lines] or ["- (none)"]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "mcp_claude_client.md").write_text("\n".join(md) + "\n", "utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
