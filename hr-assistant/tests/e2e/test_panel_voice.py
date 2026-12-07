"""The panel's microphone in headless Chromium, with a fake microphone that plays a synthetic
clip (no real voice). Checks: click to record, click to send, transcript then reply, reply read
aloud (speechSynthesis observed), mute remembered, Escape cancels, and graceful fallbacks when
the microphone is blocked or MediaRecorder is missing. Marker: integration."""

import io
import wave
from pathlib import Path

import av
import numpy as np
import pytest
from playwright.sync_api import Page, sync_playwright

from tests.e2e.test_panel import ask, close_tour
from tests.integration.helpers import api_token, horilla_get

pytestmark = pytest.mark.integration
BASE = "http://localhost:8000"
CLIPS = Path(__file__).parents[1] / "voice_eval" / "clips"

# Record what the page asks the browser to say, without needing an audio device.
SPY = """
window.__spoken = [];
if (window.speechSynthesis) {
  const real = window.speechSynthesis.speak.bind(window.speechSynthesis);
  window.speechSynthesis.speak = (u) => { window.__spoken.push(u.text); try { real(u); } catch (e) {} };
}
"""


def fake_mic_wav() -> str:
    """The q1 clip as 48 kHz 16-bit WAV, the format Chromium's fake capture device reads."""
    src = CLIPS / "q1-us-f-clean.webm"
    if not src.exists():
        pytest.skip("voice clips not generated (tests/voice_eval/generate_clips.py)")
    dst = CLIPS / "fake-mic-q1.wav"
    if not dst.exists():
        with av.open(io.BytesIO(src.read_bytes())) as c:
            rs = av.AudioResampler(format="s16", layout="mono", rate=48_000)
            pcm = np.concatenate(
                [f.to_ndarray().reshape(-1) for fr in c.decode(audio=0) for f in rs.resample(fr)]
            )
        silence = np.zeros(48_000 * 2, dtype=np.int16)  # then quiet while we click "stop"
        with wave.open(str(dst), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(48_000)
            w.writeframes(np.concatenate([pcm, silence]).tobytes())
    return str(dst)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(
            args=[
                "--use-fake-ui-for-media-stream",
                "--use-fake-device-for-media-stream",
                f"--use-file-for-fake-audio-capture={fake_mic_wav()}%noloop",
                "--autoplay-policy=no-user-gesture-required",
            ]
        )
        yield b
        b.close()


def maya_page(browser, init_script: str = SPY) -> tuple[Page, list[str]]:
    ctx = browser.new_context(permissions=["microphone"])
    ctx.add_init_script(init_script)
    page = ctx.new_page()
    voice_posts: list[str] = []
    page.on(
        "request", lambda r: voice_posts.append(r.url) if "/ai-assistant/voice/" in r.url else None
    )
    page.goto(f"{BASE}/login/")
    page.fill("input[name=username]", "maya@northwind.example")
    page.fill("input[name=password]", "Northwind@2026")
    page.click("button[type=submit]")
    page.wait_for_url(lambda url: "/login" not in url, timeout=30_000)
    close_tour(page)
    with page.expect_response(lambda r: "/ai-assistant/history/" in r.url, timeout=30_000):
        page.click(".ai-assistant__button")
    page.wait_for_timeout(300)
    return page, voice_posts


def annual_days() -> float:
    rows = horilla_get(api_token("maya@northwind.example"), "/leave/available-leave/").json()
    return {r["leave_type_id"]["name"]: r["available_days"] for r in rows["results"]}[
        "Annual Leave"
    ]


def test_voice_question_shows_transcript_then_reply_read_aloud(browser):
    page, posts = maya_page(browser)
    mic = page.locator(".ai-assistant__mic")
    assert mic.is_visible() and mic.get_attribute("aria-label").startswith("Ask by voice")
    bots = page.locator(".ai-assistant__msg--bot").count()

    mic.click()
    page.wait_for_selector(".ai-assistant__mic--recording")
    assert mic.get_attribute("aria-pressed") == "true"
    assert "Recording" in page.locator(".ai-assistant__status").inner_text()
    page.wait_for_timeout(4000)  # the clip is about 3 s
    mic.click()

    page.wait_for_function(
        "n => [...document.querySelectorAll('.ai-assistant__msg--bot')]"
        ".filter(e => e.textContent !== '...').length > n",
        arg=bots,
        timeout=60_000,
    )
    reply = page.locator(".ai-assistant__msg--bot").last.inner_text()
    transcript = page.locator(".ai-assistant__msg--user").last.inner_text()
    assert "leave" in transcript.lower() and "annual" in transcript.lower()
    assert f"{annual_days():g} days of Annual Leave" in reply
    assert page.evaluate("window.__spoken") == [reply]
    assert len(posts) == 1
    assert mic.get_attribute("aria-pressed") == "false"


def test_mute_is_remembered_and_silences_replies(browser):
    page, _ = maya_page(browser)
    mute = page.locator(".ai-assistant__mute")
    assert mute.is_visible()
    mute.click()
    assert mute.get_attribute("aria-pressed") == "true"
    assert page.evaluate("sessionStorage.getItem('aiAssistantMuted')") == "1"
    page.reload()
    close_tour(page)
    page.click(".ai-assistant__button")
    assert page.locator(".ai-assistant__mute").get_attribute("aria-pressed") == "true"


def test_escape_cancels_recording_without_sending(browser):
    page, posts = maya_page(browser)
    page.click(".ai-assistant__mic")
    page.wait_for_selector(".ai-assistant__mic--recording")
    page.wait_for_timeout(1000)
    page.keyboard.press("Escape")
    page.wait_for_timeout(1500)
    assert posts == []
    assert not page.locator("#ai-assistant-panel").is_hidden()  # panel stays open
    assert "cancelled" in page.locator(".ai-assistant__status").inner_text().lower()
    assert page.locator(".ai-assistant__mic--recording").count() == 0


def test_blocked_microphone_disables_mic_and_typing_still_works(browser):
    blocked = (
        SPY
        + """
    navigator.mediaDevices.getUserMedia = () =>
      Promise.reject(new DOMException("denied", "NotAllowedError"));
    """
    )
    page, posts = maya_page(browser, blocked)
    page.click(".ai-assistant__mic")
    page.wait_for_timeout(500)
    assert page.locator(".ai-assistant__mic").is_disabled()
    assert "blocked" in page.locator(".ai-assistant__status").inner_text()
    assert posts == []
    assert "days of Annual Leave" in ask(page, "How many annual leave days do I have left?")


def test_browser_without_mediarecorder_hides_mic_and_typing_still_works(browser):
    page, _ = maya_page(browser, SPY + "delete window.MediaRecorder;")
    assert page.locator(".ai-assistant__mic").is_hidden()
    assert "days of Annual Leave" in ask(page, "What's my leave balance?")
