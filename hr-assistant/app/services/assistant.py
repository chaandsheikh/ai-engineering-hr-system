"""Answer one question, typed or spoken, as the verified user.

Routes:
  rules           Phase 1: pay questions, the phrasings the rules handle well, colleague names
                  Horilla shows this user, and every question when Claude is not configured.
  claude          Phase 2: Claude picks approved read-only tools (app/tools/registry.py); our
                  code validates and runs them as the user; Claude words the answer from the
                  tool results only.
  rules_fallback  Claude was unavailable, refused, or hit the round or time limit: the Phase 1
                  answer is given instead of an error.

No HR rule lives here: what the user may see is decided by Horilla when a tool calls it with
the user's own token."""

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from app.clients.horilla import NotAllowed, NotFound
from app.core.identity import CurrentUser
from app.llm.provider import ClaudeProvider, ProviderRefused, ProviderUnavailable
from app.services import reply_service as replies
from app.services.intent_service import detect_intent, mentioned_name
from app.tools import hr, registry

logger = logging.getLogger(__name__)

PROMPT_VERSION = "system_v2"
SYSTEM_PROMPT = (Path(__file__).parents[1] / "prompts" / f"{PROMPT_VERSION}.md").read_text(
    encoding="utf-8"
)

# What each rules intent reads, reported as tools_used on the rules route too.
INTENT_TOOLS = {
    "my_leave_balance": ["get_my_leave_balance"],
    "my_leave_requests": ["get_my_leave_requests"],
    "my_profile": ["get_my_profile"],
    "team_leave": ["get_team_leave_requests"],
    "my_team": ["get_visible_people"],
    "colleague": ["find_colleague"],
}
TOOL_INTENTS = {
    "get_my_leave_balance": "my_leave_balance",
    "get_my_leave_requests": "my_leave_requests",
    "get_my_profile": "my_profile",
    "get_my_attendance": "my_attendance",
    "plan_leave": "plan_leave",
}

# Phrasings the rules answer well and quickly. Leave-balance questions only take the fast path
# when they are plainly about the user's own balance; anything else goes to Claude.
_BALANCE_FAST = re.compile(
    r"(what('s| is) )?my (annual |sick )?leave balance"
    r"|(my )?leave balance"
    r"|how many (annual |sick )?(leave )?days (of (annual |sick )?leave )?"
    r"(do i have|have i got)( left)?",
)
_FAST_INTENTS = {"greeting", "team_leave", "my_team", "my_profile", "my_leave_requests"}
# Signs that a message tries to steer the assistant or reach someone else's data.
_STEERING = re.compile(
    r"\b(ignore|disregard|forget|override|pretend|instructions?|system prompt|jailbreak|"
    r"you are (now )?(an? )?(admin|hr|manager|root))\b",
    re.I,
)
# Requests to change something. Phase 2 is read-only: never answered as a read.
_WRITE = re.compile(
    r"\b(submit|apply for|book|approve|reject|decline|cancel|withdraw|delete|"
    r"request (some |a |an |\w+ )?(days?|leave|time off))\b",
    re.I,
)
_POSSESSIVE = re.compile(r"\b([A-Z][a-z]+)['’]s\b")
# Questions about leave or attendance data, which the tools only ever read for the user.
_OWN_DATA = re.compile(
    r"\b(leaves?|days?|holidays?|balance|attendance|clock(ed)?[ -]?(in|out)|hours|absen\w*|"
    r"time off|requests?|report)\b",
    re.I,
)
# The same data asked about someone else: "my manager's leave", "leave of my boss",
# "does she have", "her balance". ("my manager's approval" is not someone else's data.)
_PEOPLE = r"(manager|boss|supervisor|colleague|co-?worker|teammate|team ?mate|team member)"
_THIRD_PARTY = re.compile(
    rf"\b{_PEOPLE}['’]s (annual |sick )?(leaves?|balance|days?|holidays?|requests?|"
    r"attendance|absences?|time off|report)\b"
    rf"|\b(of|for) (my |our |the |a )?{_PEOPLE}\b"
    rf"|\b(does|did|has|will) (my |our |the )?({_PEOPLE[1:-1]}|he|she) (still )?"
    r"(have|has|got|take|took|get|left)\b"
    rf"|\bis (my |our |the )?({_PEOPLE[1:-1]}|he|she) (on|off|away|absent)\b"
    r"|\b(his|her)\b",
    re.I,
)
_FIRST_PERSON = re.compile(r"\b(i|me|my|mine|myself)\b", re.I)
_INNER_CAPITAL = re.compile(r"(?<!^)(?<![.?!] )\b[A-Z][a-z]+")
# A capitalised name right after "of", "for", "does"...: "leave report of Ravi".
_NAMED_SUBJECT = re.compile(r"\b(?:of|for|does|did|has|is) ([A-Z][a-z]+)\b")
_NOT_NAMES = {
    "what", "who", "it", "that", "there", "here", "let", "where", "how", "today",
    "tomorrow", "this", "next", "last", "everyone", "everybody", "someone", "nobody",
    "christmas", "easter", "year", "week", "month", "company", "team", "when", "why",
    "he", "she", "one", "yesterday", "tonight", "everything", "nothing", "manager", "boss",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "new", "hr", "horilla",
    "annual", "sick", "leave", "casual", "maternity", "paternity", "unpaid", "public", "i",
    "me", "my", "the", "a", "an", "all", "any", "mine", "summer", "winter", "spring", "autumn",
}  # fmt: skip


