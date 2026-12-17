"""The Horilla MCP server's tools: a thin adapter over the one tool layer (app/tools/registry.py).

Three narrow read tools take no argument: "my" is always the person who signed in, read from our
verified token, never from what the client sends. One write tool, request_leave (Phase 7.2),
takes only the leave (type, dates, reason) and writes nothing: it opens the Phase 6 confirm card
and returns a link to the confirm page in Horilla. Only the employee's own click there, signed in
to Horilla as themselves, sends the request. It needs the hr.leave.request scope as well.
On every call:
  * the token is checked (the MCP SDK's middleware, then the store again for the person);
  * a per-person rate limit, an input size limit and strict arguments (anything unexpected,
    such as employee_id, is refused before Horilla is called);
  * the shared layer runs the tool with the person's own Horilla token and a deadline;
  * one audit line: who, which tool, when, the outcome. No message text, no tokens.
Errors are one short sentence: no token, no stack trace, nobody else's data.

The descriptions below are read by the model, so they are reviewed like code: what the tool
returns, nothing it should do, no instructions."""

import asyncio
import json
import logging
import time
from collections import defaultdict, deque
from datetime import UTC, datetime

import httpx
import mcp_types as types
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.lowlevel import Server

from app.actions.service import Busy
from app.clients.horilla import Unavailable
from app.core.config import Settings
from app.core.identity import CurrentUser
from app.mcp.auth import REQUEST_SCOPE
from app.mcp.store import AuditLine, digest
from app.tools import registry

logger = logging.getLogger("app.mcp.audit")

INSTRUCTIONS = (
    "Horilla HR tools for the employee who signed in. They show that person's own profile, "
    "leave balance and leave requests and nothing about anyone else. request_leave only "
    "prepares a leave request: nothing reaches Horilla until the employee opens the confirm link "
    "and clicks Confirm there, signed in to Horilla. No tool can approve, reject, cancel or "
    "delete leave."
)

NO_INPUT = {"type": "object", "properties": {}, "additionalProperties": False}
READ_ONLY = types.ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
# Not read-only, so ChatGPT asks before it runs. The same details again return the same card.
PREPARES_A_WRITE = types.ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
REQUEST = registry.REQUEST_LEAVE
REQUEST_DESCRIPTION = (
    "Prepares a leave request for the signed-in employee and returns the card to check: leave "
    "type, dates, working days, balance before and after, and a confirm link. Nothing is sent to "
    "Horilla until the employee opens the link and clicks Confirm. Dates as YYYY-MM-DD; "
    "end_date only for more than one day; leave_type is Annual Leave unless another is named."
)
REQUEST_OUTPUT = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["waiting_for_your_confirmation", "not_opened"]},
        "message": {"type": "string"},
        "leave_type": {"type": "string"},
        "dates": {"type": "string"},
        "working_days": {"type": "string"},
        "balance": {"type": "string"},
        "confirm_url": {"type": "string"},
        "expires_at": {"type": "string"},
    },
    "required": ["status", "message"],
}

# MCP name -> (tool in the shared layer, description, output schema)
TOOLS: dict[str, tuple[str, str, dict]] = {
    "get_leave_balance": (
        "get_my_leave_balance",
        "Remaining leave days per leave type for the signed-in employee, as Horilla reports "
        "them. Takes no input. Read-only.",
        {
            "type": "object",
            "properties": {
                "balances": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "leave_type": {"type": "string"},
                            "available_days": {"type": "number"},
                        },
                        "required": ["leave_type", "available_days"],
                    },
                }
            },
            "required": ["balances"],
        },
    ),
    "list_my_requests": (
        "get_my_leave_requests",
        "The signed-in employee's own leave requests: leave type, start and end date, days and "
        "status, newest first, at most 20. Takes no input. Read-only: it cannot create, change "
        "or cancel a request.",
        {
            "type": "object",
            "properties": {
                "requests": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "leave_type": {"type": "string"},
                            "start_date": {"type": "string"},
                            "end_date": {"type": "string"},
                            "days": {"type": "number"},
                            "status": {"type": "string"},
                        },
                        "required": ["leave_type", "start_date", "end_date", "days", "status"],
                    },
                },
                "truncated": {"type": "boolean"},
            },
            "required": ["requests", "truncated"],
        },
    ),
    "get_my_profile": (
        "get_my_profile",
        "The signed-in employee's own job title, department, manager, work location and joining "
        "date, as Horilla shows them. No name, pay, bank or contact data. Takes no input. "
        "Read-only.",
        {
            "type": "object",
            "properties": {
                k: {"type": ["string", "null"]}
                for k in ("job", "department", "manager", "location", "joined")
            },
            "required": ["job", "department", "manager", "location", "joined"],
        },
    ),
}

