"""The Phase 4 demo with everything real: Horilla, the bridge, voice, the database and Claude."""

import re
from pathlib import Path

import pytest

from tests.integration.helpers import WebUser
from tests.integration.policy_helpers import Publisher

pytestmark = pytest.mark.integration
N = "@northwind.example"
TWO_OR_FIVE = "Should I take two days off in December, or five?"
SECOND = "What about the second one?"
SEVEN = re.compile(r"\b(7|seven)\b", re.I)
CLIP = Path(__file__).parents[1] / "voice_eval" / "clips" / "p4-us-f-clean.webm"
RULE = """# Desk plants

## 1. Desk plants

Every employee may keep up to 14 desk plants at the office.

## 2. Watering

Desk plants must be watered by the employee every 9 days.
"""


@pytest.fixture(scope="module")
def maya():
    return WebUser("maya" + N)


def test_the_second_one_is_five_days_typed_and_spoken(maya):
    assert maya.ask(TWO_OR_FIVE).json()["route"] == "claude"
    typed = maya.ask(SECOND).json()
    assert SEVEN.search(typed["reply"]) and "plan_leave" in typed["tools_used"], typed
    maya.ask(TWO_OR_FIVE)
    spoken = maya.say(CLIP.read_bytes()).json()
    assert "second one" in spoken["transcript"].lower()
    assert SEVEN.search(spoken["reply"]) and "plan_leave" in spoken["tools_used"], spoken


def test_another_person_and_a_new_login_get_a_short_question(maya):
    maya.ask(TWO_OR_FIVE)
    leaver = WebUser("maya" + N)
    assert SEVEN.search(leaver.ask(SECOND).json()["reply"])
    ravi = WebUser("ravi" + N).ask(SECOND).json()["reply"]
    assert ("?" in ravi or "full question" in ravi) and not re.search(r"five|two|7", ravi), ravi
    leaver.logout()
    again = WebUser("maya" + N).ask(SECOND).json()["reply"]
    assert ("?" in again or "full question" in again) and not SEVEN.search(again), again


def test_a_policy_withdrawn_in_the_middle_of_a_chat_is_not_used(maya):
    elena = Publisher(WebUser("elena" + N))
    id_ = elena.upload("desk_plants.md", RULE.encode()).json()["id"]
    try:
        elena.wait(id_)
        details = elena.details("1.0", "2026-01-01", doc_key="NW-PLANTS", title="Desk plants")
        assert elena.act(id_, "publish", details).status_code == 200
        first = maya.ask("What does the policy say about desk plants?").json()
        assert first["sources"] and "14" in first["reply"], first
        assert elena.act(id_, "withdraw").status_code == 200
        then = maya.ask("And how many of them may I keep?").json()
        assert "14" not in then["reply"] and not then["sources"], then
    finally:
        elena.act(id_, "withdraw")
        assert elena.delete(id_).status_code == 200
