"""Retrieval evaluation: chunking, search steps and the cut-off, on fixed questions.

    uv run --frozen python -m tests.rag_eval.retrieval      -> docs/evidence/rag_retrieval.md

Chunking and the cut-off are chosen on the questions that are not held out; the holdout is
reported apart."""

import json
import statistics
import sys
import time
from pathlib import Path

from app.policies import parse, store
from app.policies.search import CANDIDATES, fuse
from tests import policy_db as db
from tests.rag_eval.questions import QUESTIONS, Q

OUT = Path(__file__).parents[2] / "docs" / "evidence" / "rag_retrieval.md"
QUERIES = json.loads((Path(__file__).parent / "queries.json").read_text(encoding="utf-8"))
REWRITTEN = "Claude's query + hybrid + rerank"
STEPS = ("keyword only", "meaning only", "hybrid", "hybrid + rerank", REWRITTEN)
K = 5


def is_hit(q: Q, row, chunker: str, texts: dict) -> bool:
    """The expected rule was found. Chunkers without sections count when the chunk holds the
    first sentences of the rule, which is generous to them."""
    for wanted in q.sections:
        key, section = wanted.split(":")
        if row["doc_key"] != key:
            continue
        if chunker == "structure":
            if row["section"] == section:
                return True
        elif _flat(texts[wanted])[:120] in _flat(row["text"]):
            return True
    return False


def _flat(text: str) -> str:
    return " ".join(text.replace("**", "").split())


async def rankings(maker, q: Q, text: str) -> dict:
    reader = db.READERS[q.who]
    started = time.perf_counter()
    vector = db.EMBEDDINGS.embed_query(text)
    async with maker() as session:
        meaning = await store.by_meaning(session, reader, vector, CANDIDATES)
        keyword = await store.by_keyword(session, reader, text, CANDIDATES)
    rows = {r["id"]: r for r in [*meaning, *keyword]}
    order = fuse([r["id"] for r in meaning], [r["id"] for r in keyword])
    passages = [f"{rows[i]['path']}\n{rows[i]['text']}" for i in order]
    scores = db.RERANKER.scores(text, passages)
    ranked = sorted(zip(order, scores, strict=True), key=lambda pair: -pair[1])
    return {
        "keyword only": [(r, 0.0) for r in keyword],
        "meaning only": [(r, 0.0) for r in meaning],
        "hybrid": [(rows[i], 0.0) for i in order],
        "hybrid + rerank": [(rows[i], s) for i, s in ranked],
        "ms": (time.perf_counter() - started) * 1000,
    }


async def evaluate(chunker: str) -> dict:
    cut = {"structure": parse.structure_chunks, "recursive": parse.recursive_chunks,
           "fixed": parse.fixed_chunks}[chunker]  # fmt: skip
    maker = db.sessions()
    await db.load_corpus(maker, cut)
    texts = {}
    for key, name in (
        ("NW-HR-POL-001", "handbook_v3.0.md"),
        ("BB-GUIDE", "bluebird_handbook_v1.0.md"),
        ("NW-INVESTIGATIONS", "northwind_hr_investigations_v1.0.md"),
    ):
        blocks = parse.read_markdown((db.DOCS / name).read_text(encoding="utf-8"))
        for c in parse.structure_chunks(blocks):
            texts.setdefault(f"{key}:{c.section}", c.text)
    out = {}
    for q in QUESTIONS:
        out[q.id] = await rankings(maker, q, q.text) | {"texts": texts}
        rewritten = await rankings(maker, q, QUERIES[q.text])
        out[q.id][REWRITTEN] = rewritten["hybrid + rerank"]
        out[q.id]["ms"] = rewritten["ms"]
    return out


def recall(results, step, chunker, questions, budget=None) -> tuple[float, list[str]]:
    """The share of questions whose rule is in the top five, or within `budget` characters."""
    answerable = [q for q in questions if q.sections]
    missed = []
    for q in answerable:
        used, hit = 0, False
        for row, _ in results[q.id][step][:K]:
            used += len(row["text"])
            if budget and used > budget:
                break
            hit = hit or is_hit(q, row, chunker, results[q.id]["texts"])
        if not hit:
            missed.append(q.id)
    return 1 - len(missed) / len(answerable), missed


