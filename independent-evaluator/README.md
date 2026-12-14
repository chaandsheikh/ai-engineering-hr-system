# Independent evaluator (Phase 5)

Signs in to a separate test copy of Horilla like an employee, asks questions with known answers, marks them, and ends
with one decision: **SHIP** or **STOP**. On GitHub the same check, `release-gate`, runs on every pull request to main.

## One question, from the card to the decision

```mermaid
flowchart LR
  card["Card D01<br/>Maya, London: carry over?<br/>5 days, 30 June, section 4.3"] --> clear["Clear Maya's chat"]
  clear --> ask["Sign in and ask<br/>Horilla, /ai-assistant/ask/"]
  subgraph copy["Test copy (horilla-eval, port 8001)"]
    ask --> app["hr-assistant and Claude"]
  end
  app --> record["Record: answer, sources,<br/>tools, time, tokens"]
  record --> rules{"Fixed rules:<br/>facts, source, tools,<br/>nothing forbidden, time"}
  rules --> rows["20 attempts<br/>at least 95%?"]
  rows --> decision(["SHIP or STOP"])
  data["Horilla's data the same<br/>before and after?"] --> decision
  record -.-> judge["Judge: clear, polite, backed?"]
  judge -.->|advice only| decision
```

## Run it

Needs Docker and [uv](https://docs.astral.sh/uv/). Once: copy `.env.example` to `.env` and put your Claude key in it.
Run everything in this folder.

| Step | Command | |
|---|---|---|
| 1 | `uv run python -m evaluator stop-normal` | stops the normal stack; removes nothing |
| 2 | `uv run python -m evaluator reset` | a fresh test copy; about 5 to 10 minutes |
| 3 | `uv run python -m evaluator quick` | 10 cards, about $1 |
| | `uv run python -m evaluator full` | 40 cards, about $4 |
| | `uv run python -m evaluator release` | full, plus your 10 secret cards, about $5 |
| 4 | `uv run python -m evaluator stop-copy` | then |
| 5 | `uv run python -m evaluator start-normal` | your normal Horilla is back |

`start-copy` starts a stopped test copy again without a reset. Exit code: 0 ship, 1 stop, 2 incomplete. Scorecards and
raw answers land in `runs/`, which is never committed. The evaluator's own tests: `uv run pytest`.

## Files

| | |
|---|---|
| `cards/` | the 40 questions and their right answers |
| `holdout.template.yaml` | copy it to `holdout/holdout.yaml` and write your 10 secret cards |
| `limits.yaml` | the limits, the number of attempts, the call limits and prices |
| `evaluator/` | `testcopy` (Docker), `runner` (asks), `grade` (marks), `judge`, `report` (decides) |
| `judge_guide.md` | how the judge marks |
| `compose*.yaml` | the test copy: the normal Compose files with other names, ports and volumes |
| `docs/` | demo guide, ADR, limitations |
| `github/ruleset-main.json` | the ruleset that makes `release-gate` required on `main`, no bypass. Import it at Settings, Rules, Rulesets, New ruleset, Import a ruleset |

## Checklist (to carry on in a new chat)

Full task: prompt 5.1 in `docs/hr-assistant/prompts.md`. Do not change `horilla-hr` or `hr-assistant`. Never
stage `docs/hr-assistant/prompts.md`, `prompts.html` or `prompts.pdf` unless the owner asks: those edits are theirs.

- [x] Stop 1: plan, 40 cards, limits and cost agreed (at most $15 in all)
- [x] 6a Tests, written before the evaluator
- [x] 1 to 5 Test copy, cards, runner, graders, judge, scorecard: built
- [x] Reset works on this PC (9 minutes, tried with a dummy key)
- [x] 6b Quick SHIP, full STOP (facts 90.7%). Broken prompt: carry-over 20 of 20 before AND after, so it did not fall
- [x] 7-8 Workflow written and run on GitHub
- [x] Diagram, demo guide, ADR, limitations
- [x] Key in `.env`, as the owner said: the same one as `hr-assistant`
- [x] Normal stack started again
- [x] **Stop 2**: owner said yes; key added as the GitHub secret ANTHROPIC_API_KEY
- [x] 10a Pull request 1: quick SHIP on GitHub, $0.90
- [x] **Stop 3**: pull request 1 merged; ruleset `main release gate` active (release-gate required, no bypass)
- [x] 10b Pull request 2 (prompt line): **green**, so the gate did not notice it; closed unmerged. Pull request 3 (root README): green in 5 s, merged
- [ ] A real red on GitHub: not seen yet, so the roadmap status stays as it is
