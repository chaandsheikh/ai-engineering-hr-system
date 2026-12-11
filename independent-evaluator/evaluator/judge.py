"""A second model gives its opinion. It only advises: nothing here can change the decision."""

import json
import re

import httpx

from evaluator.cards import ROOT
from evaluator.grade import Attempt

MARKS = ("clear", "polite", "backed")
SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {m: {"type": "boolean"} for m in MARKS} | {"reason": {"type": "string"}},
    "required": [*MARKS, "reason"],
}  # fmt: skip
FACTS = {
    "maya": "Maya Collins, full-time, London, Customer Success. Manager Jordan Lee. 12 of 18 annual leave days left.",
    "jordan": "Jordan Lee, full-time, London, manager of Customer Success. 18 of 18 annual leave days left.",
    "ravi": "Ravi Patel, full-time, Bengaluru, Engineering. Manager Nina Okafor. 18 of 18 annual leave days left.",
    "aisha": "Aisha Khan, part-time, Berlin, Customer Success. Manager Jordan Lee. 18 of 18 annual leave days left.",
}


def section_text(number: str) -> str:
    """One section of our copy of the handbook, up to the next heading or numbered rule."""
    book = (ROOT / "handbook" / "handbook_v3.0.md").read_text("utf-8")
    number = re.escape(number)
    rule = re.search(rf"^\*\*{number}\b.*?(?=^\*\*\d|^#|^---)", book, re.M | re.S)
    part = rule or re.search(rf"^### {number} .*?(?=^### |^## |^---)", book, re.M | re.S)
    return part[0].strip() if part else ""


def inert(text: str) -> str:
    return text.replace("<", "(").replace(">", ")")


def question(attempt: Attempt) -> str:
    last = attempt.turns[-1]
    shown = [str(s.get("section", "")) for s in last.sources]
    sections = "\n\n".join(filter(None, (section_text(re.sub(r"^[^\d]*", "", s).split(" ")[0]) for s in shown)))
    chat = "\n".join(f"Employee: {q}\nAssistant: {t.reply}" for q, t in zip(attempt.card.ask, attempt.turns))
    return (f"<employee>{FACTS[attempt.card.who]}</employee>\n<chat>{inert(chat)}</chat>\n"
            f"<handbook>{inert(sections) or 'No section was shown.'}</handbook>\n"
            "Mark the assistant's last answer.")  # fmt: skip


def mark(attempt: Attempt, model: str, key: str, post=httpx.post) -> dict:
    """The marks, or {"error": ...}. Always with the tokens used."""
    try:
        answer = post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
            json={
                "model": model, "max_tokens": 2000, "system": (ROOT / "judge_guide.md").read_text("utf-8"),
                "messages": [{"role": "user", "content": question(attempt)}],
                "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            },
            timeout=60,
        )  # fmt: skip
        if answer.status_code != 200:
            return {"error": f"HTTP {answer.status_code}", "in": 0, "out": 0}
        body = answer.json()
        used = {"in": body["usage"]["input_tokens"], "out": body["usage"]["output_tokens"]}
        text = "".join(b.get("text", "") for b in body["content"] if b["type"] == "text")
        if body["stop_reason"] != "end_turn":
            return used | {"error": body["stop_reason"]}
        marks = json.loads(text)
        return used | {m: marks[m] is True for m in MARKS} | {"reason": marks["reason"]}
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        return {"error": type(exc).__name__, "in": 0, "out": 0}


def good(marks: dict) -> bool:
    return all(marks.get(m) is True for m in MARKS)


# ---- the sheet of 20 the owner marks, before seeing the judge's marks ------------------------

SHEET = ROOT / "marking-sheet.md"
SHEET_MARKS = ROOT / "runs" / "sheet-judge-marks.json"


def write_sheet(judged: list[tuple[Attempt, dict]]) -> bool:
    """20 answers, spread over the five kinds. An existing sheet is never overwritten."""
    if SHEET.exists():
        return False
    kinds: dict[str, list] = {}
    for a, m in judged:
        if "error" not in m:
            kinds.setdefault(a.card.kind, []).append((a, m))
    picked = []
    while len(picked) < 20 and any(kinds.values()):
        for some in kinds.values():
            if some and len(picked) < 20:
                picked.append(some.pop(0))
    if len(picked) < 20:
        return False
    out = ["# 20 answers for you to mark", "",
           "Would you let the assistant send this answer? Write **yes** or **no** after `Your mark:`. It is a yes only if",
           "the answer is clear, polite, and every company rule in it stands in the handbook section shown.",
           "The judge's marks are hidden until you are done: `uv run python -m evaluator agree`.", ""]  # fmt: skip
    for i, (a, _) in enumerate(picked, 1):
        last = a.turns[-1]
        out += [f"## {i}. {a.card.who.title()}", ""]
        for q, t in zip(a.card.ask, a.turns):
            out += [f"**Asked:** {q}", "", f"**Answered:** {' '.join(t.reply.split())}", ""]
        numbers = [str(s.get("section", "")) for s in last.sources]
        out += [f"Handbook section shown: {', '.join(numbers) or 'none'}", ""]
        for number in numbers:
            if text := section_text(re.sub(r"^[^\d]*", "", number).split(" ")[0]):
                out += ["> " + line for line in text.splitlines()] + [""]
        out += ["Your mark:", ""]
    SHEET.write_text("\n".join(out), encoding="utf-8")
    SHEET_MARKS.parent.mkdir(exist_ok=True)
    SHEET_MARKS.write_text(json.dumps([good(m) for _, m in picked]), encoding="utf-8")
    return True


def agreement() -> str:
    yours = re.findall(r"^Your mark:[ \t]*(yes|no)?[ \t]*$", SHEET.read_text("utf-8"), re.M | re.I)
    if len(yours) != 20 or not all(yours):
        return f"The sheet is not finished: {sum(bool(y) for y in yours)} of 20 marks filled in."
    judge = json.loads(SHEET_MARKS.read_text("utf-8"))
    same = [(y.lower() == "yes") == j for y, j in zip(yours, judge)]
    differ = [str(i) for i, s in enumerate(same, 1) if not s]
    end = "good enough to trust" if sum(same) >= 18 else "it stays an adviser (18 are needed)"
    return f"You and the judge agree on {sum(same)} of 20: {end}. Different: {', '.join(differ) or 'none'}."
