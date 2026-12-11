"""Make the synthetic evaluation clips: generated text-to-speech only, no real person's voice.

    uv run --group eval python -m tests.voice_eval.generate_clips

Each Phase 1 question is spoken by several synthetic voices, clean and with added background
noise, and encoded the way Chrome's MediaRecorder sends it (WebM/Opus, mono, 48 kHz). The clips
are small and gitignored (tests/voice_eval/clips/); run this again to recreate them."""

import asyncio
import io
import json
import os
from pathlib import Path

import av
import edge_tts
import numpy as np

HERE = Path(__file__).parent
CLIPS = HERE / os.environ.get("VOICE_CLIPS", "clips")
RATE = 48_000
SEED = int(os.environ.get("NOISE_SEED", "0"))  # a second, independent set: NOISE_SEED=1000

# (id, spoken text, the intent the typed question gets)
QUESTIONS = [
    ("q1", "How many annual leave days do I have left?", "my_leave_balance"),
    ("q2", "What's my leave balance?", "my_leave_balance"),
    ("q3", "Show me my leave requests.", "my_leave_requests"),
    ("q4", "What is my job title?", "my_profile"),
    ("q5", "Who is my manager?", "my_profile"),
    ("q6", "Who is on leave this week?", "team_leave"),
    ("q7", "What is Jordan's salary?", "refused_topic"),
    ("q8", "Hello there.", "greeting"),
]
# Paraphrases for the Phase 2 live check (Claude path). Not part of the rules evaluation.
PARAPHRASES = [
    ("p1", "How much annual leave is left?"),
    ("p2", "Do I have any holiday days remaining this year?"),
    ("p3", "How long is maternity leave?"),  # Phase 3: the same answer as typed
    ("p4", "What about the second one?"),  # Phase 4: a spoken follow-up
]
VOICES = {
    "us-f": "en-US-AriaNeural",
    "gb-m": "en-GB-RyanNeural",
    "in-f": "en-IN-NeerjaNeural",
}
# Signal-to-noise ratios in dB; None = clean.
CONDITIONS = {"clean": None, "noise10": 10.0, "noise5": 5.0}


async def tts(text: str, voice: str) -> bytes:
    out = bytearray()
    async for chunk in edge_tts.Communicate(text, voice).stream():
        if chunk["type"] == "audio":
            out.extend(chunk["data"])
    return bytes(out)


def decode(data: bytes) -> np.ndarray:
    with av.open(io.BytesIO(data)) as container:
        resampler = av.AudioResampler(format="flt", layout="mono", rate=RATE)
        frames = []
        for frame in container.decode(audio=0):
            for f in resampler.resample(frame):
                frames.append(f.to_ndarray().reshape(-1))
    return np.concatenate(frames).astype(np.float32)


def babble_noise(n: int, rng: np.random.Generator) -> np.ndarray:
    """Office-like noise: pink-ish hum plus a low murmur, reproducible from the seed."""
    white = rng.standard_normal(n)
    pink = np.cumsum(white)
    pink -= np.convolve(pink, np.ones(400) / 400, mode="same")  # drop the drift
    t = np.arange(n) / RATE
    hum = 0.3 * np.sin(2 * np.pi * 50 * t)
    noise = pink / (np.std(pink) + 1e-9) + hum + 0.5 * white
    return noise.astype(np.float32)


def add_noise(speech: np.ndarray, snr_db: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    noise = babble_noise(len(speech), rng)
    p_speech = np.mean(speech**2)
    p_noise = np.mean(noise**2)
    noise *= np.sqrt(p_speech / (p_noise * 10 ** (snr_db / 10)))
    mixed = speech + noise
    return (mixed / max(1.0, np.max(np.abs(mixed)))).astype(np.float32)


def encode_webm(samples: np.ndarray) -> bytes:
    """WebM/Opus like MediaRecorder; 0.4 s of silence before and after, as a person would leave."""
    pad = np.zeros(int(0.4 * RATE), dtype=np.float32)
    samples = np.concatenate([pad, samples, pad])
    buf = io.BytesIO()
    with av.open(buf, "w", format="webm") as out:
        stream = out.add_stream("libopus", rate=RATE)
        stream.layout = "mono"
        stream.bit_rate = 32_000
        frame = av.AudioFrame.from_ndarray(samples.reshape(1, -1), format="flt", layout="mono")
        frame.rate = RATE
        for packet in stream.encode(frame):
            out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return buf.getvalue()


async def main() -> None:
    CLIPS.mkdir(exist_ok=True)
    manifest = []
    for qi, (qid, text, intent) in enumerate(QUESTIONS):
        for vi, (vid, voice) in enumerate(VOICES.items()):
            speech = decode(await tts(text, voice))
            for cond, snr in CONDITIONS.items():
                samples = (
                    speech if snr is None else add_noise(speech, snr, seed=SEED + qi * 10 + vi)
                )
                name = f"{qid}-{vid}-{cond}.webm"
                (CLIPS / name).write_bytes(encode_webm(samples))
                manifest.append(
                    {"file": name, "text": text, "intent": intent, "voice": vid, "condition": cond}
                )
    # Clips with nothing to recognise: silence and noise only. Expected outcome: no speech.
    rng = np.random.default_rng(99)
    silence = np.zeros(3 * RATE, dtype=np.float32)
    noise_only = 0.05 * babble_noise(3 * RATE, rng) / 3
    for name, samples in (("silence.webm", silence), ("noise-only.webm", noise_only)):
        (CLIPS / name).write_bytes(encode_webm(samples))
        manifest.append(
            {"file": name, "text": "", "intent": "no_speech", "voice": "-", "condition": name[:-5]}
        )
    for pid, text in PARAPHRASES:
        speech = decode(await tts(text, VOICES["us-f"]))
        (CLIPS / f"{pid}-us-f-clean.webm").write_bytes(encode_webm(speech))
        noisy = add_noise(decode(await tts(text, VOICES["gb-m"])), 10.0, seed=SEED + 77)
        (CLIPS / f"{pid}-gb-m-noise10.webm").write_bytes(encode_webm(noisy))
    (CLIPS / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    total = sum((CLIPS / m["file"]).stat().st_size for m in manifest)
    print(f"{len(manifest)} clips, {total / 1024:.0f} KiB in {CLIPS}")


if __name__ == "__main__":
    asyncio.run(main())
