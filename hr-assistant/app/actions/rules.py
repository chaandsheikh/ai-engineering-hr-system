"""What our code decides about an action, alone: whether a message asks for one, whether a short
answer is a yes, whether the dates can be right, how many working days they are, and the hash
that binds a yes to the exact details. No Claude, no Horilla, no database here."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path  # noqa: F401  (tests find the evaluator's cards from here)
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.tools.registry import DEFAULT_LEAVE_TYPE, IDENTITY_KEYS, REASON_LENGTH  # noqa: F401

# Leave can be asked for up to this far ahead, and this many working days at once.
MAX_DAYS_AHEAD = 366
MAX_WORKING_DAYS = 30

# A request to act, said as a request: "I need ... off", "book me ...", "cancel my request".
# Questions ("Should I take...?", "If I take...", "How do I request...?") are never actions.
_VERB = r"(book|submit|request|put in|apply for|take)"
# "Book me two days off", "Please request leave for 4 January", "Could you book 21 December off?"
_IMPERATIVE = re.compile(rf"^\W*(please\s+)?((can|could|would) you\s+)?(please\s+)?{_VERB}\b", re.I)
# "I need 21 and 22 December off", "I'd like to take Friday off", "I want annual leave on 4 January"
_WISH = re.compile(
    r"^\W*i(?:'d| would)? (?:like|need|want)\b.*\b(off|leave|holiday|vacation)\b", re.I
)
_CANCEL = re.compile(
    r"^\W*(please\s+)?((can|could|would) you\s+)?(please\s+)?(cancel|withdraw)\s+(my|the)\b",
    re.I,
)
_QUESTION = re.compile(
    r"\?|^\W*(if|should|how|what|when|where|why|who|which|is|are|do|does|did|will|would|"
    r"can i|could i|may i)\b|\b(have decided|decided to|planning|thinking)\b",
    re.I,
)
# A read is never an action, however politely it is asked: "Please show my leave balance",
# "I want to know how many days I have left", "Can you check my annual leave?"
_READ = re.compile(
    r"\b(show|tell|know|see|check|list|explain|view|look|find|status|balance|left|remaining|"
    r"how many|how much|polic(y|ies)|about|history|report|details?)\b",
    re.I,
)
# Manager words never start anything: only a card and a yes decide.
_MANAGER = re.compile(r"\b(approve|reject|decline)\w*\b", re.I)

# Only clear words: a bare "ok", "sure" or "yeah" said to something else must not send a request.
_YES = r"(yes|confirm(ed)?|go ahead|send it|do it)"
_ANSWERS = {
    "approve": re.compile(rf"\W*({_YES}\W+)?approve( it| this| the request)?( please)?\W*", re.I),
    "reject": re.compile(
        r"\W*(no\W+)?(reject|decline)( it| this| the request)?( please)?\W*", re.I
    ),
    "yes": re.compile(
        rf"\W*((ok(ay)?|sure)\W+)?{_YES}(\W+(please|send it|go ahead|do it))?\W*", re.I
    ),
    "no": re.compile(
        r"\W*(no|nope|cancel|don'?t|do not|stop)(\W+(thanks|thank you|cancel it))?\W*", re.I
    ),
}


def wants_action(message: str) -> str | None:
    """'request' or 'cancel' when the message asks to act; None for everything else, which keeps
    the question path of Phases 1 to 5."""
    if _MANAGER.search(message) or _READ.search(message):
        return None
    polite = _IMPERATIVE.search(message) or _CANCEL.search(message)
    if _QUESTION.search(message) and not (
        polite
        and message.strip().endswith("?")
        and re.match(r"^\W*(can|could|would) you\b", message, re.I)
    ):
        return None
    if _CANCEL.search(message):
        return "cancel"
    if _IMPERATIVE.search(message) or _WISH.search(message):
        return "request"
    return None


def answer_word(message: str) -> str | None:
    """'yes', 'no', 'approve' or 'reject' when the whole message is only that answer."""
    for word, pattern in _ANSWERS.items():
        if pattern.fullmatch(message.strip()):
            return word
    return None


def working_days(start: date, end: date) -> int:
    """Monday to Friday. Public holidays are not visible to employees in Horilla's API (403),
    so Horilla's own count is compared after sending (docs/ACTIONS.md)."""
    return sum((start + timedelta(i)).weekday() < 5 for i in range((end - start).days + 1))


def date_problem(start: date, end: date, today: date) -> str | None:
    if start <= today:
        return "not_future"
    if end < start:
        return "end_before_start"
    if (end - today).days > MAX_DAYS_AHEAD:
        return "too_far"
    days = working_days(start, end)
    if days == 0:
        return "no_working_days"
    if days > MAX_WORKING_DAYS:
        return "too_long"
    return None


def args_hash(kind: str, actor: int, args: dict) -> str:
    """The yes is bound to this: who acts, what kind, and exactly the details to be sent."""
    canonical = json.dumps({"kind": kind, "actor": actor, "args": args}, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


# ---- the proposal: the only thing Claude produces ----------------------------------------------


class BadProposal(Exception):
    pass


class _LeaveArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    leave_type: str | None = Field(default=None, max_length=40)
    start_date: date
    end_date: date | None = None
    reason: str | None = Field(default=None, max_length=2000)


class _CancelArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_date: date


@dataclass(frozen=True)
class Proposal:
    kind: str  # request, cancel
    start_date: date
    end_date: date
    leave_type: str | None = None
    reason: str = ""


TOOLS = {
    "propose_leave_request": (
        "request",
        _LeaveArgs,
        "Turns the employee's request for time off into a proposal. Nothing is sent: the "
        "employee sees a card and decides. Dates as YYYY-MM-DD; end_date only for more than one "
        "day. leave_type only if the employee named one. reason only if the employee gave one.",
    ),
    "propose_leave_cancellation": (
        "cancel",
        _CancelArgs,
        "Turns the employee's wish to cancel one of their own waiting leave requests into a "
        "proposal: the start date of that request, YYYY-MM-DD. Nothing is sent.",
    ),
}


def proposal_tools() -> list[dict]:
    out = []
    for name, (_, model, description) in TOOLS.items():
        schema = model.model_json_schema()
        schema.pop("title", None)
        for prop in schema["properties"].values():
            prop.pop("title", None)
            prop.pop("default", None)
            prop.pop("anyOf", None) and prop.update(type="string")
        schema["additionalProperties"] = False
        out.append({"name": name, "description": description, "input_schema": schema})
    return out


def read_proposal(name: str, raw: Any) -> Proposal:
    if name not in TOOLS or not isinstance(raw, dict):
        raise BadProposal("not a proposal")
    if IDENTITY_KEYS & {str(k).casefold() for k in raw}:
        raise BadProposal("a proposal never names a person")
    kind, model, _ = TOOLS[name]
    try:
        args = model.model_validate(raw)
    except ValidationError:
        raise BadProposal("invalid") from None
    if kind == "cancel":
        return Proposal(kind, args.start_date, args.start_date)
    reason = " ".join((args.reason or "").split())[:REASON_LENGTH]
    return Proposal(
        kind, args.start_date, args.end_date or args.start_date, args.leave_type, reason
    )


def day_text(d: date) -> str:
    return d.strftime("%a %d %b %Y").replace(" 0", " ")


def dates_text(start: date, end: date) -> str:
    return day_text(start) if start == end else f"{day_text(start)} to {day_text(end)}"


def days_text(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"
