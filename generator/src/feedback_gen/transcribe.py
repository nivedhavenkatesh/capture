"""Local speech-to-text with mlx-whisper (runs on Apple Silicon, nothing leaves the Mac)."""

import json
import wave
from pathlib import Path

import numpy as np

MODEL = "mlx-community/whisper-large-v3-turbo"
# Invented text scores about -3.5 to -5.7; quiet real speech stays above -1. (Whisper's own
# hallucination_silence_threshold is not used: it also drops real speech next to a long pause.)
MIN_LOGPROB = -1.5


def load_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("Expected 16-bit PCM audio")
        frames = w.readframes(w.getnframes())
        rate = w.getframerate()
        channels = w.getnchannels()
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != 16000:
        # Simple linear resample; the app records at 16 kHz so this is a fallback.
        n = int(len(audio) * 16000 / rate)
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)
    return audio


def normalize(audio: np.ndarray) -> np.ndarray:
    """Boost quiet recordings (laptop mic at a distance) so Whisper hears speech, not noise."""
    loud = float(np.percentile(np.abs(audio), 99.5))
    if loud <= 0:
        return audio
    gain = min(20.0, 0.3 / loud)
    return np.clip(audio * gain, -1, 1).astype(np.float32) if gain > 1 else audio


def clean_segments(raw: list[dict], duration: float) -> list[dict]:
    """Drop Whisper's typical hallucinations: non-speech, past-the-end, and repeat loops."""
    out: list[dict] = []
    for s in raw:
        text = s["text"].strip()
        if not text or s["start"] >= duration:
            continue
        if s.get("no_speech_prob", 0) > 0.6 and s.get("avg_logprob", 0) < -0.7:
            continue
        if s.get("avg_logprob", 0) < MIN_LOGPROB:   # text invented over silence or noise
            continue
        if s.get("compression_ratio", 0) > 2.4:   # "the the the the…"
            continue
        if len(out) >= 2 and out[-1]["text"] == text and out[-2]["text"] == text:
            continue  # third+ identical line in a row
        out.append({"start": round(float(s["start"]), 2), "end": round(float(min(s["end"], duration)), 2), "text": text})
    # If most of what's left is one repeated line, it's a loop over noise, not speech.
    if out:
        top = max(sum(1 for o in out if o["text"] == t["text"]) for t in out)
        if len(out) >= 3 and top / len(out) > 0.6:
            return []
    return out


def transcribe(session: Path, force: bool = False) -> list[dict]:
    cache = session / "transcript.json"
    if cache.exists() and not force:
        return json.loads(cache.read_text())

    audio_path = session / "audio.wav"
    if not audio_path.exists() or audio_path.stat().st_size < 2000:
        segments: list[dict] = []
    else:
        import mlx_whisper

        audio = load_wav(audio_path)
        if float(np.abs(audio).max(initial=0)) < 0.003:
            segments = []  # silence: microphone muted or permission missing
        else:
            audio = normalize(audio)
            duration = len(audio) / 16000
            print(f"Transcribing {duration:.0f}s of audio with {MODEL}…", flush=True)
            result = mlx_whisper.transcribe(
                audio,
                path_or_hf_repo=MODEL,
                language="en",
                condition_on_previous_text=False,   # stops one bad guess snowballing
                word_timestamps=True,
                verbose=None,
            )
            segments = clean_segments(result.get("segments", []), duration)
    cache.write_text(json.dumps(segments, indent=2))
    return segments
