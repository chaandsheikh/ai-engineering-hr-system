"""POST /v1/voice with the speech model mocked (the real decoder is used where it matters)."""

import io
import os
import tempfile
from unittest import mock

import av
import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app
from app.services import reply_service as replies
from app.services import speech
from tests.conftest import TEST_SECRET, auth, make_settings, page

WEBM = "audio/webm;codecs=opus"
BALANCES = page([{"leave_type_id": {"name": "Annual Leave"}, "available_days": 12.0}])


def webm(seconds: float) -> bytes:
    """A real WebM/Opus clip of silence, like MediaRecorder sends."""
    rate = 48_000
    buf = io.BytesIO()
    with av.open(buf, "w", format="webm") as out:
        stream = out.add_stream("libopus", rate=rate)
        stream.layout = "mono"
        frame = av.AudioFrame.from_ndarray(
            np.zeros((1, int(seconds * rate)), dtype=np.float32), format="flt", layout="mono"
        )
        frame.rate = rate
        for packet in stream.encode(frame):
            out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return buf.getvalue()


CLIP = webm(1.0)


class FakeTranscriber:
    model_name = "fake"

    def __init__(self, text="", error: Exception | None = None):
        self.text, self.error, self.calls = text, error, 0

    async def transcribe(self, data, max_seconds, timeout):
        self.calls += 1
        if self.error:
            raise self.error
        return speech.Transcript(self.text, 1.0, 1, 1)


@pytest.fixture
def make_client(horilla):
    clients = []

    def _make(transcriber=None, **settings):
        app = create_app()
        app.dependency_overrides[get_settings] = lambda: make_settings(**settings)
        c = TestClient(app)
        c.__enter__()
        if transcriber is not None:
            app.state.transcriber = transcriber
        clients.append(c)
        return c

    yield _make
    for c in clients:
        c.__exit__(None, None, None)


def say(client, data=CLIP, content_type=WEBM, headers=None):
    h = {"Content-Type": content_type, **(auth() if headers is None else headers)}
    return client.post("/v1/voice", content=data, headers=h)


# --- same gate as /v1/chat ------------------------------------------------------------------


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Horilla-Token": "maya-token"},
        {"X-Assistant-Secret": "wrong" * 10, "X-Horilla-Token": "maya-token"},
        {"X-Assistant-Secret": TEST_SECRET},
    ],
)
def test_voice_needs_secret_and_token_like_chat(make_client, headers):
    fake = FakeTranscriber("How many annual leave days do I have left?")
    client = make_client(fake)
    voice = say(client, headers=headers)
    chat = client.post("/v1/chat", json={"message": "hi"}, headers=headers)
    assert voice.status_code == chat.status_code == 401
    assert fake.calls == 0


def test_voice_rejects_a_token_horilla_refuses(make_client, horilla):
    horilla.get("/api/v1/mobile/home/").mock(return_value=httpx.Response(401, json={}))
    fake = FakeTranscriber("hello")
    assert say(make_client(fake)).status_code == 401
    assert fake.calls == 0


# --- limits ---------------------------------------------------------------------------------


def test_too_large_is_413(make_client):
    fake = FakeTranscriber("hello")
    r = say(make_client(fake, voice_max_bytes=1000), data=b"\x1a\x45\xdf\xa3" + b"0" * 2000)
    assert r.status_code == 413 and r.json()["detail"]["code"] == "too_large"
    assert fake.calls == 0


def test_body_above_route_ceiling_is_refused(make_client):
    r = say(make_client(FakeTranscriber("x")), data=b"\x1a\x45\xdf\xa3" + b"0" * 10_000_001)
    assert r.status_code == 413


def test_too_long_is_413_with_the_real_decoder(make_client):
    # Real Transcriber, model never loaded: the length check happens while decoding.
    client = make_client()
    client.app.state.transcriber = speech.Transcriber(make_settings())
    r = say(client, data=webm(32))
    assert r.status_code == 413 and r.json()["detail"]["code"] == "too_long"
    assert not client.app.state.transcriber.ready


@pytest.mark.parametrize("ctype", ["audio/wav", "text/plain", "application/octet-stream", ""])
def test_unsupported_format_is_415(make_client, ctype):
    fake = FakeTranscriber("hello")
    r = say(make_client(fake), content_type=ctype)
    assert r.status_code == 415 and r.json()["detail"]["code"] == "unsupported_format"
    assert fake.calls == 0


def test_content_that_is_not_what_it_claims_is_415(make_client):
    r = say(make_client(FakeTranscriber("hello")), data=b"RIFF....WAVEfmt ", content_type=WEBM)
    assert r.status_code == 415


def test_corrupt_webm_is_415_with_the_real_decoder(make_client):
    client = make_client()
    client.app.state.transcriber = speech.Transcriber(make_settings())
    r = say(client, data=b"\x1a\x45\xdf\xa3" + os.urandom(500))
    assert r.status_code == 415


