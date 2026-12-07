"""POST /v1/voice: one short recorded question. Same secret and same verified identity as
/v1/chat; the transcript then goes through the very same answer function."""

import logging
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.api.routes.chat import answer_and_save
from app.core.config import Settings, get_settings
from app.core.identity import CurrentUserDep
from app.db.session import SessionDep
from app.schemas.chat import VoiceResponse
from app.services import speech

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["voice"])

NO_SPEECH_REPLY = "Sorry, I didn't catch that. Please try again, or type your question."

# The app-wide 16 KiB cap is far too small for audio; this route alone allows a clip (the exact
# limit is checked again below from settings). 10 MB is the hard ceiling settings allow.
ROUTE_MAX_BODY = 10_000_000


def _speech_error(exc: speech.SpeechError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status, content={"detail": {"code": exc.code, "message": exc.message}}
    )


@router.post("/voice", max_body_size=ROUTE_MAX_BODY, response_model=VoiceResponse)
async def voice(
    request: Request,
    user: CurrentUserDep,
    session: SessionDep,
    settings: Annotated[Settings, Depends(get_settings)],
):
    started = time.perf_counter()
    transcriber: speech.Transcriber | None = getattr(request.app.state, "transcriber", None)
    try:
        if not settings.voice_enabled or transcriber is None:
            raise speech.TranscriptionUnavailable(speech.UNAVAILABLE)
        kind = speech.container_of(request.headers.get("content-type"))
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > settings.voice_max_bytes:
            raise speech.TooLarge("That recording is too large. Please keep it short.")
        data = await request.body()
        if len(data) > settings.voice_max_bytes:
            raise speech.TooLarge("That recording is too large. Please keep it short.")
        if not data:
            raise speech.UnsupportedFormat("The recording was empty. Please try again.")
        speech.check_magic(kind, data)
        result = await transcriber.transcribe(
            data, settings.voice_max_seconds, settings.voice_timeout_seconds
        )
    except speech.SpeechError as exc:
        logger.info(
            "voice rejected code=%s model=%s total_ms=%d",
            exc.code,
            settings.whisper_model,
            (time.perf_counter() - started) * 1000,
        )
        return _speech_error(exc)
    finally:
        data = None  # drop the audio as soon as it is transcribed (or refused)

    if not result.text:
        logger.info(
            "voice outcome=no_speech duration_s=%.1f decode_ms=%d transcribe_ms=%d model=%s",
            result.duration_s,
            result.decode_ms,
            result.transcribe_ms,
            settings.whisper_model,
        )
        return VoiceResponse(
            outcome="no_speech",
            transcript="",
            reply=NO_SPEECH_REPLY,
            intent="no_speech",
            conversation_id=None,
            history_saved=False,
        )

    chat = await answer_and_save(request, user, session, result.text[:2000], "voice")
    logger.info(
        "voice outcome=answered duration_s=%.1f decode_ms=%d transcribe_ms=%d total_ms=%d "
        "model=%s intent=%s",
        result.duration_s,
        result.decode_ms,
        result.transcribe_ms,
        (time.perf_counter() - started) * 1000,
        settings.whisper_model,
        chat.intent,
    )
    return VoiceResponse(outcome="answered", transcript=result.text, **chat.model_dump())