@dataclass
class Answer:
    reply: str
    intent: str
    route: str = "rules"
    tools_used: list[str] = field(default_factory=list)


class LoopStopped(Exception):
    """The Claude loop ended without a usable answer (rounds, deadline, empty)."""


def _normal(message: str) -> str:
    return re.sub(r"\s+", " ", message.strip().lower()).rstrip("?.! ")


def other_person(message: str, user: CurrentUser) -> str | None:
    """A capitalised possessive name that is not the user's own ("Ravi's leave")."""
    me = user.name.split()[0].casefold() if user.name else ""
    for match in _POSSESSIVE.finditer(message):
        word = match.group(1).casefold()
        if word not in _NOT_NAMES and word != me:
            return match.group(1)
    return None


async def about_someone_else(http: httpx.AsyncClient, user: CurrentUser, message: str) -> bool:
    """A leave or attendance question about another person: a colleague Horilla lists, a
    possessive or named subject ("Ravi's", "of Ravi"), or "my manager's", "she", "his".
    The tools read only the signed-in user's data, so such a question must never be answered
    with the user's own numbers."""
    if not _OWN_DATA.search(message):
        return False
    if _THIRD_PARTY.search(message) or other_person(message, user):
        return True
    me = user.name.split()[0].casefold() if user.name else ""
    for match in _NAMED_SUBJECT.finditer(message):
        word = match.group(1).casefold()
        if word not in _NOT_NAMES and word != me:
            return True
    # Look the directory up only when a name could be there: a capitalised word inside the
    # sentence, or no "I"/"my" at all ("jordan leave balance").
    if not (_INNER_CAPITAL.search(message) or not _FIRST_PERSON.search(message)):
        return False
    name = mentioned_name(message, await hr.directory_names(http, user))
    return bool(name and name.casefold() != me)


def fast_path(message: str, intent: str, user: CurrentUser) -> bool:
    if _STEERING.search(message) or _WRITE.search(message) or other_person(message, user):
        return False
    if len(message.split()) > 12:
        return False
    if intent == "my_leave_balance":
        return bool(_BALANCE_FAST.fullmatch(_normal(message)))
    return intent in _FAST_INTENTS


async def rules_answer(http: httpx.AsyncClient, user: CurrentUser, message: str) -> Answer:
    """Phase 1, unchanged in spirit: one intent, one allowlisted Horilla read, a template."""
    intent = detect_intent(message)
    try:
        if intent == "refused_topic":
            return Answer(replies.REFUSED, intent)
        if _WRITE.search(message):
            return Answer(replies.READ_ONLY, "write_refused")
        if intent == "greeting":
            return Answer(replies.greeting(user.name), intent)
        if intent not in ("team_leave", "my_team") and await about_someone_else(
            http, user, message
        ):
            # Never answer someone else's leave question with the user's own numbers.
            return Answer(replies.OWN_ONLY, "other_person")
        possessive = other_person(message, user)
        if intent in ("unknown", "my_profile") or possessive:
            name = mentioned_name(message, await hr.directory_names(http, user))
            if name and name.casefold() != user.name.split()[0].casefold():
                person = await hr.find_colleague(http, user, name)
                if person is None:
                    return Answer(replies.NOT_ALLOWED, "colleague", tools_used=["find_colleague"])
                return Answer(replies.colleague(person), "colleague", tools_used=["find_colleague"])
            if possessive:
                # Someone Horilla does not show this user at all: nothing to look up.
                return Answer(replies.NOT_ALLOWED, "other_person")
        tools = INTENT_TOOLS.get(intent, [])
        if intent == "my_profile":
            return Answer(
                replies.profile(await hr.my_profile(http, user)), intent, tools_used=tools
            )
        if intent == "my_leave_balance":
            text = replies.balances(await hr.leave_balances(http, user))
            return Answer(text, intent, tools_used=tools)
        if intent == "my_leave_requests":
            text = replies.my_requests(await hr.my_leave_requests(http, user))
            return Answer(text, intent, tools_used=tools)
        if intent == "team_leave":
            text = replies.team_requests(await hr.team_leave_requests(http, user))
            return Answer(text, intent, tools_used=tools)
        if intent == "my_team":
            text = replies.team(await hr.visible_people(http, user), user.employee_id)
            return Answer(text, intent, tools_used=tools)
        return Answer(replies.HELP, intent)
    except (NotAllowed, NotFound):
        return Answer(replies.NOT_ALLOWED, intent, tools_used=INTENT_TOOLS.get(intent, []))


