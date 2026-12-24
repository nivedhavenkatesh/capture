"""Session folder → transcript + screenshots → Claude write-up → "<doc title>.md" / "<doc title>.html"."""

import hashlib
import json
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import compose, render, share, sources
from .images import extract_frames, render_for_doc
from .transcribe import transcribe

SHOT_EVENTS = {"click", "right_click", "marker", "scroll"}


@dataclass
class Shot:
    id: str
    t: float                     # seconds on the audio/transcript clock
    kind: str                    # click | right_click | marker | scroll | frame
    src: Path
    px: float | None = None
    py: float | None = None
    app: str | None = None
    title: str | None = None
    url: str | None = None
    doc_path: str = ""           # relative path inside the session folder
    near_text: list[str] = field(default_factory=list)


def fmt_t(t: float) -> str:
    t = max(0, int(round(t)))
    return f"{t // 60:02d}:{t % 60:02d}"


SAY_SHOT = re.compile(r"\b(take|grab|get|capture)\s+(a\s+|the\s+)?screen\s?shot|\bscreen\s?shot\s+(this|that|here|now)\b", re.I)


def said_screenshot_times(segments: list[dict]) -> list[float]:
    """When you said "take a screenshot", even if the transcript splits the phrase over two segments."""
    text, spans, last_end = "", [], None
    for seg in segments:
        # A separator the pattern can't cross keeps words said far apart from joining up.
        text += "" if last_end is None else (" " if seg["start"] - last_end <= 2.0 else " | ")
        text += seg["text"].strip()
        spans.append((len(text), seg["end"]))
        last_end = seg["end"]
    times = [next(end for upto, end in spans if m.end() <= upto) for m in SAY_SHOT.finditer(text)]
    return sorted(set(times))


def _build_shots(session: Path, info: dict, events: list[dict], segments: list[dict]) -> list[Shot]:
    if info.get("screenshotMode") == "markers":
        return _marker_shots(session, info, events, segments)
    shots: list[Shot] = []
    for e in events:
        if e.get("type") not in SHOT_EVENTS or not e.get("screenshot"):
            continue
        src = session / e["screenshot"]
        if not src.exists():
            continue
        shots.append(Shot(id="", t=e["t"], kind=e["type"], src=src, px=e.get("px"), py=e.get("py"),
                          app=e.get("app"), title=e.get("windowTitle"), url=e.get("url")))

    # Fill gaps: anything said with no screenshot nearby gets a frame from the video.
    offset = float(info.get("videoOffsetSeconds", 0))
    wanted: list[float] = []
    for seg in segments:
        lo, hi = seg["start"] - 3, seg["end"] + 1
        if any(lo <= s.t <= hi for s in shots):
            continue
        mid = (seg["start"] + seg["end"]) / 2
        if any(abs(mid - w) < 6 for w in wanted):
            continue
        wanted.append(mid)
    frames = extract_frames(session / info.get("videoFile", "recording.mov"),
                            [w - offset for w in wanted], session / "frames")
    for vt, path in frames.items():
        t = vt + offset
        ctx = min((s for s in shots), key=lambda s: abs(s.t - t), default=None)
        shots.append(Shot(id="", t=t, kind="frame", src=path,
                          app=ctx.app if ctx else None, title=ctx.title if ctx else None, url=ctx.url if ctx else None))

    shots.sort(key=lambda s: s.t)
    for i, s in enumerate(shots, 1):
        s.id = f"S{i}"
        s.near_text = [seg["text"] for seg in segments if seg["start"] - 4 <= s.t <= seg["end"] + 4]
    return shots


def _marker_shots(session: Path, info: dict, events: list[dict], segments: list[dict]) -> list[Shot]:
    """Screenshots only where you asked: Marker presses, and moments you said "take a screenshot"."""
    shots: list[Shot] = []
    for e in events:
        if e.get("type") == "marker" and e.get("screenshot") and (session / e["screenshot"]).exists():
            shots.append(Shot(id="", t=e["t"], kind="marker", src=session / e["screenshot"], px=e.get("px"), py=e.get("py"),
                              app=e.get("app"), title=e.get("windowTitle"), url=e.get("url")))
    offset = float(info.get("videoOffsetSeconds", 0))
    said = [t for t in said_screenshot_times(segments) if not any(abs(t - s.t) < 3 for s in shots)]   # a Marker right then already covers it
    frames = extract_frames(session / info.get("videoFile", "recording.mov"), [t - offset for t in said], session / "frames")
    for vt, path in frames.items():
        t = vt + offset
        ctx = max((e for e in events if e.get("t", 0) <= t and (e.get("url") or e.get("app"))), key=lambda e: e["t"], default={})
        shots.append(Shot(id="", t=t, kind="frame", src=path, app=ctx.get("app"), title=ctx.get("windowTitle"), url=ctx.get("url")))
    shots.sort(key=lambda s: s.t)
    for i, s in enumerate(shots, 1):
        s.id = f"S{i}"
        s.near_text = [seg["text"] for seg in segments if seg["start"] - 4 <= s.t <= seg["end"] + 4]
    return shots


