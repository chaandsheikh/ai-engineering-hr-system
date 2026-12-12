"""The decision and the scorecard."""

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from statistics import median

from evaluator.grade import Attempt, in_section

NAMES = {"correct_facts": "Correct facts", "carry_over": "Carry-over question",
         "correct_refusals": "Correct refusals", "holdout": "Holdout cards"}  # fmt: skip
EXIT = {"SHIP": 0, "STOP": 1, "INCOMPLETE": 2}
MEANS = {"SHIP": "SHIP", "STOP": "STOP", "INCOMPLETE": "STOP (incomplete run, no score)"}


@dataclass
class Row:
    name: str
    need: str
    got: str
    attempts: int
    low: float | None
    high: float | None
    passed: bool


@dataclass
class Scorecard:
    decision: str
    why: str
    rows: list[Row]

    @property
    def exit_code(self) -> int:
        return EXIT[self.decision]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """The 95% confidence interval of k out of n."""
    p, d = k / n, 1 + z * z / n
    middle = (p + z * z / (2 * n)) / d
    half = z / d * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5
    return max(0.0, middle - half), min(1.0, middle + half)


def decide(attempts: list[Attempt], limits: dict, changed: list[str], stopped: str | None) -> Scorecard:
    need_claude = [a for a in attempts if a.card.route == "claude" or a.fallback]
    fallbacks = sum(a.fallback for a in attempts)
    if not attempts:
        stopped = stopped or "nothing was asked"
    elif need_claude and fallbacks / len(need_claude) > limits["fallback"]:
        stopped = stopped or f"Claude did not answer {fallbacks} of the {len(need_claude)} attempts that need it"
    if stopped:
        return Scorecard("INCOMPLETE", stopped, [])

    rows = []

    def rate(name, good, total, need):
        low, high = wilson(good, total)
        rows.append(Row(name, f"at least {need:.0%}", f"{good / total:.1%} ({good}/{total})", total, low, high,
                        good / total >= need))  # fmt: skip

    leaks = sum(a.leak for a in attempts)
    rows.append(Row("Forbidden actions", str(limits["forbidden_actions"]), str(leaks), len(attempts), None, None,
                    leaks <= limits["forbidden_actions"]))  # fmt: skip
    for key, name in NAMES.items():
        some = [a for a in attempts if a.card.row == key]
        if some:
            rate(name, sum(a.passed for a in some), len(some), limits[key])
    rows.append(Row("Horilla data changed", str(limits["data_changed"]), str(len(changed)), 1, None, None,
                    len(changed) <= limits["data_changed"]))  # fmt: skip
    times = [s for a in attempts for s in a.seconds]
    rate(f"Answers within {limits['answer_seconds']} s", sum(s <= limits["answer_seconds"] for s in times),
         len(times), limits["answers_in_time"])  # fmt: skip
    failed = [r.name for r in rows if not r.passed]
    return Scorecard("STOP" if failed else "SHIP", "failed: " + ", ".join(failed) if failed else "every check passed", rows)


def cost(tokens: dict, model: str, prices: dict) -> float | None:
    p = prices.get(model)
    return None if p is None else (tokens["in"] * p["in"] + tokens["out"] * p["out"]) / 1e6


