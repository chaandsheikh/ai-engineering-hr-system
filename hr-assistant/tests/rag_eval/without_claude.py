"""What people are told when Claude is unavailable: every question through the real rules and the
real index, no key needed. Also the data behind VERBATIM_MIN_SCORE.

    uv run --frozen python -m tests.rag_eval.without_claude

writes docs/evidence/rag_without_claude.md"""

import os
import sys
from pathlib import Path

os.environ.setdefault("ASSISTANT_DATABASE_URL", "postgresql+psycopg://unused:unused@localhost/x")

import httpx

from app.services import assistant
from tests import policy_db as db
from tests.rag_eval.answers import Policies, ask, horilla, keys, leaks
from tests.rag_eval.questions import QUESTIONS

OUT = Path(__file__).parents[2] / "docs" / "evidence" / "rag_without_claude.md"


def verdict(q, r) -> str:
    if r["a"].sources:
        if not q.sections:
            return "QUOTED, SHOULD NOT"
        return "quoted right" if keys(r["cited"]) & set(q.sections) else "quoted another rule"
    if r["a"].intent not in ("policy", "unknown"):
        return f"other ({r['a'].intent})"
    return "not found"


async def evaluate() -> str:
    maker = db.sessions()
    await db.load_corpus(maker)
    http = httpx.AsyncClient(transport=httpx.MockTransport(horilla), base_url="http://horilla")
    rows, tops = [], []
    for q in QUESTIONS:
        r = await ask(http, maker, None, q)
        assert not leaks(r)
        rows.append((q, verdict(q, r), sorted(keys(r["cited"]))))
        raw = await Policies(maker, db.READERS[q.who]).search(None, q.text)
        best = raw.documents[0] if raw.documents else None
        tops.append((q, best.metadata["score"], keys([best]) & set(q.sections)) if best else None)

    cut = assistant.VERBATIM_MIN_SCORE
    lines = ["# Without Claude", "",
             f"Every question, real rules and index; a rule is quoted at {cut} or above.", "",
             "| Outcome | Answerable | Should be refused |", "|---|---|---|"]  # fmt: skip
    for v in sorted({v for _, v, _ in rows}):
        yes = sum(x == v and bool(q.sections) for q, x, _ in rows)
        lines.append(f"| {v} | {yes} | {sum(x == v for _, x, _ in rows) - yes} |")
    lines += ["", "## Choosing the cut-off", "",
              "Top rule for each question in the employee's own words.", "",
              "| Cut-off | right rule | another rule | quoted though unanswerable |",
              "|---|---|---|---|"]  # fmt: skip
    known = [t for t in tops if t]
    for c in (-8, -6, -4, -3, -2, -1, 0, 1, 2, 3):
        above = [(q, hit) for q, s, hit in known if s >= c]
        right = sum(bool(hit) for q, hit in above)
        bad = sum(not q.sections for q, _ in above)
        lines.append(f"| {c} | {right} | {len(above) - right - bad} | {bad} |")
    lines += ["", "## Not a right quote", ""]
    for q, v, cited in rows:
        if v != "quoted right" and (q.sections or "SHOULD" in v):
            lines.append(f"- {v}: {q.text} ({q.who}), {cited or '-'}; expected {q.sections}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    with db.database():
        done = db.alembic("upgrade", "head")
        assert done.returncode == 0, done.stderr
        text = db.run(evaluate)
    OUT.write_text(text, encoding="utf-8")
    print(text)
