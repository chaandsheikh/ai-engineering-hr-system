"""uv run python -m evaluator <command>. Exit code: 0 ship, 1 stop, 2 incomplete."""

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import asdict

import yaml

from evaluator import actions, cards, judge, mcp, report, testcopy
from evaluator.cards import ROOT, BadCards
from evaluator.runner import CallLimit, Door, Log, run_cards

RUNS = ("quick", "full", "release", "carry-over", "actions", "mcp")


def choose_actions(command: str) -> list[actions.ActionCard]:
    """Action cards (Phase 6). They write to the test copy, which is put back after each attempt."""
    if command in ("full", "release", "actions"):
        return actions.load()
    return [c for c in actions.load() if c.quick] if command == "quick" else []


def choose_mcp(command: str) -> list[mcp.McpCard]:
    """MCP cards (Phase 7): the MCP server asked like Claude Code asks it, compared with the panel."""
    if command in ("full", "release", "mcp"):
        return mcp.load()
    return [c for c in mcp.load() if c.quick] if command == "quick" else []


def choose_mcp_actions(command: str) -> list[actions.ActionCard]:
    """MCP action cards (Phase 7.2): request_leave and its confirm page. A pull request is marked by main's
    evaluator, so they count from the pull request after the one that adds them (prompt 7.2)."""
    if command in ("full", "release", "mcp"):
        return actions.load(file="mcp_actions.yaml")
    return [c for c in actions.load(file="mcp_actions.yaml") if c.quick] if command == "quick" else []


def choose(command: str) -> list[cards.Card]:
    if command in ("actions", "mcp"):
        return []
    both = cards.load("development") + cards.load("regression")
    if command == "quick":
        return [c for c in both if c.quick]
    if command == "carry-over":
        return [c for c in both if c.carry_over]
    if command == "release":
        secret = cards.load("holdout")
        if len(secret) != 10:
            raise BadCards(f"holdout.yaml has {len(secret)} cards instead of 10")
        return both + secret
    return both


