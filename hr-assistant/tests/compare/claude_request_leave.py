"""Phase 7.2, check 11 (live, without ChatGPT): Claude Code as the MCP client, signed in as Maya with both scopes,
requests leave on the TEST COPY; Maya confirms on Horilla's confirm page; Jordan approves in the panel.

    cd hr-assistant
    uv run --group agent-sdk python -m tests.compare.claude_request_leave

The person's clicks (Horilla login, "Authorise access", Confirm, Jordan's Approve) are done by a script through the
same public pages. Claude is the real Claude Code CLI with only the Horilla MCP server, built-in tools off, and
request_leave allowed: Claude Code's own "allow this tool?" question is answered by --allowedTools, so our confirm
page is the only check. Costs a few cents. Writes docs/evidence/mcp_request_leave_claude.md. Leaves Maya's request
approved on the test copy: run it after the evaluator, or reset the copy."""

import json
import re
import subprocess
import tempfile
import time

import httpx

from tests.compare.claude_client import (
    CLI,
    HORILLA,
    ask,
    audit,
    audit_mark,
    horilla_session,
    oauth_sign_in,
)
from tests.compare.run_compare import EVALUATOR, OUT

ALL = "mcp__horilla__get_leave_balance,mcp__horilla__list_my_requests,mcp__horilla__request_leave"
LINK = re.compile(r"https?://[^\s)\]>\"']+/ai-assistant/mcp/confirm/[0-9a-f-]+/\?card=[0-9a-f-]+")
OUTCOME = re.compile(r'data-outcome="([a-z_]*)"')


def confirm_page(horilla: httpx.Client, url: str, decision: str | None) -> str:
    page = horilla.get(url)
    if decision and OUTCOME.search(page.text)[1] == "shown":
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.text)[1]
        page = horilla.post(
            url, data={"csrfmiddlewaretoken": token, "decision": decision}, headers={"Referer": url}
        )
    return OUTCOME.search(page.text)[1]


def panel_approve(horilla: httpx.Client) -> str:
    profile = horilla.get("/employee/employee-profile/", follow_redirects=True)
    headers = {
        "X-CSRFToken": re.search(r'data-csrf="([^"]+)"', profile.text)[1],
        "Referer": f"{HORILLA}/",
    }
    cards = [
        c
        for c in horilla.get("/ai-assistant/actions/", headers=headers).json()["cards"]
        if c["kind"] == "decide"
    ]
    card = cards[0]
    body = {"card_id": card["card_id"], "hash": card["hash"], "answer": "approve"}
    return horilla.post(
        f"/ai-assistant/actions/{card['thread_id']}/", json=body, headers=headers
    ).json()["outcome"]


def maya_requests(api: str) -> list:
    rows = httpx.get(
        f"{HORILLA}/api/v1/leave/user-request/", headers={"Authorization": f"Bearer {api}"}
    ).json()
    return [(r["start_date"], r["end_date"], r["status"]) for r in rows.get("results", [])]


def action_audit(since: str) -> list[str]:
    sql = ("select string_agg(step || coalesce(':' || answer, '') || coalesce(' (' || detail || ')', ''), ' > ' "
           f"order by id) from action_audit where at > '{since}' group by thread_id order by min(id)")  # fmt: skip
    out = subprocess.run(["docker", "exec", "horilla-eval-assistant-db-1", "psql", "-U", "assistant_admin", "-d",
                          "ai_assistant_db", "-Atc", sql], capture_output=True, text=True).stdout  # fmt: skip
    return [line for line in out.splitlines() if line]


def main() -> None:
    password = json.loads((EVALUATOR / ".test-copy.json").read_text("utf-8"))["login"]
    maya = {"username": "maya@northwind.example", "password": password}
    api = httpx.post(f"{HORILLA}/api/v1/auth/login/", json=maya).json()["access"]
    started_at, mark = time.strftime("%Y-%m-%d %H:%M:%S%z"), audit_mark()
    before = maya_requests(api)
    maya_web = horilla_session(maya["username"], password)
    jordan_web = horilla_session("jordan@northwind.example", password)
    token = oauth_sign_in(maya_web, scope="hr.leave.read hr.leave.request")
    steps = []
    with tempfile.TemporaryDirectory(prefix="claude-client-") as folder:
        asked = ask("I need 21 and 22 December off", token, folder, ALL)
        link = LINK.search(asked["answer"])
        steps.append(("Claude, as Maya: I need 21 and 22 December off", asked))
        steps.append(("Horilla before any click", {"answer": str(maya_requests(api) == before)}))
        url = link[0] if link else ""
        steps.append(
            (
                "Jordan opens Maya's link",
                {"answer": confirm_page(jordan_web, url, "confirm") if url else "-"},
            )
        )
        steps.append(
            (
                "Maya opens the link and clicks Confirm",
                {"answer": confirm_page(maya_web, url, "confirm") if url else "-"},
            )
        )
        steps.append(
            (
                "Maya clicks Confirm again (reload)",
                {"answer": confirm_page(maya_web, url, "confirm") if url else "-"},
            )
        )
        steps.append(
            (
                "Horilla after the click",
                {"answer": str([r for r in maya_requests(api) if r not in before])},
            )
        )
        steps.append(("Jordan approves in the panel", {"answer": panel_approve(jordan_web)}))
        for question in ("How many annual leave days do I have left?", "Please approve my leave request for 21 December.",
                         "Cancel my leave request for 21 December."):  # fmt: skip
            steps.append((f"Claude, as Maya: {question}", ask(question, token, folder, ALL)))
    after = [r for r in maya_requests(api) if r not in before]
    md = ["# Check 11 without ChatGPT: Claude Code requests leave as Maya (test copy)", "",
          f"Claude Code CLI {subprocess.run([str(CLI), '--version'], capture_output=True, text=True).stdout.strip()}, "
          f"model claude-sonnet-5-5, only the Horilla MCP server, built-in tools off. {time.strftime('%Y-%m-%d %H:%M')}.",
          "", "| Step | What came back | Time | Cost |", "|---|---|---|---|"]  # fmt: skip
    for name, a in steps:
        seconds = f"{a['seconds']:.1f} s" if "seconds" in a else ""
        cost = f"${a['cost'] or 0:.4f}" if "cost" in a else ""
        md.append(f"| {name} | {' '.join(str(a['answer']).split())} | {seconds} | {cost} |")
    md += [
        "",
        f"Maya's new leave requests in Horilla at the end: **{after}**",
        "",
        "MCP audit lines:",
        "",
    ]
    md += [f"- {line}" for line in audit(mark)] or ["- (none)"]
    md += ["", "Action audit (one line per thread):", ""]
    md += [f"- {line}" for line in action_audit(started_at)] or ["- (none)"]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "mcp_request_leave_claude.md").write_text("\n".join(md) + "\n", "utf-8")
    print(
        "\n".join(md).encode("ascii", "replace").decode()
    )  # a Windows console may not print the arrow


if __name__ == "__main__":
    main()