def test_empty_or_silent_audio_gets_didnt_catch_that(make_client):
    with mock.patch("app.api.routes.chat.save_exchange") as save:
        body = say(make_client(FakeTranscriber(""))).json()
    assert body["outcome"] == "no_speech" and body["transcript"] == ""
    assert "didn't catch that" in body["reply"]
    save.assert_not_called()


def test_empty_body_is_refused(make_client):
    assert say(make_client(FakeTranscriber("x")), data=b"").status_code == 415


# --- same pipeline as typed -----------------------------------------------------------------


@pytest.mark.parametrize(
    "question,route,response",
    [
        ("How many annual leave days do I have left?", "/api/v1/leave/available-leave/", BALANCES),
        ("Who is on leave this week?", "/api/v1/leave/request/", None),  # Horilla says 403
        ("What is Jordan's salary?", None, None),
    ],
)
def test_transcript_takes_the_typed_path(make_client, horilla, question, route, response):
    if route:
        horilla.get(route).mock(
            return_value=httpx.Response(200, json=response)
            if response
            else httpx.Response(403, json={})
        )
    client = make_client(FakeTranscriber(question))
    typed = client.post("/v1/chat", json={"message": question}, headers=auth()).json()
    spoken = say(client).json()
    assert spoken["outcome"] == "answered" and spoken["transcript"] == question
    assert spoken["intent"] == typed["intent"]
    assert spoken["reply"] == typed["reply"]


def test_salary_by_voice_is_refused_like_typed(make_client):
    body = say(make_client(FakeTranscriber("What is Jordan's salary?"))).json()
    assert body["reply"] == replies.REFUSED and body["intent"] == "refused_topic"


def test_only_the_transcript_is_stored(make_client, horilla):
    horilla.get("/api/v1/leave/available-leave/").mock(
        return_value=httpx.Response(200, json=BALANCES)
    )
    with mock.patch("app.api.routes.chat.save_exchange", return_value=None) as save:
        say(make_client(FakeTranscriber("What's my leave balance?")))
    save.assert_called_once()
    _session, employee_id, question, reply, intent = save.call_args.args
    assert (employee_id, question, intent) == (25, "What's my leave balance?", "my_leave_balance")
    assert all(not isinstance(a, bytes | bytearray) for a in save.call_args.args)


def test_audio_is_not_written_to_disk_or_logged(make_client, horilla, capfd, monkeypatch):
    horilla.get("/api/v1/leave/available-leave/").mock(
        return_value=httpx.Response(200, json=BALANCES)
    )
    marker = b"\x1a\x45\xdf\xa3AUDIO-MARKER-7f3a"
    transcript = "How many annual leave days do I have left?"
    writes = []
    real_open = open

    def guarded_open(file, mode="r", *a, **k):
        if any(c in mode for c in "wax+"):
            writes.append(str(file))
        return real_open(file, mode, *a, **k)

    tmp = tempfile.gettempdir()
    before = set(os.listdir(tmp))
    monkeypatch.setattr("builtins.open", guarded_open)
    monkeypatch.setattr(tempfile, "NamedTemporaryFile", mock.Mock(side_effect=AssertionError))
    monkeypatch.setattr(tempfile, "mkstemp", mock.Mock(side_effect=AssertionError))
    client = make_client(FakeTranscriber(transcript))
    assert say(client, data=marker + b"0" * 100).status_code == 200
    # Also the real decoder path (refused clip), which must not touch disk either.
    client.app.state.transcriber = speech.Transcriber(make_settings())
    say(client, data=webm(32))
    assert writes == []
    # The system temp folder is shared with other programs, so a new file alone proves
    # nothing; none of the new files may hold the audio.
    for name in set(os.listdir(tmp)) - before:
        path = os.path.join(tmp, name)
        try:
            with real_open(path, "rb") as f:
                assert marker not in f.read(), name
        except (IsADirectoryError, PermissionError, FileNotFoundError):
            pass
    logged = capfd.readouterr().err  # the app logs JSON lines to stderr
    assert "AUDIO-MARKER" not in logged and transcript not in logged
    assert "maya-token" not in logged and "duration_s=" in logged


# --- failure stays contained ----------------------------------------------------------------


def test_recognition_failure_is_controlled_and_chat_still_works(make_client, horilla):
    horilla.get("/api/v1/leave/available-leave/").mock(
        return_value=httpx.Response(200, json=BALANCES)
    )
    client = make_client(FakeTranscriber(error=speech.TranscriptionUnavailable("down")))
    r = say(client)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "transcription_unavailable"
    chat = client.post("/v1/chat", json={"message": "What's my leave balance?"}, headers=auth())
    assert chat.status_code == 200 and "12 days" in chat.json()["reply"]


def test_model_that_cannot_load_gives_503_not_500(make_client):
    client = make_client()
    t = speech.Transcriber(make_settings(whisper_model="no-such-model-xyz"))
    client.app.state.transcriber = t
    with mock.patch("faster_whisper.WhisperModel", side_effect=RuntimeError("no model")):
        r = say(client)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "transcription_unavailable"


def test_voice_switched_off_gives_503(make_client):
    client = make_client(voice_enabled=False)
    r = say(client)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "transcription_unavailable"
