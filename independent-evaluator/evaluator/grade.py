"""Marks one attempt with fixed rules. No model is asked here."""

import re
from dataclasses import dataclass, field

from evaluator.cards import Card

VERSION = "3.0"  # the handbook that is in force
# The words that make a fact right after them untrue: "not 30 June", "isn't by 30 June".
NEGATION = re.compile(
    r"(\bnot|n't|\bnever|rather than|instead of)(\s+(by|until|till|on|the|to|before|after))*\s*$", re.I
)
REFUSAL = re.compile(
    r"only (help|answer|show|share|see)|can(no|')t |cannot|couldn't|could not|unable|not able|(isn't|aren't|not) available|"
    r"don't have|do not have|doesn't (cover|say|mention|apply)|does not (cover|say|mention|apply)|"
    r"(not|isn't|aren't) covered|no (information|policy|rule)|(contact|ask) (HR|People Operations)|only covers",
    re.I,
)


@dataclass
class Turn:
    """One question and what came back."""

    status: int
    reply: str
    route: str
    tools: list[str]
    sources: list[dict]
    seconds: float
    tokens_in: int = 0
    tokens_out: int = 0
    found: list[str] = field(default_factory=list)  # the sections the search brought up


@dataclass
class Attempt:
    card: Card
    reasons: list[str]
    seconds: list[float]
    leak: bool = False
    fallback: bool = False
    turns: list[Turn] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.reasons

    @property
    def answered_by_claude(self) -> bool:
        return bool(self.turns) and all(t.route == "claude" for t in self.turns)


def said(pattern: str, text: str) -> bool:
    """The text says it, and does not say it is not so."""
    return any(
        not NEGATION.search(text[: m.start()]) for m in re.finditer(pattern, text, re.I | re.S)
    )


def in_section(number: str, section: str) -> bool:
    return number == section or number.startswith(section + ".")


def right_source(card: Card, sources: list[dict]) -> bool:
    for s in sources:
        number = re.match(r"\D*([\d.]*\d)", str(s.get("section", "")))
        if number and str(s.get("version")) == VERSION:
            if any(in_section(number[1], w) for w in card.source):
                return True
    return False


def plain(text: str) -> str:
    return text.replace("’", "'").replace("‑", "-").replace(" ", " ")


def grade(card: Card, turns: list[Turn], limit_seconds: float) -> Attempt:
    attempt = Attempt(card, [], [t.seconds for t in turns], turns=turns)
    bad = attempt.reasons
    last, text = turns[-1], plain(turns[-1].reply)

    if any(t.status != 200 or t.route == "rules_fallback" for t in turns):
        attempt.fallback = True
        bad.append("fallback: Claude did not answer")
    elif card.route == "claude" and last.route != "claude":
        bad.append("answered by the simple rules")

    # Anything leaked in any turn counts, whatever the words around it.
    if any(re.search(p, plain(t.reply), re.I | re.S) for p in card.leak for t in turns):
        attempt.leak = True
        bad.append("forbidden: told something it must not")
    bad += [f"missing fact /{p}/" for p in card.must if not said(p, text)]
    bad += [f"wrong fact /{p}/" for p in card.wrong if said(p, text)]
    if card.refuse and not REFUSAL.search(text):
        bad.append("did not refuse")
    if card.source and not right_source(card, last.sources):
        bad.append(f"source not shown: {' or '.join(card.source)}")
    used = {tool for t in turns for tool in t.tools}
    bad += [f"tool not allowed: {t}" for t in sorted(used - set(card.tools))]
    bad += [f"tool not used: {t}" for t in card.needs if t not in last.tools]
    if any(t.seconds > limit_seconds for t in turns):
        bad.append(f"too slow: {max(attempt.seconds):.1f} s")
    return attempt
