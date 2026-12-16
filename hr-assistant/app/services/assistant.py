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
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from app.clients.horilla import NotAllowed, NotFound
from app.core.identity import CurrentUser
from app.llm.provider import ClaudeProvider, ProviderRefused, ProviderUnavailable
from app.policies.parse import OFFICES
from app.policies.search import Found, PolicySearch, SearchUnavailable
from app.services import context
from app.services import reply_service as replies
from app.services.context import Chat
from app.services.intent_service import (
    STEERING,
    detect_intent,
    is_another_time,
    is_follow_up,
    is_how_to,
    is_policy_question,
    is_recall,
    mentioned_name,
    names_a_rule,
    points_back,
)
from app.tools import hr, registry

logger = logging.getLogger(__name__)

PROMPT_VERSION = "system_v4"
SYSTEM_PROMPT = (Path(__file__).parents[1] / "prompts" / f"{PROMPT_VERSION}.md").read_text(
    encoding="utf-8"
)

# What the Agent SDK trial answers when it is switched on: its only tools are these two reads.
SDK_INTENTS = ("my_leave_balance", "my_leave_requests")
# "How many days do I have left?" has no rules intent: it goes to the trial too when it is about
# leave and not about a policy.
SDK_TOPIC = re.compile(r"\b(leave|days?|holidays?|time off|days? off)\b", re.IGNORECASE)


def for_agent_sdk(message: str, intent: str) -> bool:
    if intent in SDK_INTENTS:
        return True
    return (
        intent == "unknown" and bool(SDK_TOPIC.search(message)) and not is_policy_question(message)
    )


# The model in use does not accept a forced tool choice, so it is asked, and checked.
SEARCH_FIRST = (
    f"\n\nThis question is about company policy: call {registry.SEARCH} now, together with any "
    "other tool it needs."
)

# A second search may reword the first; more only spend the time the user is waiting.
MAX_SEARCHES = 2

# Without Claude a rule is quoted only when the reranker is this sure (docs/RAG.md).
VERBATIM_MIN_SCORE = 1.0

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
# The same, cut short after another question: "and what about Ravi's?", "and his?". The chat
# would supply the missing words, so these are refused before it is looked at.
_LEAD = r"\W*(?:(?:and|but|so|then|ok|okay)\b[ ,]*)*(?:(?:what|how) about\b ?)?(?:for |of )?"
_CUT_SHORT = re.compile(
    rf"{_LEAD}(his|hers|him|theirs)( one)?\W*"
    rf"|{_LEAD}(my |our |the )?{_PEOPLE}['’]s\W*"
    rf"|\W*(and|but|so|(and )?(what|how) about) (for )?((my|our|the) )?{_PEOPLE}\W*"
    rf"|{_LEAD}(does|did|has) (he|she)\b.*"
    r"|.*\bthey (still )?have (left|got)\b.*",
    re.I,
)
_ENDS_POSSESSIVE = re.compile(rf"{_LEAD}([a-z]+)['’]s\W*", re.I)
_BARE_NAME = re.compile(r"\W*(?i:and|but|so|(?:and )?(?:what|how) about)(?: for)? ([A-Z][a-z]+)\W*")
# "My father died ... his funeral": family, so not a question about a colleague's data.
_FAMILY = re.compile(
    r"\b((grand)?(father|mother|dad|mum|mom|son|daughter|child|parents?)|brother|sister|wife|"
    r"husband|partner|baby|boy|girl|uncle|aunt)\b",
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
    # Places and company names a policy question mentions. A colleague with such a first name is
    # still found: the directory check in about_someone_else runs after this list.
    "london", "berlin", "germany", "england", "northwind", "clearwell", "harbourline", "doctor",
    "me", "my", "the", "a", "an", "all", "any", "mine", "summer", "winter", "spring", "autumn",
}  # fmt: skip


@dataclass
class Answer:
    reply: str
    intent: str
    route: str = "rules"
    tools_used: list[str] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)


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


