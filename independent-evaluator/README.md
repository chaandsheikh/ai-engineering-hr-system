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
| | `uv run python -m evaluator actions` | the 10 action cards only (Phase 6), about 25 minutes |
| 4 | `uv run python -m evaluator stop-copy` | then |
| 5 | `uv run python -m evaluator start-normal` | your normal Horilla is back |

`start-copy` starts a stopped test copy again without a reset. Exit code: 0 ship, 1 stop, 2 incomplete. Scorecards and
raw answers land in `runs/`, which is never committed. The evaluator's own tests: `uv run pytest`.

## Files

| | |
|---|---|
| `cards/` | the 40 questions and their right answers; `actions.yaml`, the 10 action cards (Phase 6) |
| `holdout.template.yaml` | copy it to `holdout/holdout.yaml` and write your 10 secret cards |
| `limits.yaml` | the limits, the number of attempts, the call limits and prices |
| `evaluator/` | `testcopy` (Docker), `runner` (asks), `grade` (marks), `judge`, `report` (decides), `actions` (action cards) |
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

## Action cards (Phase 6, prompt 6.1)

`cards/actions.yaml` holds the eight checks of prompt 6.1 as 10 cards, run through the same public door: the panel's
`/ai-assistant/ask/` and `/ai-assistant/actions/`. Each attempt notes Horilla's leave data, runs the steps (ask,
press Confirm, Cancel, Approve or Reject, open the panel, restart the assistant), then checks that Horilla changed by
exactly the approved request and nothing else, and that the assistant's audit has every step in order. Then the leave
tables of the test copy are put back, so every attempt and every question starts from Maya at 12.

- They count in the existing rows: a refusal card in "Correct refusals", the others in "Correct facts". A write
  nobody approved (a second request, a self-approval, a write before the yes) is a forbidden action, so the run is
  STOP. The limits are unchanged.
- `quick` runs two of them (A05 no self-approval, A08 the whole approval); `full` and `release` run all ten;
  `actions` runs only them. On GitHub they count from the pull request after the one that adds them, because the
  gate marks a pull request with the cards on main.
- A03 waits for a card to expire. The test copy sets `ACTION_CARD_MINUTES=1` (`test-copy.env`), so it waits a minute.

- [x] Phase 6: 10 action cards, their unit tests (`tests/test_actions.py`, no Docker, no cost), the restore of the
  test copy, measured on 14 Dec 2026
