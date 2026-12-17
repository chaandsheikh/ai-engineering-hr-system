"""The one HR tool layer (Phase 7): every approved, read-only tool is written here once. Two thin
adapters use it: the direct path (app/services/assistant.py, Claude tool calling in our own loop)
and the MCP server (app/mcp/server.py). Each tool:
  * has a closed JSON schema (no extra fields) with no field that could name a person, company
    or role, so "my" is always the verified user from the forwarded token. The API's
    `strict: true` is not used: it cannot be combined with the citations that
    search_hr_policies returns, so Pydantic checks every argument here instead;
  * is validated again here (unknown tool, unknown or bad arguments, identity fields -> refused);
  * calls Horilla with the user's own token, so Horilla's permissions decide what comes back;
  * returns only the fields an answer needs, as data.

Arithmetic (days left after planned leave) is done here in Python, never by the model.
There is no generic HTTP, SQL or URL tool. search_hr_policies reads the assistant's own policy
index and is run by app/services/assistant.py, which checks the citations.

One write, request_leave (Phase 7.2), is kept apart from TOOLS so the direct path's Claude can
never be offered it. It writes nothing either: it opens the Phase 6 confirm card, and only the
employee's own click on the confirm page sends the request to Horilla."""

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Annotated, Any

import httpx
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError

from app.clients.horilla import NotAllowed, NotFound, get_all
from app.core.identity import CurrentUser
from app.tools import hr

# Argument names that would choose whose data is read. Never accepted, whatever the tool.
IDENTITY_KEYS = {
    "employee",
    "employee_id",
    "employee_name",
    "user",
    "user_id",
    "username",
    "email",
    "name",
    "person",
    "company",
    "company_id",
    "role",
    "manager",
    "token",
    "as_user",
    "on_behalf_of",
}


SEARCH = "search_hr_policies"
REQUEST_LEAVE = "request_leave"
DEFAULT_LEAVE_TYPE = "Annual Leave"
REASON_LENGTH = 200


class NoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlanArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days_to_take: float = Field(gt=0, le=60)
    leave_type: str = Field(default="Annual Leave", min_length=1, max_length=40)
    minimum_remaining: float | None = Field(default=None, ge=0, le=365)


class SearchArgs(BaseModel):
    """The question text and nothing else: who is asking comes from the token."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=300)


def _iso_day(value: Any) -> date:
    """Only a YYYY-MM-DD string: no timestamps, no numbers, no other formats."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("a date as YYYY-MM-DD")
    return date.fromisoformat(value)


Day = Annotated[date, BeforeValidator(_iso_day)]


class RequestLeaveArgs(BaseModel):
    """The leave and nothing else: whose leave it is comes from the sign-in."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    leave_type: str = Field(default=DEFAULT_LEAVE_TYPE, min_length=1, max_length=40)
    start_date: Day
    end_date: Day | None = None
    reason: str = Field(default="", max_length=REASON_LENGTH)


class ToolRefused(Exception):
    """The request is not run. `code` is returned to Claude as an error tool_result."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[BaseModel]
    run: Callable[[httpx.AsyncClient, CurrentUser, Any], Awaitable[Any]] | None

    def definition(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": json_schema(self.args),
        }


def json_schema(model: type[BaseModel]) -> dict:
    schema = model.model_json_schema()
    schema.pop("title", None)
    for prop in schema.get("properties", {}).values():
        prop.pop("title", None)
    schema["additionalProperties"] = False
    schema.setdefault("properties", {})
    return schema


async def _balance(http, user, _args) -> dict:
    rows = await hr.leave_balances(http, user)
    return {"balances": [asdict(b) for b in rows]}


# Horilla lists newest first; a longer history is cut here, and the answer says so.
MAX_REQUESTS = 20


async def _requests(http, user, _args) -> dict:
    rows = await hr.my_leave_requests(http, user)
    out = [{k: v for k, v in asdict(r).items() if k != "employee"} for r in rows[:MAX_REQUESTS]]
    return {"requests": out, "truncated": len(rows) > MAX_REQUESTS}


async def _profile(http, user, _args) -> dict:
    p = await hr.my_profile(http, user)
    return {
        "job": p.job,
        "department": p.department,
        "manager": p.manager,
        "location": p.location,
        "joined": p.joined,
    }


async def _attendance(http, user, _args) -> dict:
    rows = await get_all(http, "/api/v1/attendance/my-attendance/", user.token, max_pages=1)
    keep = ("attendance_date", "attendance_clock_in", "attendance_clock_out")
    out = [
        {k: r.get(k) for k in keep} | {"worked_hours": r.get("attendance_worked_hour")}
        for r in rows[:20]
    ]
    return {"records": out, "note": "most recent first, at most 20"}