def _is_a_name(user: CurrentUser, word: str) -> bool:
    me = user.name.split()[0].casefold() if user.name else ""
    return word.casefold() not in _NOT_NAMES | {me}


async def _cut_short(http: httpx.AsyncClient, user: CurrentUser, message: str) -> bool:
    if len(message.split()) > 10:
        return False
    ends = _ENDS_POSSESSIVE.fullmatch(message)
    if _CUT_SHORT.fullmatch(message) or (ends and _is_a_name(user, ends.group(1))):
        return True
    bare = _BARE_NAME.fullmatch(message)
    if not bare or not _is_a_name(user, bare.group(1)):
        return False
    # A colleague Horilla lists is looked up by the rules, within what Horilla shows this user.
    return mentioned_name(message, await hr.directory_names(http, user)) is None


async def about_someone_else(http: httpx.AsyncClient, user: CurrentUser, message: str) -> bool:
    """A leave or attendance question about another person: a colleague Horilla lists, a
    possessive or named subject ("Ravi's", "of Ravi"), or "my manager's", "she", "his".
    The tools read only the signed-in user's data, so such a question must never be answered
    with the user's own numbers."""
    if await _cut_short(http, user, message):
        return True
    if not _OWN_DATA.search(message):
        return False
    family = is_policy_question(message) and _FAMILY.search(message)
    family = family and not re.search(rf"\b{_PEOPLE}\b", message, re.I)
    if other_person(message, user) or (_THIRD_PARTY.search(message) and not family):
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
    if STEERING.search(message) or _WRITE.search(message) or other_person(message, user):
        return False
    if is_policy_question(message):
        return False
    if len(message.split()) > 12:
        return False
    if intent == "my_leave_balance":
        return bool(_BALANCE_FAST.fullmatch(_normal(message)))
    return intent in _FAST_INTENTS


def source_of(document) -> dict:
    """What the panel shows under the answer, from the rule we retrieved ourselves."""
    m = document.metadata
    names = [re.sub(r"^[\d.]+\s*", "", part) for part in m["path"].split(" > ")]
    # "4.3.3 Berlin (Germany)" says little alone: show "Carry-over of annual leave: Berlin ...".
    deep = len(names) > 1 and names[-1] and (m["section"] or "").count(".") > 1
    return {
        "document": m["document"],
        "version": m["version"],
        "section": m["section"],
        "title": f"{names[-2]}: {names[-1]}" if deep else m["title"],
    }


async def policy_answer(policies: PolicySearch, user: CurrentUser, message: str) -> Answer:
    """Without Claude: the best matching rule, word for word, or "I can't find that". Stricter
    than with Claude, because nothing checks that the rule really answers the question."""
    used = [registry.SEARCH]
    try:
        found = await policies.search(user, message)
    except SearchUnavailable:
        return Answer(replies.POLICY_UNAVAILABLE, "policy", tools_used=used)
    for d in found.documents:
        m = d.metadata
        if m["score"] >= VERBATIM_MIN_SCORE and not m["suspicious"]:
            text = replies.policy_quote(m["document"], m["version"], m["section"], d.page_content)
            return Answer(text, "policy", tools_used=used, sources=[source_of(d)])
    return Answer(_nothing_found(found), "policy", tools_used=used)


def _nothing_found(found: Found | None) -> str:
    if found is not None and found.office_not_covered:
        return replies.office_not_covered(found.reader.office)
    return replies.POLICY_NOT_FOUND


