"""Build a fake FeedbackCapture session (TTS narration + screenshots + video) to test the generator.

usage: uv run --project generator python scripts/make_test_session.py <raw_dir_with_s1_s2.png> <out_session_dir>
"""

import json
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import av
import numpy as np
from PIL import Image

RATE = 16000
SCALE = 2.0
NARRATION = [  # (start seconds, text)
    (1.0, "Okay, reviewing the homepage."),
    (3.5, "Right under the main navigation there's a faded duplicate of the nav links, like a ghost menu. "
          "That looks like a bug. It should be removed."),
    (12.0, "The cookie banner covers the hero illustration and it stays open the whole time I scroll. "
           "Make it smaller, maybe a slim bar at the bottom."),
    (22.0, "Scrolling down to the product section."),
    (25.0, "This card is cut off on the left side. You can't read the title, it just says anaging project. "
           "The container needs to be wider, or the card should be centered."),
    (34.0, "I do like the Get a Demo button. It's clear, keep that."),
]
EVENTS = [  # (t, type, x_pt, y_pt, shot)
    (5.0, "click", 424, 86, "s1"),
    (13.5, "click", 1239, 633, "s1"),
    (23.5, "scroll", None, None, "s2"),
    (27.0, "marker", 200, 212, "s2"),
    (35.0, "click", 1088, 24, "s2"),
]
SWITCH_AT = 23.0  # video shows s1 before, s2 after


def tts(text: str, tmp: Path) -> np.ndarray:
    aiff, wav_path = tmp / "u.aiff", tmp / "u.wav"
    subprocess.run(["say", "-o", str(aiff), text], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", str(aiff), str(wav_path)], check=True)
    with wave.open(str(wav_path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def main() -> None:
    raw, out = Path(sys.argv[1]), Path(sys.argv[2])
    if out.exists():
        shutil.rmtree(out)
    (out / "shots").mkdir(parents=True)
    duration = 40.0

    with tempfile.TemporaryDirectory() as td:
        audio = np.zeros(int(duration * RATE), dtype=np.int16)
        cursor = 0
        for start, text in NARRATION:
            clip = tts(text, Path(td))
            i = max(int(start * RATE), cursor)
            audio[i:i + len(clip)] = clip[: len(audio) - i]
            cursor = i + len(clip) + RATE // 2
    with wave.open(str(out / "audio.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(audio.tobytes())

    imgs = {k: Image.open(raw / f"{k}.png").convert("RGB") for k in ("s1", "s2")}
    width, height = imgs["s1"].size
    with av.open(str(out / "recording.mov"), "w") as c:
        st = c.add_stream("h264", rate=2)
        st.width, st.height, st.pix_fmt = width, height, "yuv420p"
        for n in range(int(duration * 2)):
            img = imgs["s1" if n / 2 < SWITCH_AT else "s2"]
            for pkt in st.encode(av.VideoFrame.from_image(img)):
                c.mux(pkt)
        for pkt in st.encode():
            c.mux(pkt)

    events = []
    for i, (t, kind, x, y, shot) in enumerate(EVENTS, 1):
        name = f"shots/{kind}_{i:03d}.png"
        imgs[shot].save(out / name)
        e = {"t": t, "type": kind, "screenshot": name, "app": "Arc",
             "windowTitle": "Example site", "url": "https://example.com/"}
        if x is not None:
            e.update(x=x, y=y, px=x * SCALE, py=y * SCALE)
        events.append(e)
    (out / "events.json").write_text(json.dumps(events, indent=2))
    (out / "session.json").write_text(json.dumps({
        "startedAt": "2026-11-07T10:00:00Z", "durationSeconds": duration,
        "displayWidthPoints": width / SCALE, "displayHeightPoints": height / SCALE, "scale": SCALE,
        "videoFile": "recording.mov", "audioFile": "audio.wav", "videoOffsetSeconds": 0.0,
    }, indent=2))
    print(f"Test session written to {out}")


if __name__ == "__main__":
    main()
