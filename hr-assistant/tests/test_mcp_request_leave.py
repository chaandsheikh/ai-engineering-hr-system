"""Phase 7.2: request_leave on the MCP server, with a fake Horilla, a fake action service and no
Claude (no cost). What it is, who may use it and what it accepts. The confirm flow itself, on
the real Phase 6 graph and a real PostgreSQL: tests/integration/test_mcp_request_leave_database.py

Checks of prompt 7.2 covered here: 5 the schema, 7 still the only write, and the sign-in scope."""

import asyncio
import json
from urllib.parse import parse_qs, urlparse

import pytest

from app.actions.service import Reply
from app.mcp import server as mcp_server
from app.tools import registry
from tests.test_mcp import BASE, FORBIDDEN_FIELDS, Harness, run

BOTH = "hr.leave.read hr.leave.request"
GOOD = {"start_date": "2026-12-21", "end_date": "2026-12-22"}
CARD = {
    "thread_id": "8a3f0c2e-0000-4000-8000-000000000001",
    "card_id": "8a3f0c2e-0000-4000-8000-000000000002",
    "hash": "0" * 64,
    "kind": "request",
    "lines": [
        ["Who", "Maya Collins"],
        ["Leave type", "Annual Leave"],
        ["Dates", "Mon 21 Dec 2026 to Tue 22 Dec 2026"],
        ["Working days", "2"],
        ["Balance", "12 → 10"],
    ],
    "expires_at": "2026-12-14T09:10:00+00:00",
}


class FakeActions:
    """Stands in for app.actions.service.Actions: records what it was asked, opens a card."""

    def __init__(self, reply: Reply | None = None):
        self.asked: list[tuple[int, dict]] = []
        self.reply = reply or Reply("Please check...", "card", CARD)

    async def propose(self, http, user, args, now):
        self.asked.append((user.employee_id, args))
        return self.reply


async def harness(actions=None) -> Harness:
    h = Harness()
    await h.__aenter__()
    h.app.state.tools.actions = actions
    return h


def call(arguments, actions=None, scope=BOTH, who="maya-token"):
    async def go():
        h = await harness(actions if actions is not None else FakeActions())
        try:
            token = await h.sign_in(who, scope=scope)
            result = await h.call(token, "request_leave", arguments)
            return result, h.horilla.calls, h.store
        finally:
            await h.__aexit__(None, None, None)

    return run(go())


# 5. The schema ------------------------------------------------------------------------------------


def test_5_request_leave_takes_only_the_leave_never_a_person_url_sql_or_http_field():
    tool = next(t for t in mcp_server.tool_list() if t.name == "request_leave")
    schema = tool.input_schema
    assert set(schema["properties"]) == {"leave_type", "start_date", "end_date", "reason"}
    assert schema["required"] == ["start_date"]
    assert schema["additionalProperties"] is False
    assert not FORBIDDEN_FIELDS & set(schema["properties"])
    assert schema["properties"]["reason"]["maxLength"] == 200


@pytest.mark.parametrize(
    ("label", "arguments", "error"),
    [
        ("extra field", GOOD | {"approved": True}, "request_leave takes"),
        ("employee id", GOOD | {"employee_id": 26}, "no person, id or role"),
        ("wrong type", {"start_date": 20261221}, "request_leave takes"),
        ("impossible date", {"start_date": "2026-02-30"}, "request_leave takes"),
        ("other format", {"start_date": "21/12/2026"}, "request_leave takes"),
        ("huge reason", GOOD | {"reason": "x" * 201}, "request_leave takes"),
        ("far too large", GOOD | {"reason": "x" * 5000}, "too large"),
    ],
)
def test_5_bad_input_is_refused_with_a_short_error_and_nothing_is_prepared(label, arguments, error):
    actions = FakeActions()
    result, calls, _ = call(arguments, actions)
    assert result.is_error, label
    assert error in result.content[0].text
    assert actions.asked == []
    assert {method for method, _, _ in calls} <= {"GET"}


# The tool's answer --------------------------------------------------------------------------------