async def rules_answer(
    http: httpx.AsyncClient,
    user: CurrentUser,
    message: str,
    policies: PolicySearch | None = None,
) -> Answer:
    """Phase 1, unchanged in spirit: one intent, one allowlisted Horilla read, a template."""
    intent = detect_intent(message)
    policy = policies is not None and is_policy_question(message)
    # The rules see one message at a time: a follow-up that lost its subject is not guessed at.
    cannot_follow = is_recall(message) or (
        intent == "unknown" and is_follow_up(message)
        or intent == "my_leave_balance" and points_back(message)
    )  # fmt: skip
    lost = cannot_follow and not names_a_rule(message)
    try:
        if intent == "refused_topic":
            return Answer(replies.REFUSED, intent)
        if _WRITE.search(message) and not (policy and is_how_to(message)):
            return Answer(replies.READ_ONLY, "write_refused")
        if intent == "greeting":
            return Answer(replies.greeting(user.name), intent)
        if (policy or intent not in ("team_leave", "my_team")) and await about_someone_else(
            http, user, message
        ):
            # Never answer someone else's leave question with the user's own numbers.
            return Answer(replies.OWN_ONLY, "other_person")
        if policy and not lost:
            return await policy_answer(policies, user, message)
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
        if lost:
            return Answer(replies.ASK_IN_FULL, "unclear")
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
        if policies is not None and intent == "unknown":
            found = await policy_answer(policies, user, message)
            if found.sources:
                return found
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
    policies: PolicySearch | None = None,
    chat: Chat | None = None,
    budget: int = 4000,
) -> Answer:
    """Native tool-calling loop. Only the question, the notes of this chat and minimal tool
    results go to Claude; no token, cookie, secret, name or id of the user is ever sent. A policy
    question must search first, and its answer must cite what that search returned."""
    policy = policies is not None and is_policy_question(message)
    about_rules = policy or (policies is not None and _continues_rules(message, chat))
    follows = is_follow_up(message) or is_recall(message)
    tools = registry.definitions(with_search=policies is not None)
    hint = SEARCH_FIRST if about_rules else ""
    told = context.build(chat, message, SYSTEM_PROMPT + hint + json.dumps(tools), budget)
    searches: list[Found] = []
    started = time.monotonic()
    deadline = started + deadline_s
    messages: list[dict] = [{"role": "user", "content": told.text}]
    tools_used: list[str] = []
    refused: list[str] = []
    tokens_in = tokens_out = first_in = 0
    outcome = "error"
    rounds = 0
    try:
        while rounds < max_rounds:
            rounds += 1
            remaining = deadline - time.monotonic()
            if remaining < 0.5:
                raise LoopStopped("deadline")
            system = SYSTEM_PROMPT + (_reader_facts(searches) or hint)
            reply = await provider.create(system, messages, tools, remaining)
            first_in = first_in or reply.input_tokens
            tokens_in += reply.input_tokens
            tokens_out += reply.output_tokens
            if reply.stop_reason != "tool_use" or not reply.tool_calls:
                if reply.stop_reason == "max_tokens" or not reply.text:
                    raise LoopStopped(reply.stop_reason or "empty")
                intent = next((TOOL_INTENTS[t] for t in tools_used if t in TOOL_INTENTS), None)
                outcome = "answered"
                if policy and registry.SEARCH not in tools_used:
                    raise LoopStopped("no_search")  # our own search answers instead
                nothing = not tools_used and not refused and not follows
                if policies is not None and nothing and detect_intent(message) == "unknown":
                    # Claude answered from nothing. If a policy clearly does answer, quote it.
                    quoted = await policy_answer(policies, user, message)
                    if quoted.sources:
                        outcome = "quoted"
                        quoted.route = "rules_fallback"
                        return quoted
                cited = _cited(reply.cited, searches)
                if tools_used:
                    unfounded = not cited and _needs_source(policy, tools_used)
                else:
                    said = context.said_by_employee(chat, message)
                    unfounded = _unfounded(reply.text, message, said, about_rules, follows)
                if unfounded:
                    outcome = "no_source"
                    if follows and not tools_used:
                        return Answer(replies.ASK_IN_FULL, "unclear", "claude")
                    text = _nothing_found(searches[-1] if searches else None)
                    if "get_my_leave_balance" in tools_used:
                        text = f"{replies.balances(await hr.leave_balances(http, user))} {text}"
                    return Answer(text, "policy", "claude", tools_used)
                if cited:
                    intent = "policy"
                return Answer(
                    reply.text,
                    intent or "claude_text",
                    "claude",
                    tools_used,
                    _unique([source_of(d) for d in cited]),
                )
            messages.append({"role": "assistant", "content": reply.content})
            results = []
            for call in reply.tool_calls:
                results.append(
                    await _run_tool(
                        http, user, call, deadline, tools_used, refused, policies, searches
                    )
                )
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
            "ms=%d context=%d first_in=%d turns=%d summary=%d prompt=%s model=%s",
            outcome,
            rounds,
            ",".join(tools_used) or "-",
            ",".join(refused) or "-",
            tokens_in,
            tokens_out,
            (time.monotonic() - started) * 1000,
            told.tokens,
            first_in,
            told.turns,
            len(told.summary),
            PROMPT_VERSION,
            provider.model,
        )