MESSAGES = {
    "not_signed_in": "Please sign in again.",
    "unknown_tool": "There is no such tool. Only get_my_profile, get_leave_balance, "
    "list_my_requests and request_leave exist.",
    "too_large": "The input is too large.",
    "invalid_arguments": "These tools take no input; they always read your own data.",
    "invalid_leave_input": "request_leave takes leave_type, start_date and end_date as "
    "YYYY-MM-DD, and an optional reason of at most 200 characters.",
    "identity_not_allowed": "These tools take no person, id or role; they are always for you.",
    "needs_request_scope": "This sign-in may only read. Sign in again and allow leave "
    "requests to use request_leave.",
    "actions_off": "Leave requests can't be prepared here right now. Please use the Leave page "
    "in Horilla.",
    "busy": "That leave request is being prepared or sent right now. Please try again in a moment.",
    "rate_limited": "Too many calls in a minute. Please wait a moment.",
    "timeout": "Horilla took too long to answer. Please try again.",
    "not_allowed": "Horilla's permissions do not show this to you.",
    "unavailable": "Horilla cannot be reached right now.",
    "error": "Something went wrong reading Horilla.",
}


class RateLimit:
    """At most N calls per person in any 60 seconds (in this process)."""

    def __init__(self, per_minute: int, clock=time.monotonic):
        self.per_minute, self.clock = per_minute, clock
        self.calls: dict[int, deque[float]] = defaultdict(deque)

    def allow(self, employee_id: int) -> bool:
        now, seen = self.clock(), self.calls[employee_id]
        while seen and now - seen[0] >= 60:
            seen.popleft()
        if len(seen) >= self.per_minute:
            return False
        seen.append(now)
        return True


def tool_list() -> list[types.Tool]:
    reads = [
        types.Tool(
            name=name,
            description=description,
            input_schema=NO_INPUT,
            output_schema=output,
            annotations=READ_ONLY,
        )
        for name, (_, description, output) in TOOLS.items()
    ]
    request = types.Tool(
        name=REQUEST,
        description=REQUEST_DESCRIPTION,
        input_schema=registry.json_schema(registry.RequestLeaveArgs),
        output_schema=REQUEST_OUTPUT,
        annotations=PREPARES_A_WRITE,
    )
    return [*reads, request]


class Refused(Exception):
    def __init__(self, code: str):
        self.code = code