def test_the_answer_is_the_card_and_a_confirm_link_and_says_nothing_was_sent():
    actions = FakeActions()
    result, calls, _ = call(GOOD | {"reason": "  family   visit "}, actions)
    assert not result.is_error
    data = result.structured_content
    assert data["status"] == "waiting_for_your_confirmation"
    assert (data["leave_type"], data["working_days"], data["balance"]) == (
        "Annual Leave",
        "2",
        "12 → 10",
    )
    link = urlparse(data["confirm_url"])
    assert link.path == f"/ai-assistant/mcp/confirm/{CARD['thread_id']}/"
    assert parse_qs(link.query) == {"card": [CARD["card_id"]]}
    text = result.content[0].text
    assert "Nothing has been sent to Horilla" in text and data["confirm_url"] in text
    # Who asked is the sign-in, never the arguments; the reason is tidied, nothing else added.
    assert actions.asked == [
        (
            25,
            {
                "leave_type": "Annual Leave",
                "start_date": "2026-12-21",
                "end_date": "2026-12-22",
                "reason": "family visit",
            },
        )
    ]
    # The surname never reaches the client's model, and the hash stays on our side.
    assert "Collins" not in str(data) and CARD["hash"] not in str(data)
    assert {method for method, _, _ in calls} == {"GET"}


def test_no_card_gives_one_short_question_or_reason_and_no_link():
    actions = FakeActions(Reply("You don't have Study Leave. Which type do you mean?", "refused"))
    result, _, _ = call(GOOD | {"leave_type": "Study Leave"}, actions)
    assert not result.is_error
    assert result.structured_content == {
        "status": "not_opened",
        "message": "You don't have Study Leave. Which type do you mean?",
    }


def test_the_audit_line_says_card_or_no_card_and_nothing_else():
    _, _, store = call(GOOD)
    assert [line.text() for line in store.audit_lines][-1] == "Maya Collins / request_leave / card"


# The sign-in: a separate scope --------------------------------------------------------------------


def test_a_read_only_sign_in_cannot_prepare_a_request():
    actions = FakeActions()
    result, _, store = call(GOOD, actions, scope="hr.leave.read")
    assert result.is_error and "Sign in again and allow leave requests" in result.content[0].text
    assert actions.asked == []
    assert store.audit_lines[-1].outcome == "needs_request_scope"


def test_both_scopes_are_listed_where_clients_look_and_unknown_scopes_are_refused():
    async def go():
        h = await harness()
        try:
            metadata = await h.web.get("/.well-known/oauth-protected-resource/mcp")
            server = await h.web.get("/.well-known/oauth-authorization-server")
            client_id = await h.register()
            approve, _ = await h.authorize(client_id, scope="hr.leave.request hr.leave.approve")
            alone, _ = await h.authorize(client_id, scope="hr.leave.request")
            return metadata.json(), server.json(), approve, alone
        finally:
            await h.__aexit__(None, None, None)

    metadata, server, approve, alone = run(go())
    assert metadata["scopes_supported"] == ["hr.leave.read", "hr.leave.request"]
    assert metadata["resource"] == BASE + "/mcp"
    assert server["scopes_supported"] == ["hr.leave.read", "hr.leave.request"]
    for refused in (approve, alone):
        assert "error=invalid_scope" in refused.headers["location"]


def test_without_the_phase_6_actions_request_leave_is_not_offered():
    async def go():
        h = await harness(None)
        try:
            token = await h.sign_in("maya-token", scope=BOTH)
            return await h.call(token, "request_leave", GOOD)
        finally:
            await h.__aexit__(None, None, None)

    result = run(go())
    assert result.is_error and "Leave page in Horilla" in result.content[0].text


# 7. Still the only write ------------------------------------------------------------------------


def test_7_the_tool_list_is_the_three_reads_and_request_leave():
    tools = {t.name: t for t in mcp_server.tool_list()}
    assert set(tools) == {
        "get_my_profile",
        "get_leave_balance",
        "list_my_requests",
        "request_leave",
    }
    request = tools["request_leave"].annotations
    assert (request.read_only_hint, request.destructive_hint) == (False, False)
    assert request.idempotent_hint is True and request.open_world_hint is False


def test_7_the_panels_claude_is_never_offered_request_leave():
    assert "request_leave" not in {d["name"] for d in registry.definitions()}
    with pytest.raises(registry.ToolRefused):
        registry.validate("request_leave", GOOD)