def other_office(results: dict) -> int:
    """Questions whose top five hold the carry-over deadline of the asker's other office."""
    wrong = {"London": "must be used by 31 March", "Berlin": "must be used by 30 June"}
    return sum(
        any(wrong[office] in _flat(r["text"]) for r, _ in results[q.id][REWRITTEN][:K])
        for q in QUESTIONS
        if (office := db.READERS[q.who].office) in wrong
    )


def main() -> None:
    lines = ["# Retrieval evaluation", ""]
    tune = [q for q in QUESTIONS if not q.holdout]
    held = [q for q in QUESTIONS if q.holdout]
    everything = {}
    for chunker in ("fixed", "recursive", "structure"):
        with db.database():
            done = db.alembic("upgrade", "head")
            assert done.returncode == 0, done.stderr
            everything[chunker] = db.run(evaluate, chunker)

    n = sum(bool(q.sections) for q in tune)
    lines += [f"## Chunking ({n} tuning questions with an answer)", "",
              "| Chunking | " + " | ".join(f"recall@{K}, {s}" for s in STEPS)
              + " | last step within 1,500 characters | questions shown the other office's deadline"
              + " | can name a section |",
              "|---|" + "---|" * (len(STEPS) + 3)]  # fmt: skip
    for chunker, results in everything.items():
        cells = [f"{recall(results, s, chunker, tune)[0]:.1%}" for s in STEPS]
        cells += [
            f"{recall(results, REWRITTEN, chunker, tune, 1500)[0]:.1%}",
            str(other_office(results)),
            "yes" if chunker == "structure" else "no",
        ]
        lines.append(f"| {chunker} | " + " | ".join(cells) + " |")

    results = everything["structure"]
    lines += ["", f"## Search steps, structure-aware chunks (recall@{K})", "",
              "| Step | Tuning set | Holdout set | Missed |", "|---|---|---|---|"]  # fmt: skip
    for step in STEPS:
        a, missed_a = recall(results, step, "structure", tune)
        b, missed_b = recall(results, step, "structure", held)
        lines.append(f"| {step} | {a:.1%} | {b:.1%} | {', '.join(missed_a + missed_b) or '-'} |")

    leaks = [
        (q.id, r["doc_key"], r["version"])
        for q in QUESTIONS
        for r, _ in results[q.id]["hybrid"] + results[q.id][REWRITTEN]
        if (r["doc_key"], r["version"]) not in db.allowed_for(db.READERS[q.who])
    ]
    lines += ["", f"Superseded, withdrawn, draft, future, expired or forbidden chunks: "
              f"**{len(leaks)}**", *[f"- {x}" for x in leaks]]  # fmt: skip

    lines += ["", "## Scores for the cut-off", "",
              "| Question | Set | Expected | Best right score | Top score | Top section |",
              "|---|---|---|---|---|---|"]  # fmt: skip
    for q in QUESTIONS:
        ranked = results[q.id][REWRITTEN]
        top = ranked[0] if ranked else (None, None)
        right = [s for r, s in ranked if is_hit(q, r, "structure", results[q.id]["texts"])]
        lines.append(
            f"| {q.text} ({q.who}) | {'holdout' if q.holdout else 'tuning'} | "
            f"{'yes' if q.sections else q.kind} | {f'{max(right):.2f}' if right else '-'} | "
            f"{f'{top[1]:.2f}' if ranked else '-'} | "
            f"{top[0]['section'] if ranked else '-'} |"
        )
    ms = [results[q.id]["ms"] for q in QUESTIONS]
    lines += ["", f"Search and rerank time per question: median {statistics.median(ms):.0f} ms, "
              f"slowest {max(ms):.0f} ms (this machine, 2 threads)."]  # fmt: skip
    text = "\n".join(lines) + "\n"
    OUT.write_text(text, encoding="utf-8", newline="\n")
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