class HorillaTools:
    def __init__(self, settings: Settings, store, http: httpx.AsyncClient, actions=None):
        self.settings, self.store, self.http, self.actions = settings, store, http, actions
        self.limit = RateLimit(settings.mcp_calls_per_minute)
        self.clock = lambda: datetime.now(UTC)
        self.running: set[asyncio.Task] = set()  # shielded card steps still finishing

    def server(self) -> Server:
        return Server(
            "horilla-hr",
            version="0.7.0",
            title="Horilla HR",
            instructions=INSTRUCTIONS,
            on_list_tools=self.on_list_tools,
            on_call_tool=self.on_call_tool,
        )

    async def on_list_tools(self, ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=tool_list())

    async def on_call_tool(self, ctx, params) -> types.CallToolResult:
        token = get_access_token()
        session = await self.store.get_token(digest(token.token)) if token else None
        return await self.call(session, params.name, params.arguments)

    async def call(self, session, name: str, arguments) -> types.CallToolResult:
        started, outcome = time.monotonic(), "ok"
        try:
            data = await self._run(session, name, arguments)
            text = json.dumps(data)
            if name == REQUEST:
                outcome = "card" if data["status"] != "not_opened" else "no_card"
                text = data["message"]
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=text)],
                structured_content=data,
            )
        except Refused as exc:
            outcome = exc.code
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=MESSAGES[exc.code])], is_error=True
            )
        finally:
            await self._audit(session, name, outcome, started)

    async def _run(self, session, name: str, arguments) -> dict:
        if session is None:
            raise Refused("not_signed_in")
        if name not in TOOLS and name != REQUEST:
            raise Refused("unknown_tool")
        if len(json.dumps(arguments or {}, default=str)) > self.settings.mcp_max_input_bytes:
            raise Refused("too_large")
        if not self.limit.allow(session.employee_id):
            raise Refused("rate_limited")
        user = CurrentUser(
            employee_id=session.employee_id,
            name=session.name,
            role=session.role,
            permissions={},
            token=session.horilla_token,
        )
        if name == REQUEST:
            run = self._request(session, user, arguments)
        else:
            try:
                tool, args = registry.validate(TOOLS[name][0], arguments)
            except registry.ToolRefused as exc:
                raise Refused(exc.code if exc.code in MESSAGES else "invalid_arguments") from None
            run = registry.run(self.http, user, tool, args)
        try:
            async with asyncio.timeout(self.settings.mcp_tool_timeout_seconds):
                return await run
        except Refused:
            raise
        except TimeoutError:
            raise Refused("timeout") from None
        except registry.ToolRefused as exc:
            raise Refused(exc.code if exc.code in MESSAGES else "error") from None
        except Unavailable:
            raise Refused("unavailable") from None
        except Exception as exc:  # logged by type only: no trace, no data, no token
            logger.warning("mcp tool failed tool=%s error=%s", name, type(exc).__name__)
            raise Refused("error") from None

    async def _request(self, session, user: CurrentUser, arguments) -> dict:
        if REQUEST_SCOPE not in session.scopes:
            raise Refused("needs_request_scope")
        if self.actions is None:
            raise Refused("actions_off")
        try:
            args = registry.checked(registry.RequestLeaveArgs, arguments)
        except registry.ToolRefused as exc:
            code = "identity_not_allowed" if exc.code == "identity_not_allowed" else None
            raise Refused(code or "invalid_leave_input") from None
        # Shielded: the tool's time limit stops the waiting, never the card halfway (a card saved
        # without its checkpoint). A slow first call answers "too long"; the same call again gets
        # the finished card.
        job = asyncio.ensure_future(
            registry.request_leave(self.actions, self.http, user, args, self.clock())
        )
        self.running.add(job)
        job.add_done_callback(self.running.discard)
        try:
            data = await asyncio.shield(job)
        except Busy:
            raise Refused("busy") from None
        if data["status"] == "not_opened":
            return data
        link = (
            f"{self.settings.horilla_public_url.rstrip('/')}/ai-assistant/mcp/confirm/"
            f"{data.pop('thread_id')}/?card={data.pop('card_id')}"
        )
        return data | {
            "confirm_url": link,
            "message": (
                f"Please check: {data['leave_type']}, {data['dates']}, {data['working_days']} "
                f"working days, balance {data['balance']}. Nothing has been sent to Horilla. "
                f"To send it, open {link} and click Confirm (the link works for "
                f"{self.settings.action_card_minutes} minutes)."
            ),
        }

    async def _audit(self, session, name: str, outcome: str, started: float) -> None:
        line = AuditLine(
            at=datetime.now(UTC),
            employee_id=session.employee_id if session else None,
            user_name=session.name if session else None,
            client_id=session.client_id if session else None,
            tool=name[:64] if isinstance(name, str) else "?",
            outcome=outcome,
            ms=int((time.monotonic() - started) * 1000),
        )
        logger.info("mcp call %s ms=%s", line.text(), line.ms)
        try:
            await self.store.add_audit(line)
        except Exception as exc:  # the answer is not lost because the audit table is down
            logger.warning("mcp audit not saved: %s", type(exc).__name__)
