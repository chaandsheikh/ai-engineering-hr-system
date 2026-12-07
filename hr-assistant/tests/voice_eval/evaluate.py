"""Transcription evaluation: word accuracy and intent accuracy per clip, per model.

    uv run --group eval python -m tests.voice_eval.generate_clips     # once
    uv run python -m tests.voice_eval.evaluate tiny.en base.en small.en

Uses the production Transcriber (same decode, VAD and settings as /v1/voice) and the production
intent rules, so "intent accuracy" means: the spoken clip gets the same intent as the typed text.

Pass rule, fixed before the first run (the smallest model that passes becomes the default):
  * intent accuracy 100 % on the clean and 10 dB noise clips,
  * mean word accuracy >= 90 % on the clean and 10 dB noise clips,
  * both no-speech clips (silence, noise only) give no transcript.
The 5 dB noise clips are reported but do not gate (very loud background)."""

import json
import os
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from app.core.config import DEFAULT_WHISPER_PROMPT
from app.services.intent_service import detect_intent
from app.services.speech import Transcriber

CLIPS = Path(__file__).parent / os.environ.get("VOICE_CLIPS", "clips")
REPORT = (
    Path(__file__).parents[2]
    / "docs"
    / "evidence"
    / os.environ.get("VOICE_REPORT", "voice_eval.md")
)
GATED = ("clean", "noise10")
PROMPT = "--no-prompt" not in sys.argv


def words(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9 ]", "", text.lower().replace("-", " ")).split()


def word_accuracy(ref: str, hyp: str) -> float:
    r, h = words(ref), words(hyp)
    if not r:
        return 1.0 if not h else 0.0
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return max(0.0, 1 - d[len(h)] / len(r))


def run(model: str) -> dict:
    settings = SimpleNamespace(
        whisper_model=model,
        whisper_compute_type="int8",
        whisper_cpu_threads=2,
        whisper_beam_size=1,
        whisper_initial_prompt=DEFAULT_WHISPER_PROMPT if PROMPT else "",
        whisper_download_root=None,
    )
    t = Transcriber(settings)
    started = time.perf_counter()
    t.load()
    load_s = time.perf_counter() - started
    rows = []
    for m in json.loads((CLIPS / "manifest.json").read_text(encoding="utf-8")):
        result = t._run((CLIPS / m["file"]).read_bytes(), 30)
        got_intent = detect_intent(result.text) if result.text else "no_speech"
        rows.append(
            {
                **m,
                "transcript": result.text,
                "word_acc": word_accuracy(m["text"], result.text),
                "intent_ok": got_intent == m["intent"],
                "got_intent": got_intent,
                "ms": result.decode_ms + result.transcribe_ms,
                "duration": result.duration_s,
            }
        )
    gated = [r for r in rows if r["condition"] in GATED]
    silent = [r for r in rows if r["intent"] == "no_speech"]
    summary = {
        "model": model,
        "load_s": load_s,
        "gated_intent": sum(r["intent_ok"] for r in gated) / len(gated),
        "gated_word": sum(r["word_acc"] for r in gated) / len(gated),
        "all_intent": sum(r["intent_ok"] for r in rows) / len(rows),
        "noise5_intent": _mean([r["intent_ok"] for r in rows if r["condition"] == "noise5"]),
        "noise5_word": _mean([r["word_acc"] for r in rows if r["condition"] == "noise5"]),
        "silent_ok": all(not r["transcript"] for r in silent),
        "mean_ms": _mean([r["ms"] for r in rows]),
        "rtf": sum(r["ms"] for r in rows) / 1000 / sum(r["duration"] for r in rows),
    }
    summary["passed"] = (
        summary["gated_intent"] == 1.0 and summary["gated_word"] >= 0.90 and summary["silent_ok"]
    )
    return {"summary": summary, "rows": rows}


def _mean(xs) -> float:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else 0.0


def report(results: list[dict]) -> str:
    out = ["# Voice transcription evaluation", ""]
    out.append(
        "Synthetic clips only (edge-tts neural voices, no real person's voice), "
        "WebM/Opus 32 kbit/s "
        "as Chrome records; noise is generated office-like noise mixed at the given SNR. "
        "CPU, int8, beam 1, VAD on, English, "
        + ("with" if PROMPT else "without")
        + " the domain initial prompt (WHISPER_INITIAL_PROMPT). "
        "Produced by `tests/voice_eval/evaluate.py`."
    )
    out += ["", "## Summary", ""]
    out.append(
        "| Model | Passed | Intent (clean+10 dB) | Word acc. (clean+10 dB) | Intent (5 dB) "
        "| Word acc. (5 dB) | No-speech clips | Mean ms/clip | Real-time factor | Load s |"
    )
    out.append("|---|---|---|---|---|---|---|---|---|---|")
    for res in results:
        s = res["summary"]
        out.append(
            f"| {s['model']} | {'yes' if s['passed'] else 'no'} | {s['gated_intent']:.0%} "
            f"| {s['gated_word']:.1%} | {s['noise5_intent']:.0%} | {s['noise5_word']:.1%} "
            f"| {'ok' if s['silent_ok'] else 'FAIL'} | {s['mean_ms']:.0f} | {s['rtf']:.2f} "
            f"| {s['load_s']:.1f} |"
        )
    for res in results:
        out += ["", f"## Per clip: {res['summary']['model']}", ""]
        out.append("| Clip | Voice | Condition | Word acc. | Intent | Transcript |")
        out.append("|---|---|---|---|---|---|")
        for r in res["rows"]:
            mark = "ok" if r["intent_ok"] else f"**{r['got_intent']}** (want {r['intent']})"
            out.append(
                f"| {r['file']} | {r['voice']} | {r['condition']} | {r['word_acc']:.0%} | {mark} "
                f"| {r['transcript'] or '(none)'} |"
            )
    return "\n".join(out) + "\n"


def main(models: list[str]) -> None:
    results = []
    for model in models:
        res = run(model)
        s = res["summary"]
        print(
            f"{model}: passed={s['passed']} intent={s['gated_intent']:.0%} "
            f"word={s['gated_word']:.1%} n5_intent={s['noise5_intent']:.0%} "
            f"silent_ok={s['silent_ok']} mean_ms={s['mean_ms']:.0f}"
        )
        results.append(res)
    REPORT.write_text(report(results), encoding="utf-8")
    print(f"report: {REPORT}")


if __name__ == "__main__":
    models = [a for a in sys.argv[1:] if not a.startswith("--")]
    main(models or ["tiny.en", "base.en", "small.en"])