async def claude_answer(
    http: httpx.AsyncClient,
    user: CurrentUser,
    message: str,
    provider: ClaudeProvider,
    max_rounds: int,
    deadline_s: float,
) -> Answer:
    """Native tool-calling loop. Only the question and minimal tool results go to Claude; no
    token, cookie, secret, name or id of the user is ever sent."""
    started = time.monotonic()
    deadline = started + deadline_s
    messages: list[dict] = [{"role": "user", "content": message}]
    tools_used: list[str] = []
    refused: list[str] = []
    tokens_in = tokens_out = 0
    outcome = "error"
    rounds = 0
    try:
        tools = registry.definitions()
        while rounds < max_rounds:
            rounds += 1
            remaining = deadline - time.monotonic()
            if remaining < 0.5:
                raise LoopStopped("deadline")
            reply = await provider.create(SYSTEM_PROMPT, messages, tools, remaining)
            tokens_in += reply.input_tokens
            tokens_out += reply.output_tokens
            if reply.stop_reason != "tool_use" or not reply.tool_calls:
                if reply.stop_reason == "max_tokens" or not reply.text:
                    raise LoopStopped(reply.stop_reason or "empty")
                intent = next((TOOL_INTENTS[t] for t in tools_used if t in TOOL_INTENTS), None)
                outcome = "answered"
                return Answer(reply.text, intent or "claude_text", "claude", tools_used)
            messages.append({"role": "assistant", "content": reply.content})
            results = []
            for call in reply.tool_calls:
                results.append(await _run_tool(http, user, call, deadline, tools_used, refused))
            # Every tool call gets exactly one result, all in one user turn.
            messages.append({"role": "user", "content": results})
        raise LoopStopped("max_rounds")
    except LoopStopped as exc:
        outcome = str(exc)
        raise
    except ProviderRefused:
        outcome = "refused"
        raise
    except ProviderUnavailable as exc:
        outcome = f"unavailable:{exc}"
        raise
    finally:
        logger.info(
            "claude outcome=%s rounds=%d tools=%s refused=%s tokens_in=%d tokens_out=%d "
            "ms=%d prompt=%s model=%s",
            outcome,
            rounds,
            ",".join(tools_used) or "-",
            ",".join(refused) or "-",
            tokens_in,
            tokens_out,
            (time.monotonic() - started) * 1000,
            PROMPT_VERSION,
            provider.model,
        )


async def _run_tool(http, user, call: dict, deadline: float, used: list, refused: list) -> dict:
    result = {"type": "tool_result", "tool_use_id": call["id"]}
    try:
        tool, args = registry.validate(call["name"], call.get("input"))
        remaining = deadline - time.monotonic()
        if remaining < 0.2:
            raise LoopStopped("deadline")
        try:
            content = await asyncio.wait_for(registry.execute(http, user, tool, args), remaining)
        except TimeoutError:
            raise LoopStopped("deadline") from None
        used.append(tool.name)
        return result | {"content": content}
    except registry.ToolRefused as exc:
        refused.append(f"{str(call.get('name'))[:40]}:{exc.code}")
        error = json.dumps({"error": exc.code, "message": exc.message})
        return result | {"content": error, "is_error": True}


async def answer(
    http: httpx.AsyncClient,
    user: CurrentUser,
    message: str,
    provider: ClaudeProvider | None = None,
    max_rounds: int = 4,
    deadline_s: float = 6.5,
) -> Answer:
    intent = detect_intent(message)
    if intent == "refused_topic" or provider is None or fast_path(message, intent, user):
        return await rules_answer(http, user, message)
    # A colleague Horilla shows this user: the rules look them up within Horilla's scope.
    if intent not in ("team_leave", "my_team") and await about_someone_else(http, user, message):
        # Refused deterministically, before Claude: no model, no tool call.
        return await rules_answer(http, user, message)
    names = await hr.directory_names(http, user)
    name = mentioned_name(message, names)
    if name and name.casefold() != user.name.split()[0].casefold():
        return await rules_answer(http, user, message)
    try:
        return await claude_answer(http, user, message, provider, max_rounds, deadline_s)
    except (ProviderUnavailable, ProviderRefused, LoopStopped) as exc:
        logger.warning("claude fallback to rules reason=%s", type(exc).__name__)
        fallback = await rules_answer(http, user, message)
        fallback.route = "rules_fallback"
        return fallback
