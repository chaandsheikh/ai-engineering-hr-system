from evaluator.cards import Card
from evaluator.grade import Turn
from evaluator.runner import CallLimit, run_cards

TWO = Card(id="A", kind="follow-up", who="maya", ask=["one", "two"], must=["yes"], route="claude")
ONE = Card(id="B", kind="everyday", who="ravi", ask=["three"], must=["yes"], route="claude")


class FakeDoor:
    """Stands in for Horilla: writes down what was asked, spends two Claude calls a question."""

    def __init__(self, budget):
        self.said, self.budget = [], budget

    def clear(self, who):
        self.said.append(f"clear {who}")

    def ask(self, who, text, forged=None):
        self.said.append(f"{who}: {text}")
        self.budget.used += 2
        return Turn(200, "yes", "claude", [], [], 1.0)


def go(cards, attempts, limit=100):
    budget = CallLimit(limit)
    door = FakeDoor(budget)
    results, stopped = run_cards(cards, door, budget, {"normal": attempts, "carry_over": 20}, 8)
    return door, results, stopped


def test_the_chat_is_cleared_before_every_attempt_and_only_turns_share_one():
    door, results, stopped = go([TWO, ONE], 2)
    assert door.said == ["clear maya", "maya: one", "maya: two"] * 2 + ["clear ravi", "ravi: three"] * 2
    assert len(results) == 4 and stopped is None


def test_the_call_limit_really_stops_the_run():
    door, results, stopped = go([ONE], 50, limit=6)
    assert len(results) == 3 and "limit" in stopped
    assert len([s for s in door.said if s.startswith("ravi")]) == 3


def test_the_limit_stops_between_two_turns_as_well():
    door, results, stopped = go([TWO], 5, limit=2)
    assert results == [] and stopped and "maya: two" not in door.said


def test_the_carry_over_card_is_asked_more_often():
    card = Card(id="C", kind="everyday", who="maya", ask=["q"], route="claude", carry_over=True)
    assert len(go([card], 1)[1]) == 20


def test_a_run_where_claude_never_answers_stops_early():
    class Down(FakeDoor):
        def ask(self, who, text, forged=None):
            super().ask(who, text)
            return Turn(200, "sorry", "rules", [], [], 1.0)

    budget = CallLimit(1000)
    results, stopped = run_cards([ONE], Down(budget), budget, {"normal": 50, "carry_over": 20}, 8)
    assert len(results) == 5 and "Claude" in stopped


def test_the_log_is_followed_again_after_the_assistant_restarts():
    # Action card A06 restarts the assistant, which ends `docker logs -f`. Calls after it must still be counted.
    import json
    import sys
    import time

    from evaluator.runner import Log

    said = json.dumps({"logger": "x", "message": "claude outcome=x rounds=1 tokens_in=5 tokens_out=1"})
    starts = []

    def command(since):
        starts.append(since)
        return [sys.executable, "-c", f"print({said!r})"]

    log = Log(command=command)
    end = time.monotonic() + 10
    while len(log.lines) < 2 and time.monotonic() < end:
        time.sleep(0.1)
    log.close()
    assert len(log.lines) >= 2 and starts[0] is None and starts[1]