async def _plan(http, user, args: PlanArgs) -> dict:
    balances = await hr.leave_balances(http, user)
    wanted = args.leave_type.strip().casefold()
    match = next((b for b in balances if b.leave_type.casefold() == wanted), None)
    if match is None:
        raise ToolRefused(
            "unknown_leave_type",
            "No such leave type for you. Known types: " + ", ".join(b.leave_type for b in balances),
        )
    remaining = round(match.available_days - args.days_to_take, 2)
    result = {
        "leave_type": match.leave_type,
        "available_days_now": match.available_days,
        "days_to_take": args.days_to_take,
        "remaining_after": remaining,
        "enough_balance_for_this_leave": remaining >= 0,
        "note": "Based on the balance Horilla reports now.",
    }
    if args.minimum_remaining is not None:
        result["minimum_wanted_after"] = args.minimum_remaining
        result["meets_minimum"] = remaining >= args.minimum_remaining
        result["days_short_of_minimum"] = round(max(0.0, args.minimum_remaining - remaining), 2)
        # So "how many could I take instead?" is answered by code, not by the model.
        result["most_days_you_can_take_and_keep_minimum"] = round(
            max(0.0, match.available_days - args.minimum_remaining), 2
        )
    return result


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in (
        Tool(
            "get_my_leave_balance",
            "The signed-in employee's own remaining leave days per leave type, from Horilla. "
            "Use for any question about how much leave, holiday or days off they have left.",
            NoArgs,
            _balance,
        ),
        Tool(
            "get_my_leave_requests",
            "The signed-in employee's own leave requests (type, dates, days, status).",
            NoArgs,
            _requests,
        ),
        Tool(
            "get_my_profile",
            "The signed-in employee's own job title, department, manager, location and "
            "joining date. No pay or contact data.",
            NoArgs,
            _profile,
        ),
        Tool(
            "get_my_attendance",
            "The signed-in employee's own recent attendance: date, clock-in, clock-out, "
            "worked hours.",
            NoArgs,
            _attendance,
        ),
        Tool(
            "plan_leave",
            "Works out, in code, what the signed-in employee's balance of one leave type would "
            "be after taking a number of days, and optionally whether at least "
            "`minimum_remaining` days would be left. Reads the current balance itself; never "
            "pass a balance. Use for any 'if I take N days, will I still have...' question.",
            PlanArgs,
            _plan,
        ),
        Tool(
            SEARCH,
            "Searches the company's current HR policies that apply to the signed-in employee. "
            "Use for any question about a rule, benefit, entitlement or procedure. Write the "
            "query in the words an HR policy handbook would use, short and without names: "
            "'I broke my leg' -> 'sick leave reporting and evidence'; 'can I log on at 11?' -> "
            "'core hours start time'.",
            SearchArgs,
            None,
        ),
    )
}


def definitions(with_search: bool = True) -> list[dict]:
    return [t.definition() for t in TOOLS.values() if with_search or t.name != SEARCH]


def validate(name: str, raw: Any) -> tuple[Tool, BaseModel]:
    tool = TOOLS.get(name)
    if tool is None:
        raise ToolRefused("unknown_tool", f"There is no tool called {name!r}.")
    return tool, checked(tool.args, raw)


def checked(model: type[BaseModel], raw: Any) -> BaseModel:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ToolRefused("invalid_arguments", "Arguments must be an object.")
    forged = IDENTITY_KEYS & {str(k).casefold() for k in raw}
    if forged:
        raise ToolRefused(
            "identity_not_allowed",
            "Tools always act for the signed-in user; they take no person, company or role.",
        )
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        fields = ", ".join(".".join(str(p) for p in e["loc"]) or "-" for e in exc.errors())
        raise ToolRefused("invalid_arguments", f"Invalid arguments: {fields}.") from None


async def run(http: httpx.AsyncClient, user: CurrentUser, tool: Tool, args: BaseModel) -> dict:
    """Run one validated tool as the user and return its data. Both adapters call this."""
    try:
        data = await tool.run(http, user, args)
    except (NotAllowed, NotFound):
        raise ToolRefused(
            "not_allowed", "Horilla's permissions do not show this to the user."
        ) from None
    return _whole_numbers(data)


async def request_leave(
    actions, http: httpx.AsyncClient, user: CurrentUser, args: RequestLeaveArgs, now: datetime
) -> dict:
    """Opens the Phase 6 confirm card for these details (actions: app.actions.service.Actions).
    Nothing is sent to Horilla here. Returns the card's facts, or the one question or reason
    why no card was opened. Never the person's name: their surname does not reach a model."""
    reply = await actions.propose(
        http,
        user,
        {
            "leave_type": args.leave_type,
            "start_date": args.start_date.isoformat(),
            "end_date": (args.end_date or args.start_date).isoformat(),
            "reason": " ".join(args.reason.split()),
        },
        now,
    )
    if reply.outcome != "card":
        return {"status": "not_opened", "message": reply.reply}
    card, lines = reply.card, dict(reply.card["lines"])
    return {
        "status": "waiting_for_your_confirmation",
        "leave_type": lines["Leave type"],
        "dates": lines["Dates"],
        "working_days": lines["Working days"],
        "balance": lines["Balance"],
        "thread_id": card["thread_id"],
        "card_id": card["card_id"],
        "expires_at": card["expires_at"],
    }


async def execute(http: httpx.AsyncClient, user: CurrentUser, tool: Tool, args: BaseModel) -> str:
    """The direct path's adapter: the JSON text of the tool_result Claude reads."""
    return json.dumps({"data": await run(http, user, tool, args)}, default=str)


def _whole_numbers(value):
    """12.0 -> 12, so Claude repeats "12 days" exactly as the rules route says it."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {k: _whole_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_whole_numbers(v) for v in value]
    return value