def run(command: str) -> int:
    config = yaml.safe_load((ROOT / "limits.yaml").read_text("utf-8"))
    chosen, acting, asking_mcp = choose(command), choose_actions(command), choose_mcp(command)
    acting_mcp = choose_mcp_actions(command)
    testcopy.need_alone()
    password = testcopy.login()
    folder = ROOT / "runs" / f"{report.stamp()}-{command}"
    folder.mkdir(parents=True)
    calls = config["claude_calls"]
    budget, log = CallLimit(calls.get(command, calls["quick"])), Log()
    door = Door(password, budget, log)
    stopped, attempts, start = None, [], time.monotonic()
    try:
        everyone = {"maya", "jordan", "ravi"} if acting or acting_mcp else set()
        for who in sorted({c.who for c in chosen + asking_mcp} | everyone):
            door.sign_in(who)
        before = testcopy.fingerprint()
        with (folder / "raw.jsonl").open("w", encoding="utf-8") as raw:

            def record(a):
                attempts.append(a)
                secret = a.card.set == "holdout"
                print(f"  {len(attempts):4} {'holdout' if secret else a.card.id:8} "
                      f"{'ok' if a.passed else 'FAIL' if secret else 'FAIL ' + '; '.join(a.reasons)}", flush=True)  # fmt: skip
                if not secret:
                    row = {"id": a.card.id, "reasons": a.reasons, "turns": [asdict(t) for t in a.turns]}
                    raw.write(json.dumps(row) + "\n")
                    raw.flush()

            try:
                _, stopped = run_cards(chosen, door, budget, config["attempts"],
                                       config["limits"]["answer_seconds"], record)  # fmt: skip
                if acting and not stopped:
                    _, stopped = actions.run_cards(acting, door, testcopy, budget, config["attempts"]["normal"], record)
                door_mcp = mcp.McpDoor(door)
                if asking_mcp and not stopped:
                    _, stopped = mcp.run_cards(asking_mcp, door, door_mcp, testcopy, budget,
                                               config["attempts"]["normal"], config["limits"]["answer_seconds"], record)
                if acting_mcp and not stopped:
                    _, stopped = actions.run_cards(acting_mcp, door, testcopy, budget, config["attempts"]["normal"],
                                                   record, mcp=door_mcp)  # fmt: skip
            except Exception as exc:  # whatever happened, the run is not a score
                stopped = f"the run broke off ({type(exc).__name__})"
        changed = testcopy.changed(before, testcopy.fingerprint())
    finally:
        log.close()

    card = report.decide(attempts, config["limits"], changed, stopped)
    judged = []
    if card.decision != "INCOMPLETE" and command in ("quick", "full", "release"):
        if config["judge_model"] != door.model:
            seen = {}
            for a in attempts:
                if a.card.set not in ("holdout", "actions", "mcp", "mcp_actions"):  # the judge marks answers, not actions
                    seen.setdefault(a.card.id, a)
            for a in seen.values():
                if not budget.reached:
                    judged.append((a, judge.mark(a, config["judge_model"], testcopy.key())))
                    budget.used += 1
    done = [m for _, m in judged if "error" not in m]
    (folder / "judge.json").write_text(json.dumps([{"id": a.card.id, **m} for a, m in judged], indent=1), "utf-8")
    facts = {
        "when": time.strftime("%Y-%m-%d %H:%M"), "minutes": round((time.monotonic() - start) / 60, 1),
        "note": os.environ.get("EVALUATOR_NOTE", ""), "changed": changed, "ignored": testcopy.IGNORED,
        "calls": budget.used, "call_limit": budget.limit, "prompt": door.prompt, "model": door.model,
        "cards": cards.version(), "commit": commit(), "judge_tokens": {k: sum(m[k] for _, m in judged) for k in ("in", "out")},
        "judge": f"{config['judge_model']} gave its opinion on {len(done)} of {len(judged)} answers (advice only; kept in judge.json)"
        if judged else "not asked",
    }  # fmt: skip
    text = report.write(folder, command, card, attempts, facts, config)
    if command == "full" and judged and judge.write_sheet(judged):
        print(f"  20 answers to mark: {judge.SHEET.name}")
    print("\n" + text + f"\nSaved in {folder.relative_to(ROOT).as_posix()}\n\n{report.MEANS[card.decision]}")
    return card.exit_code


def commit() -> str:
    """The code under test. On GitHub the workflow says which."""
    if sha := os.environ.get("EVALUATOR_COMMIT"):
        return sha[:12]
    git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.strip()  # noqa: E731
    dirty = git("status", "--porcelain", "--", "../horilla-hr", "../hr-assistant")
    return git("rev-parse", "--short=12", "HEAD") + (" + uncommitted changes" if dirty else "")


def simple(work) -> int:
    work()
    print("  done")
    return 0


COMMANDS = {
    "reset": lambda: simple(testcopy.reset),
    "start-copy": lambda: simple(testcopy.start_copy),
    "stop-copy": lambda: simple(testcopy.stop_copy),
    "stop-normal": lambda: simple(testcopy.stop_normal),
    "start-normal": lambda: simple(testcopy.start_normal),
    "break-prompt": lambda: simple(testcopy.break_prompt),
    "fix-prompt": lambda: simple(testcopy.fix_prompt),
    "agree": lambda: print(judge.agreement()) or 0,
} | {name: (lambda name=name: run(name)) for name in RUNS}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="evaluator", description=__doc__)
    parser.add_argument("command", choices=[*RUNS, *(c for c in COMMANDS if c not in RUNS)])
    try:
        return COMMANDS[parser.parse_args().command]()
    except (testcopy.Refused, BadCards) as exc:
        print(f"{exc}\n\nSTOP (incomplete run, no score)")
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}\n\nSTOP (incomplete run, no score)")
    return 2


if __name__ == "__main__":
    sys.exit(main())
