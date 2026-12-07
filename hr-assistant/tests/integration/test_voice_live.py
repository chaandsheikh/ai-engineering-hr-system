"""Voice against the running stacks: synthetic clips through the real bridge, the real local
speech model and the real Horilla API (marker: integration). Needs the clips:
    uv run --group eval python -m tests.voice_eval.generate_clips"""

import subprocess
import time
from pathlib import Path

import httpx
import pytest

from tests.integration.helpers import (
    ASSISTANT,
    NO_CONV,
    SECRET,
    WebUser,
    api_token,
    db_password,
    horilla_get,
    psql,
)

pytestmark = pytest.mark.integration
CLIPS = Path(__file__).parents[1] / "voice_eval" / "clips"
MAYA, JORDAN = "maya@northwind.example", "jordan@northwind.example"


def clip(name: str) -> bytes:
    path = CLIPS / name
    if not path.exists():
        pytest.skip("voice clips not generated (tests/voice_eval/generate_clips.py)")
    return path.read_bytes()


@pytest.fixture(scope="module")
def maya():
    return WebUser(MAYA)


def annual_days(email: str) -> float:
    rows = horilla_get(api_token(email), "/leave/available-leave/").json()["results"]
    return {r["leave_type_id"]["name"]: float(r["available_days"]) for r in rows}["Annual Leave"]


@pytest.mark.parametrize(
    "name", ["q1-us-f-clean.webm", "q1-gb-m-noise10.webm", "q2-in-f-clean.webm"]
)
def test_maya_voice_leave_balance_matches_horilla(maya, name):
    r = maya.say(clip(name))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "answered"
    assert "leave" in body["transcript"].lower()
    assert body["intent"] == "my_leave_balance"
    assert f"{annual_days(MAYA):g} days of Annual Leave" in body["reply"]
    typed = maya.ask(body["transcript"]).json()
    assert typed["reply"] == body["reply"] and typed["intent"] == body["intent"]


def test_maya_voice_salary_is_refused_like_typed(maya):
    body = maya.say(clip("q7-us-f-clean.webm")).json()
    typed = maya.ask("What is Jordan's salary?").json()
    assert body["intent"] == typed["intent"] == "refused_topic"
    assert body["reply"] == typed["reply"]


def test_silence_gets_didnt_catch_that(maya):
    body = maya.say(clip("silence.webm")).json()
    assert body["outcome"] == "no_speech" and "didn't catch that" in body["reply"]


def test_voice_refusals_through_the_bridge(maya):
    assert maya.say(b"RIFF0000WAVEfmt ", "audio/wav").status_code == 415
    assert maya.say(b"\x1a\x45\xdf\xa3" + b"\0" * 1_000_001).status_code == 413


def test_voice_direct_needs_secret_and_token():
    data = clip("q1-us-f-clean.webm")
    h = {"Content-Type": "audio/webm"}
    assert httpx.post(f"{ASSISTANT}/v1/voice", content=data, headers=h).status_code == 401
    h["X-Assistant-Secret"] = SECRET
    assert httpx.post(f"{ASSISTANT}/v1/voice", content=data, headers=h).status_code == 401
    h["X-Horilla-Token"] = "not-a-jwt"
    assert (
        httpx.post(f"{ASSISTANT}/v1/voice", content=data, headers=h, timeout=30).status_code == 401
    )


def test_only_transcript_text_is_stored_and_nothing_audio_is_logged(maya):
    marker_since = time.strftime("%Y-%m-%dT%H:%M:%S")
    body = maya.say(clip("q2-us-f-clean.webm")).json()
    transcript = body["transcript"]
    rows = psql(
        "ai_assistant",
        "ai_assistant_db",
        "select m.content from message m join conversation c on c.id=m.conversation_id "
        "where c.horilla_employee_id=25 and m.role='user' order by m.created_at desc limit 1",
        password=db_password(),
    ).stdout.strip()
    assert rows == transcript
    logs = subprocess.run(
        ["docker", "logs", "--since", marker_since, "hr-assistant-hr-assistant-1"],
        capture_output=True,
        text=True,
        env=NO_CONV,
    )
    text = logs.stdout + logs.stderr
    assert "voice outcome=answered" in text
    assert transcript not in text
    # No audio file anywhere a process could have written one.
    found = subprocess.run(
        [
            "docker",
            "exec",
            "hr-assistant-hr-assistant-1",
            "sh",
            "-c",
            r"find / -xdev \( -name '*.webm' -o -name '*.ogg' -o -name '*.wav' -o -name '*.m4a' \) "
            "-newer /app/alembic.ini 2>/dev/null | head",
        ],
        capture_output=True,
        text=True,
        env=NO_CONV,
    ).stdout.strip()
    assert found == ""


@pytest.mark.resilience
def test_voice_with_fastapi_stopped_shows_unavailable_and_horilla_works():
    from tests.integration.test_resilience import horilla_works, sh, wait_healthy

    user = WebUser(MAYA)
    data = clip("q1-us-f-clean.webm")
    sh("docker", "stop", "hr-assistant-hr-assistant-1")
    try:
        assert horilla_works(user)
        r = user.say(data)
        assert r.status_code == 503 and "not available" in r.json()["error"]
        assert user.ask("my leave balance").status_code == 503
    finally:
        sh("docker", "start", "hr-assistant-hr-assistant-1")
        wait_healthy("hr-assistant-hr-assistant-1")
    # Back up: the model reloads in the background, then voice answers again.
    for _ in range(30):
        r = user.say(data)
        if r.status_code == 200:
            break
        time.sleep(2)
    assert r.json()["intent"] == "my_leave_balance"