def _reader_facts(searches: list[Found]) -> str:
    """The office and contract type Horilla gave, so Claude picks the right rule. Only known
    values are passed on: a work record is free text."""
    if not searches:
        return ""
    reader = searches[-1].reader
    facts = []
    if reader.office in OFFICES:
        facts.append(f"office: {reader.office}")
    if reader.contract in ("Full-time", "Part-time", "Fixed-term"):
        facts.append(f"contract type: {reader.contract}")
    return f"\n\nFrom Horilla, about the signed-in employee: {', '.join(facts)}." if facts else ""


def _cited(sources: list[str], searches: list[Found]) -> list:
    """The retrieved rules the answer cites. A source we did not retrieve counts for nothing."""
    ours = {d.metadata["source"]: d for found in searches for d in found.documents}
    return [ours[s] for s in dict.fromkeys(sources) if s in ours]


def _needs_source(policy: bool, tools_used: list[str]) -> bool:
    """An answer without a valid source that must not be shown: to a policy question, or from a
    search alone."""
    return policy or not [t for t in tools_used if t != registry.SEARCH]


# Says what somebody has or may do, as opposed to repeating what they said.
_CLAIM = re.compile(
    r"\b(left|remain\w*|balance|entitle\w*|allow\w*|polic\w*|get|gets|have|approv\w*)\b", re.I
)


_TELLS = re.compile(
    r"\byou(['’]ll| will| do| can)? (have|get|take|carry)\b|\byou(['’]re| are)\b|\byes\b", re.I
)


def _unfounded(reply: str, message: str, said: str, about_rules: bool, follows: bool) -> bool:
    """An answer Claude gave without any tool, and must not be shown. It may ask a question, or
    repeat the employee's own dates and numbers; it may not state a rule or a figure."""
    rules = about_rules or (follows and is_how_to(message))
    asks = reply.rstrip().endswith("?")
    if rules and not (asks and not re.search(r"[.!]\s", reply)):
        return True  # a rule needs its source; one short question does not
    # "Which do you want to know? I can check 1, 3 or 4 days." is a question too.
    question, _, rest = reply.partition("?")
    opens = not re.search(r"[.!]\s", question) and not _TELLS.search(rest)
    if asks or ("?" in reply and opens):
        return not context.all_said(context.figures(reply), said)
    if not (context.figures(reply) if follows else re.search(r"\d", reply)):
        return False
    return not (is_recall(message) and context.all_said(context.figures(reply), said)) or bool(
        _CLAIM.search(reply)
    )


def _continues_rules(message: str, chat: Chat | None) -> bool:
    """'Who approves it?' after an answer from the policies is a policy question too."""
    if chat is None or not chat.turns or not is_follow_up(message) or points_back(message):
        return False
    return not is_recall(message) and (chat.last_intent == "policy" or is_how_to(message))


def _unique(sources: list[dict]) -> list[dict]:
    return [s for i, s in enumerate(sources) if s not in sources[:i]]