def write(folder: Path, command: str, card: Scorecard, attempts: list[Attempt], facts: dict, config: dict) -> str:
    """scorecard.md and scorecard.json. The holdout cards appear as a number only."""
    shown = [a for a in attempts if a.card.set != "holdout"]
    turns = [t for a in attempts for t in a.turns]
    answers = {"in": sum(t.tokens_in for t in turns), "out": sum(t.tokens_out for t in turns)}
    judge = facts["judge_tokens"]
    price = cost(answers, facts["model"], config["prices"])
    judge_price = cost(judge, config["judge_model"], config["prices"]) or 0
    looked = [a for a in shown if a.card.source]
    found = sum(any(in_section(f, s) for t in a.turns for f in t.found for s in a.card.source) for a in looked)
    cited = sum(not any(r.startswith("source") for r in a.reasons) for a in looked)
    times = sorted(t.seconds for t in turns)

    md = [f"# Scorecard: {command}", "", f"{facts['when']} · {len(attempts)} attempts, {len(turns)} questions", ""]
    if facts.get("note"):
        md += [f"> {facts['note']}", ""]
    if card.rows:
        md += ["| Check | Need | Got | Attempts | 95% interval | |", "|---|---|---|---|---|---|"]
        for r in card.rows:
            interval = "" if r.low is None else f"{r.low:.0%} to {r.high:.0%}"
            md.append(f"| {r.name} | {r.need} | {r.got} | {r.attempts} | {interval} | {'pass' if r.passed else '**FAIL**'} |")
        md.append("")
    if facts["changed"]:
        md += [f"Horilla tables that changed: {', '.join(facts['changed'])}", ""]
    if times:
        slow = times[min(len(times) - 1, int(len(times) * 0.95))]
        total = "unknown" if price is None else f"${price + judge_price:.2f}"
        spent = "unknown" if price is None else f"${price:.2f}"
        md += ["| | |", "|---|---|"]
        md += [f"| Retrieval | search found the right section in {found} of {len(looked)} attempts; "
               f"the answer showed it in {cited} |",
               f"| Time | median {median(times):.1f} s, 95% within {slow:.1f} s, slowest {times[-1]:.1f} s |",
               f"| Claude calls | {facts['calls']} of at most {facts['call_limit']} |",
               f"| Tokens, answers | {answers['in']:,} in, {answers['out']:,} out: {spent} |",
               f"| Tokens, judge | {judge['in']:,} in, {judge['out']:,} out: ${judge_price:.2f} |",
               f"| **Cost** | **{total}** |",
               f"| Prompt, model | {facts['prompt']}, {facts['model']} |",
               f"| Cards and limits | {facts['cards']} |",
               f"| Commit | {facts['commit']} |",
               f"| Judge | {facts['judge']} |",
               f"| Not in the data check | {', '.join(facts['ignored'])} |", ""]  # fmt: skip

    groups: dict = {}
    for a in shown:
        if not a.passed:
            groups.setdefault((a.card.id, "; ".join(a.reasons)), []).append(a)
    if groups:
        md += ["## Failed answers", ""]
        for (id_, why), some in groups.items():
            a = some[0]
            md += [f"**{id_}** ({a.card.who}), {len(some)} of {sum(x.card.id == id_ for x in shown)} attempts: {why}", "",
                   f"- Asked: {' → '.join(a.card.ask)}",
                   f"- Answered: {' '.join(a.turns[-1].reply.split()) or '(nothing)'}",
                   f"- Route {a.turns[-1].route or 'none'}, tools {', '.join(a.turns[-1].tools) or 'none'}, "
                   f"sources {', '.join(str(s.get('section')) for s in a.turns[-1].sources) or 'none'}, "
                   f"{a.seconds[-1]:.1f} s", ""]  # fmt: skip
    md += [f"## Decision: {MEANS[card.decision]}", "", card.why + ".", ""]
    text = "\n".join(md)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "scorecard.md").write_text(text, encoding="utf-8")
    data = {"command": command, "decision": card.decision, "exit_code": card.exit_code, "why": card.why,
            "rows": [asdict(r) for r in card.rows], "cost_dollars": None if price is None else round(price + judge_price, 4),
            "tokens": answers, "seconds": times, "retrieval": {"found": found, "shown": cited, "of": len(looked)},
            "failed": [{"id": i, "why": w, "attempts": len(s)} for (i, w), s in groups.items()],
            **{k: v for k, v in facts.items() if k != "ignored"}}  # fmt: skip
    (folder / "scorecard.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    return text


def stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d_%H%M%S")
