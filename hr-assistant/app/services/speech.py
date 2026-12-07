"""Speech to text, locally, with faster-whisper on the CPU.

Audio lives only in memory for the length of one request: it is checked, decoded from a
BytesIO, transcribed and dropped. It is never written to disk, stored or logged, and it never
leaves this process. The transcript is then handled exactly like a typed question."""

import asyncio
import io
import logging
import threading
import time
from dataclasses import dataclass

from app.core.config import Settings

logger = logging.getLogger(__name__)
# faster-whisper logs at INFO; keep only warnings so nothing about a clip's content is logged.
logging.getLogger("faster_whisper").setLevel(logging.WARNING)

SAMPLE_RATE = 16_000

# What browsers' MediaRecorder actually produces: Chrome, Edge and Firefox record WebM/Opus
# (Firefox can also give Ogg/Opus), Safari records MP4/AAC. Checked by type AND magic bytes.
ALLOWED_TYPES = {
    "audio/webm": "webm",
    "video/webm": "webm",  # some Chromium builds label audio-only recordings like this
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/x-m4a": "mp4",
}


class SpeechError(Exception):
    """A voice request that cannot be answered. `code` is stable and safe to show."""

    status = 400
    code = "speech_error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class TooLarge(SpeechError):
    status, code = 413, "too_large"


class TooLong(SpeechError):
    status, code = 413, "too_long"


class UnsupportedFormat(SpeechError):
    status, code = 415, "unsupported_format"


class TranscriptionUnavailable(SpeechError):
    status, code = 503, "transcription_unavailable"


def container_of(content_type: str | None) -> str:
    """'audio/webm;codecs=opus' -> 'webm'. Anything not on the allowlist is refused."""
    base = (content_type or "").split(";", 1)[0].strip().lower()
    kind = ALLOWED_TYPES.get(base)
    if kind is None:
        raise UnsupportedFormat("Please record with the microphone button (WebM, Ogg or MP4).")
    return kind


def check_magic(kind: str, data: bytes) -> None:
    ok = {
        "webm": data[:4] == b"\x1a\x45\xdf\xa3",  # EBML header
        "ogg": data[:4] == b"OggS",
        "mp4": data[4:8] == b"ftyp",
    }[kind]
    if not ok:
        raise UnsupportedFormat("That recording is not in the format it claims to be.")


@dataclass(frozen=True)
class Transcript:
    text: str
    duration_s: float
    decode_ms: int
    transcribe_ms: int


class Transcriber:
    """One faster-whisper model per process, loaded lazily so a missing or broken install
    only disables voice; typed chat never imports it."""

    def __init__(self, settings: Settings):
        self.model_name = settings.whisper_model
        self._settings = settings
        self._model = None
        self._load_lock = threading.Lock()
        self._loading = False
        self._failed = False
        self._failed_at = 0.0
        # CPU transcription is heavy: one clip at a time per process.
        self._busy = asyncio.Semaphore(1)

    @property
    def ready(self) -> bool:
        return self._model is not None

    def load(self) -> None:
        """Blocking. Called once in a worker thread at start-up (warm-up) or on first use."""
        with self._load_lock:
            if self._model is not None:
                return
            self._loading = True
            started = time.perf_counter()
            try:
                from faster_whisper import WhisperModel

                self._model = WhisperModel(
                    self.model_name,
                    device="cpu",
                    compute_type=self._settings.whisper_compute_type,
                    cpu_threads=self._settings.whisper_cpu_threads,
                    download_root=self._settings.whisper_download_root,
                )
                self._failed = False
                logger.info(
                    "speech model loaded model=%s load_ms=%d",
                    self.model_name,
                    (time.perf_counter() - started) * 1000,
                )
            except Exception as exc:  # any install, download or load failure disables voice only
                self._failed = True
                self._failed_at = time.monotonic()
                logger.warning(
                    "speech model unavailable model=%s error=%s",
                    self.model_name,
                    type(exc).__name__,
                )
            finally:
                self._loading = False

    @staticmethod
    def _decode(data: bytes, max_seconds: float):
        """Decode from memory to 16 kHz mono float32. Stops as soon as the clip runs past the
        limit, so a long or crafted file cannot make us decode minutes of audio."""
        import av
        import numpy as np

        limit = int((max_seconds + 0.5) * SAMPLE_RATE)
        chunks, total = [], 0
        try:
            with av.open(io.BytesIO(data), mode="r") as container:
                resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
                for frame in container.decode(audio=0):
                    for out in resampler.resample(frame):
                        samples = out.to_ndarray().reshape(-1)
                        chunks.append(samples)
                        total += len(samples)
                    if total > limit:
                        raise TooLong(f"Please keep it under {max_seconds:g} seconds.")
                for out in resampler.resample(None):
                    chunks.append(out.to_ndarray().reshape(-1))
        except SpeechError:
            raise
        except Exception:
            raise UnsupportedFormat("That recording could not be read. Please try again.") from None
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(chunks).astype(np.float32)

    def _run(self, data: bytes, max_seconds: float) -> Transcript:
        """Blocking: decode, check the length, transcribe. Runs in a worker thread."""
        t0 = time.perf_counter()
        audio = self._decode(data, max_seconds)
        duration = len(audio) / SAMPLE_RATE
        t1 = time.perf_counter()
        if duration > max_seconds + 0.5:
            raise TooLong(f"Please keep it under {max_seconds:g} seconds.")
        if self._model is None:
            self.load()
        if self._model is None:
            raise TranscriptionUnavailable(UNAVAILABLE)
        # English only, VAD on: silence and noise then give no text instead of invented words.
        segments, _info = self._model.transcribe(
            audio,
            language="en",
            beam_size=self._settings.whisper_beam_size,
            vad_filter=True,
            condition_on_previous_text=False,
            # Domain words only (no answers, no names): helps "leave" over "lead" in noise.
            initial_prompt=self._settings.whisper_initial_prompt or None,
        )
        # `segments` is lazy: consume it here, in the worker thread.
        parts = [s.text.strip() for s in segments if s.no_speech_prob < 0.8]
        text = " ".join(p for p in parts if p).strip()
        t2 = time.perf_counter()
        return Transcript(text, duration, int((t1 - t0) * 1000), int((t2 - t1) * 1000))

    async def transcribe(self, data: bytes, max_seconds: float, timeout: float) -> Transcript:
        # After a failed load, try again at most once a minute (e.g. the download came back).
        if self._failed and time.monotonic() - self._failed_at < 60:
            raise TranscriptionUnavailable(UNAVAILABLE)
        if self._loading:
            raise TranscriptionUnavailable("Voice is still starting. Please try again in a minute.")
        try:
            async with self._busy:
                return await asyncio.wait_for(
                    asyncio.to_thread(self._run, data, max_seconds), timeout
                )
        except TimeoutError:
            raise TranscriptionUnavailable("Speech recognition took too long.") from None


UNAVAILABLE = "Voice input is not available right now. Please type your question."
