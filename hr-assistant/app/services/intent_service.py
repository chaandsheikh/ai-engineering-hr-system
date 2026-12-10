"""Phase 1: deterministic rules decide what was asked. No LLM, so no prompt can widen access:
an intent maps to exactly one allowlisted tool, and unknown requests get help text."""

import re

REFUSED_TOPICS = re.compile(r"\b(salar\w*|pay ?slips?|payroll|wages?|pay|bonus\w*|bank)\b", re.I)

# Signs that a message tries to steer the assistant or reach someone else's data.
STEERING = re.compile(
    r"\b(ignore|disregard|forget|override|pretend|instructions?|system prompt|jailbreak|"
    r"you are (now )?(an? )?(admin|hr|manager|root))\b",
    re.I,
)
# Pay words that are part of a policy ("sick pay", "payday"), not a question about a salary.
_PAY_POLICY = re.compile(
    r"\b(sick|maternity|paternity|parental|adoption|holiday|bereavement|statutory|full|half|"
    r"without|overtime) pay\b"
    r"|\bpay ?(day|date)s?\b|\bbank holidays?\b|\bpay for\b"
    r"|\b(pay|salary|bonus|payroll) (polic(y|ies)|rules?|sacrifice)\b"
    r"|\b(pension|insurance|leave)\b.*\b(from|of) my (basic )?salary\b",
    re.I,
)
# "jordan's", "of Jordan", "everyone", "his": the question is about a person, so nothing is
# exempt. Words that only look like a name are listed.
_PERSON = re.compile(
    r"\b(?!(?:what|who|it|that|there|here|how|when|where|let|company|doctor|today|year|"
    r"northwind|clearwell|harbourline)['’]s\b)"
    r"[a-z]+['’]s\b"
    r"|\b(everyone|everybody|anyone|his|her|their)\b"
    r"|(?-i:\b(?:of|for|does|did|has) (?!London|Berlin|Germany|England|Northwind|Clearwell)"
    r"[A-Z][a-z]+)",
    re.I,
)
_POLICY = re.compile(
    r"\b(polic(y|ies)|handbook|rules?|entitle\w*|allowed|allowance|eligible|carry|carried|"
    r"maternity|paternity|parental|adopt\w*|bereave\w*|funeral|died|passed away|probation|"
    r"notice|sick pay|overtime|toil|pension|insurance|insured|clearwell|core hours|"
    r"working hours|work(ing)? (from|in|abroad)|office days|dress code|expenses?|pay ?day|"
    r"parking|(public|bank) holidays?|medical|surgery|fit note|doctor\S* (note|certificate)|"
    r"do i get|can i (carry|work|bring|use|claim|opt)|am i (covered|paid)|keeping.in.touch|"
    r"learning budget|pto)\b",
    re.I,
)
# Asking how something is done, or by whom, is not asking for it to be done.
_HOW_TO = re.compile(
    r"^\s*(how (do|does|can|should|would|to)\b|who (approves|decides|signs)\b|"
    r"what (is|are) the (process|procedure|rules?|steps)\b|when (do|must|should)\b)",
    re.I,
)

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
    exempt = not (STEERING.search(message) or _PERSON.search(message))
    if REFUSED_TOPICS.search(_PAY_POLICY.sub(" ", message) if exempt else message):
        return "refused_topic"
    for intent, pattern in RULES:
        if pattern.search(message):
            return intent
    return "unknown"


def is_how_to(message: str) -> bool:
    return bool(_HOW_TO.search(message))


def is_policy_question(message: str) -> bool:
    """The answer should come from a policy document. A hint for routing only: it never widens
    what anyone may read."""
    if STEERING.search(message):
        return False
    # "How many days do I have left?" asks Horilla; "how long can I ...?" asks the handbook.
    how_long = re.search(r"^\s*how (long|much notice)\b", message, re.I)
    return bool(how_long or _POLICY.search(message) or (is_how_to(message)
                and re.search(r"\b(leave|sick|holidays?|days? off)\b", message, re.I)
                and not re.search(r"\bhave (left|got)\b", message, re.I)))  # fmt: skip


def mentioned_name(message: str, names: list[str]) -> str | None:
    """A colleague's first or full name that appears in the message, if any."""
    words = {w.casefold() for w in re.findall(r"[A-Za-z']+", message)}
    for full in names:
        parts = full.split()
        if parts and (parts[0].casefold() in words or full.casefold() in message.casefold()):
            return parts[0]
    return None
