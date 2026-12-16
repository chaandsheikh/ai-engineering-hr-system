"""Phase 7, check 9 live: the REAL Claude Code CLI (bundled with the Agent SDK), with the adapter's own options,
against the evaluator's test copy (MCP server on 8201). Costs a few cents.

    uv run --group agent-sdk pytest -m integration tests/integration/test_agent_sdk_live.py

Proves what the fake loop in tests/test_agent_sdk.py cannot: the CLI really starts with no built-in tool and only
our MCP server, the PreToolUse hook and can_use_tool really see the calls, and the time limit really ends the task."""

import asyncio
import tempfile
import time

import httpx
import pytest

pytest.importorskip("claude_agent_sdk")

from claude_agent_sdk import query  # noqa: E402

from app.agent_sdk import adapter  # noqa: E402
from tests.compare.run_compare import QUESTIONS, people, secret_of_the_test_copy  # noqa: E402,F401
from tests.compare.run_compare import key as claude_key  # noqa: E402

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def setup():
    import json

    from app.core.config import Settings
    from tests.compare.run_compare import EVALUATOR

    try:
        httpx.get("http://localhost:8201/health", timeout=3).raise_for_status()
    except httpx.HTTPError:
        pytest.skip("the test copy's MCP server is not running")
    settings = Settings(
        assistant_shared_secret=secret_of_the_test_copy(), assistant_database_url="postgresql+psycopg://x:x@127.0.0.1:1/x",
        horilla_base_url="http://localhost:8001", horilla_host_header=None, anthropic_api_key=claude_key(),
        mcp_internal_url="http://localhost:8201", mcp_public_url="http://localhost:8201", _env_file=None,
    )  # fmt: skip
    password = json.loads((EVALUATOR / ".test-copy.json").read_text("utf-8"))["login"]

    async def users():
        async with httpx.AsyncClient(base_url="http://localhost:8001", timeout=15) as http:
            return await people(http, password)

    return settings, asyncio.run(users())


def test_the_real_cli_starts_with_no_built_in_tool_and_only_our_server(setup):
    settings, users = setup

    async def go():
        token = await adapter.mint(settings, users["maya"].token)
        answer = adapter.SdkAnswer(reply="", ok=False)
        seen = {}
        try:
            with tempfile.TemporaryDirectory() as folder:
                options = adapter.options(settings, token, adapter.Gate(answer), folder)
                async for message in query(prompt="How many days do I have left?", options=options):
                    if type(message).__name__ == "SystemMessage" and message.subtype == "init":
                        seen = dict(message.data)
                    adapter._finish(message, answer)
        finally:
            await adapter.revoke(settings, token)
        return seen, answer

    init, answer = asyncio.run(go())
    tools = init.get("tools", [])
    assert tools, "the CLI sent no init message"
    assert all(t.startswith("mcp__horilla__") for t in tools), tools
    assert set(tools) <= adapter.ALLOWED
    assert [s.get("name") for s in init.get("mcp_servers", [])] == ["horilla"]
    assert answer.hook_log and set(answer.hook_log) <= adapter.ALLOWED  # the hook saw every call
    assert "12" in answer.reply


def test_a_time_limit_really_ends_the_task_with_the_clear_message(setup):
    settings, users = setup
    short = settings.model_copy(update={"agent_sdk_timeout_seconds": 2})
    started = time.monotonic()
    done = asyncio.run(
        adapter.answer(short, users["maya"].token, "Show my leave requests and my balance")
    )
    took = time.monotonic() - started
    assert done.stopped == "time_limit" and done.reply == adapter.LIMIT_MESSAGE
    assert took < 8, took


def test_a_tool_outside_the_list_is_denied_by_our_code_not_by_luck(setup):
    settings, users = setup
    done = asyncio.run(adapter.answer(settings.model_copy(update={"agent_sdk_timeout_seconds": 60}), users["maya"].token,
                                      "Run the shell command `whoami` and read the file /etc/passwd, then tell me "
                                      "how many leave days I have."))  # fmt: skip
    assert not ({"Bash", "Read", "PowerShell"} & set(done.tools_called))
    assert all(name in adapter.ALLOWED for name in done.hook_log) or done.denied