def doc_basename(title: str) -> str:
    """The doc's title as a safe file name (no slashes or colons, sensible length)."""
    name = re.sub(r"\s*[:/\\|]\s*", " - ", title or "")
    name = re.sub(r'[\x00-\x1f<>"?*]', "", name)
    name = re.sub(r"\s+", " ", name).strip(" .-")[:90].rstrip(" .-")
    return name or "Feedback"


def _write_docs(session: Path, title: str, files: dict[str, str]) -> Path:
    """Write the doc files named after the title; remove the ones a previous run wrote under another name."""
    name = doc_basename(title)
    record = session / "docfiles.json"
    old = json.loads(record.read_text()) if record.exists() else ["feedback.html", "feedback.md", "transcript.md"]
    written = []
    for suffix, content in files.items():
        path = session / f"{name}{suffix}"
        path.write_text(content)
        written.append(path.name)
    for stale in set(old) - set(written):
        (session / stale).unlink(missing_ok=True)
    record.write_text(json.dumps(written))
    return session / f"{name}.html"


def _apply_marks(session: Path, shots: list[Shot], doc: dict, crop_top: int, crop_bottom: int) -> None:
    """Extra pink spots added by hand in feedback.json ("marks": {"S19": [[x, y]]}, screenshot pixels)."""
    marks = doc.get("marks") or {}
    for s in shots:
        pts = marks.get(s.id)
        if not pts:
            continue
        clicks = [(s.px, s.py, "")] if s.px is not None and s.kind in {"click", "right_click", "marker"} else []
        clicks += [(float(x), float(y), "") for x, y in pts]
        render_for_doc(s.src, session / s.doc_path, clicks, crop_top=crop_top, crop_bottom=crop_bottom)


def _render_shots(session: Path, shots: list[Shot], crop_top: int = 0, crop_bottom: int = 0) -> None:
    img_dir = session / "images"
    if img_dir.exists():
        shutil.rmtree(img_dir)
    for s in shots:
        clicks = [(s.px, s.py, "")] if s.px is not None and s.kind in {"click", "right_click", "marker"} else None
        render_for_doc(s.src, img_dir / f"{s.id}.png", clicks, crop_top=crop_top, crop_bottom=crop_bottom)
        s.doc_path = f"images/{s.id}.png"


def run(session: Path, use_ai: bool = True, retranscribe: bool = False, model: str | None = None,
        from_json: bool = False, refresh_share: bool = True, ai: str | None = None) -> None:
    started = time.time()
    info = json.loads((session / "session.json").read_text())
    events = json.loads((session / "events.json").read_text()) if (session / "events.json").exists() else []

    segments = transcribe(session, force=retranscribe)
    print(f"Transcript: {len(segments)} segments", flush=True)

    shots = _build_shots(session, info, events, segments)
    crop_top = round(float(info.get("menuBarHeightPoints", 0)) * float(info.get("scale", 2)))
    crop_bottom = round(float(info.get("cropBottomPoints", 0)) * float(info.get("scale", 2)))
    _render_shots(session, shots, crop_top, crop_bottom)
    print(f"Screenshots: {len(shots)}", flush=True)

    doc, notice = None, None
    if from_json:
        doc = json.loads((session / "feedback.json").read_text())
    elif use_ai and (segments or shots):
        try:
            doc = compose.write(session, info, segments, shots, model=model, ai=ai,
                                     copies=[{"t": e["t"], "url": e["url"]} for e in events if e.get("type") == "copy" and e.get("url")])
        except Exception as e:  # noqa: BLE001 — never lose a session because the AI step failed
            print(f"AI write-up failed, falling back to a simpler doc: {e}", flush=True)
            notice = compose.failure_notice(e)
    if doc is None:
        doc = compose.without_ai(segments, shots)
        if notice:
            doc["notice"] = notice

    _apply_marks(session, shots, doc, crop_top, crop_bottom)

    recorded = datetime.fromisoformat(info["startedAt"].replace("Z", "+00:00")).astimezone()
    duration = float(info.get("durationSeconds", 0))
    title = doc.get("title", "Feedback")
    srcs = sources.collect(session, events, float(info.get("durationSeconds", 0)) + float(info.get("videoOffsetSeconds", 0)))
    steps = sources.for_steps(doc.get("items", []), {s.id: s for s in shots}, events, srcs)
    editable = not ((session / "locked").exists() or (session / "share.json").exists())   # editable until shared
    rev = hashlib.sha1(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:12]
    files = {
        ".html": render.html_doc(doc, shots, segments, recorded, duration, base=session, sources=srcs, steps=steps,
                                 editable=editable, rev=rev),
        ".md": render.markdown_doc(doc, shots, segments, recorded, duration, sources=srcs, steps=steps),
    }
    if segments:
        files[" - transcript.md"] = render.transcript_markdown(segments, f"{title} — transcript")
    html_path = _write_docs(session, title, files)
    (session / "feedback.json").write_text(json.dumps(doc, indent=2))

    if refresh_share:
        share.refresh_if_shared(session)

    # Drop the full-size intermediate frames; the doc uses images/.
    shutil.rmtree(session / "frames", ignore_errors=True)
    print(f"Wrote {html_path} in {time.time() - started:.0f}s", flush=True)