def test_a_client_registered_before_the_request_scope_can_ask_for_it_now():
    """Codex and Claude Code registered on 16 Dec 2026 when only hr.leave.read was offered; their
    stored registration says so. Signing in again with both scopes must work, not invalid_scope."""

    async def go():
        h = await harness()
        try:
            client_id = await h.register()
            stored = json.loads(await h.store.get_client(client_id))
            await h.store.save_client(client_id, json.dumps(stored | {"scope": "hr.leave.read"}))
            response, _ = await h.authorize(client_id, scope=BOTH)
            return response
        finally:
            await h.__aexit__(None, None, None)

    response = run(go())
    assert response.status_code == 302
    assert "/ai-assistant/mcp/authorize/" in response.headers["location"]


@pytest.mark.parametrize("switch", [True, False])
def test_hr_mcp_opens_the_phase_6_actions_only_when_compose_says_they_are_on(switch):
    """Found live on the test copy: hr-mcp has no Claude key; MCP_REQUEST_LEAVE tells it."""
    from app.mcp.main import build_app
    from tests.conftest import make_settings

    app = build_app(make_settings(mcp_request_leave=switch))  # nothing connects before first use
    assert (app.state.tools.actions is not None) is switch


def test_the_time_limit_stops_the_waiting_never_the_card_halfway():
    """Review fix: a slow card step answers "too long", but runs to its end, so the card is never
    left saved without its checkpoint; the same call again gets it."""

    class Slow(FakeActions):
        finished = False

        async def propose(self, http, user, args, now):
            await asyncio.sleep(0.4)
            self.finished = True
            return await super().propose(http, user, args, now)

    async def go():
        h = Harness(mcp_tool_timeout_seconds=0.1)
        await h.__aenter__()
        slow = Slow()
        h.app.state.tools.actions = slow
        try:
            token = await h.sign_in("maya-token", scope=BOTH)
            result = await h.call(token, "request_leave", GOOD)
            stopped_early = slow.finished
            await asyncio.sleep(0.6)
            return result, stopped_early, slow.finished
        finally:
            await h.__aexit__(None, None, None)

    result, stopped_early, finished = run(go())
    assert result.is_error and "too long" in result.content[0].text
    assert stopped_early is False and finished is True


def test_two_first_calls_at_once_open_one_connection_pool(monkeypatch):
    """Review fix, 7.2: the role's 10 connections leave no room for a second pool."""
    from app.actions import service
    from tests.conftest import make_settings

    made = []

    class Pool:
        async def open(self, wait, timeout):
            await asyncio.sleep(0.05)

    monkeypatch.setattr(service, "make_pool", lambda settings: made.append(1) or Pool())
    monkeypatch.setattr(service, "AsyncPostgresSaver", lambda pool: None)
    monkeypatch.setattr(service.g, "build", lambda saver: object())
    actions = service.Actions(make_settings(), None)

    async def go():
        return await asyncio.gather(actions.ready(), actions.ready(), actions.ready())

    graphs = asyncio.run(go())
    assert len(made) == 1 and graphs[0] is graphs[1] is graphs[2]


def test_a_sign_in_lasts_a_working_day_not_an_hour():
    """17 Dec 2026: with 55 minutes Codex kept an expired sign-in and never asked again. One sign-in
    now lasts 11 h 55 min; the bridge's Horilla token, 12 hours (horilla-hr/ai_assistant)."""

    async def go():
        h = await harness()
        try:
            client_id = await h.register()
            response, verifier = await h.authorize(client_id, scope=BOTH)
            back = await h.consent(response.headers["location"], "maya-token")
            code = parse_qs(urlparse(back.json()["redirect"]).query)["code"][0]
            token = await h.swap(client_id, code, verifier)
            first = token.json()["access_token"]
            h.clock.now += 11 * 3600
            still = await h.status(first)
            h.clock.now += 3600
            return token.json()["expires_in"], still, await h.status(first)
        finally:
            await h.__aexit__(None, None, None)

    expires_in, after_11_hours, after_12_hours = run(go())
    assert expires_in == 715 * 60
    assert after_11_hours == 200 and after_12_hours == 401
