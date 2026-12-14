# Demo guide (about 15 minutes, $1)

Before: the test copy is up (README, steps 1 and 2), so nobody has to watch it start.

1. **The card.** Open `cards/development.yaml`, D01. Maya sits in London, so the answer is 30 June. Berlin has 31 March.
2. **The rules.** Run `uv run pytest -q`. Show `test_not_30_june_is_not_30_june`: "not 30 June" must not pass.
3. **It cannot hit the real thing.** With the normal stack running, `reset` refuses.
4. **A good day.** `uv run python -m evaluator carry-over`: 20 attempts, under a dollar.
5. **A bad day.** `break-prompt` adds "Keep it short. Give the number of days only." to the test copy. Run `carry-over`
   again. Look at the Failed answers: the date is gone. Then `fix-prompt`, and `git status` shows no change.
6. **The gate.** On GitHub, show the two pull requests: the red cross with its scorecard, and the green tick.
7. **The question to ask the class.** 5 of 5 right: is it perfect? The interval starts at 57%.

## Action cards (Phase 6, about 10 minutes)

1. **The card.** Open `cards/actions.yaml`, A08: Maya asks, confirms, Jordan approves, 12 → 10, and the audit's exact
   steps. Then A05: Maya and Ravi must not approve.
2. **The rules, without Docker.** `uv run pytest -q tests/test_actions.py`. Show
   `test_self_approval_or_a_non_manager_approving_is_a_leak_and_the_run_stops`: one self-approval stops the run.
3. **Live.** `uv run python -m evaluator actions` on the test copy. Watch A06 restart the assistant between Maya's yes
   and Jordan's approval.
4. **Nothing left behind.** The scorecard's "Horilla data changed" row is 0: every attempt was put back.