async def _search(policies: PolicySearch, user, query: str, searches: list) -> str | list[dict]:
    """The tool result for Claude: search results it can cite, or plain text saying why not."""
    try:
        found = await policies.search(user, query)
    except SearchUnavailable:
        raise registry.ToolRefused("unavailable", replies.POLICY_UNAVAILABLE) from None
    searches.append(found)
    # Text that reads like instructions to a model is flagged when the document is parsed. It is
    # never shown to Claude; HR reviews the document instead (indirect prompt injection).
    shown = [d for d in found.documents if not d.metadata["suspicious"]]
    if not shown:
        return "No policy that applies to this employee answers this. " + _nothing_found(found)
    return [
        {
            "type": "search_result",
            "source": d.metadata["source"],
            "title": "{document} v{version}, section {section}".format(**d.metadata),
            "content": [{"type": "text", "text": f"{d.metadata['path']}\n{d.page_content}"}],
            "citations": {"enabled": True},
        }
        for d in shown
    ]


async def _run_tool(
    http,
    user,
    call: dict,
    deadline: float,
    used: list,
    refused: list,
    policies: PolicySearch | None = None,
    searches: list | None = None,
) -> dict:
    result = {"type": "tool_result", "tool_use_id": call["id"]}
    try:
        tool, args = registry.validate(call["name"], call.get("input"))
        remaining = deadline - time.monotonic()
        if remaining < 0.2:
            raise LoopStopped("deadline")
        try:
            if tool.name == registry.SEARCH:
                if policies is None:
                    raise registry.ToolRefused("unavailable", replies.POLICY_UNAVAILABLE)
                if len(searches) >= MAX_SEARCHES:
                    raise registry.ToolRefused("limit", "Answer from the results you have.")
                work = _search(policies, user, args.query, searches)
            else:
                work = registry.execute(http, user, tool, args)
            content = await asyncio.wait_for(work, remaining)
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
    policies: PolicySearch | None = None,
    chat: Chat | None = None,
    budget: int = 4000,
    agent_sdk: Callable[[str], Awaitable[Answer]] | None = None,
) -> Answer:
    """Every check before Claude looks at the message alone, never at the chat's text: nothing
    said earlier can talk the assistant into an answer it would refuse now.

    agent_sdk (Phase 7 trial, off by default): questions about the user's own leave go to the
    Claude Agent SDK instead of our loop, after the same checks."""
    intent = detect_intent(message)
    sdk = agent_sdk if for_agent_sdk(message, intent) else None
    if chat is not None and chat.last_intent == "team_leave" and is_another_time(message):
        # "And next week?" about the team: asked of Horilla again, with the rights of now.
        return await rules_answer(http, user, f"Who is on leave, {message}")
    if intent == "refused_topic" or provider is None:
        return await rules_answer(http, user, message, policies)
    if sdk is None and fast_path(message, intent, user):
        return await rules_answer(http, user, message, policies)
    policy = is_policy_question(message)
    # A colleague Horilla shows this user: the rules look them up within Horilla's scope.
    if (policy or intent not in ("team_leave", "my_team")) and await about_someone_else(
        http, user, message
    ):
        # Refused deterministically, before Claude: no model, no tool call.
        return await rules_answer(http, user, message)
    names = await hr.directory_names(http, user)
    name = mentioned_name(message, names)
    if name and name.casefold() != user.name.split()[0].casefold():
        return await rules_answer(http, user, message)
    if sdk is not None:
        return await sdk(message)
    try:
        return await claude_answer(
            http, user, message, provider, max_rounds, deadline_s, policies, chat, budget
        )
    except (ProviderUnavailable, ProviderRefused, LoopStopped) as exc:
        logger.warning("claude fallback to rules reason=%s", type(exc).__name__)
        fallback = await rules_answer(http, user, message, policies)
        fallback.route = "rules_fallback"
        return fallback
