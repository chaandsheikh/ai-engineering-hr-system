"""Phase 1: deterministic rules decide what was asked. No LLM, so no prompt can widen access:
an intent maps to exactly one allowlisted tool, and unknown requests get help text."""

import re

REFUSED_TOPICS = re.compile(r"\b(salar\w*|pay ?slips?|payroll|wages?|pay|bonus\w*|bank)\b", re.I)

RULES: list[tuple[str, re.Pattern]] = [
    (
        "team_leave",
        re.compile(
            r"\b(team|who('s| is)?|everyone|staff|employees)\b.*\b(leave|off|holiday)", re.I
        ),
    ),
    (
        "my_leave_requests",
        re.compile(r"\b(my )?(leave )?(requests?|applications?|history)\b", re.I),
    ),
    (
        "my_leave_balance",
        re.compile(r"\b(leave|days? off|annual|sick|balance|holidays? left)\b", re.I),
    ),
    (
        "my_team",
        re.compile(r"\b(my team|team members|who reports|reports to me|direct reports)\b", re.I),
    ),
    (
        "my_profile",
        re.compile(
            r"\b(my (job|title|role|department|manager|profile|location)|who am i|"
            r"joining date|when did i join)\b",
            re.I,
        ),
    ),
    ("greeting", re.compile(r"^\s*(hi|hello|hey|good (morning|afternoon|evening))\b", re.I)),
]


def detect_intent(message: str) -> str:
    if REFUSED_TOPICS.search(message):
        return "refused_topic"
    for intent, pattern in RULES:
        if pattern.search(message):
            return intent
    return "unknown"


def mentioned_name(message: str, names: list[str]) -> str | None:
    """A colleague's first or full name that appears in the message, if any."""
    words = {w.casefold() for w in re.findall(r"[A-Za-z']+", message)}
    for full in names:
        parts = full.split()
        if parts and (parts[0].casefold() in words or full.casefold() in message.casefold()):
            return parts[0]
    return None
