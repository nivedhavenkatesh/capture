"""Turn the timeline into structured feedback items with an AI CLI (Claude Code or Codex), or without one."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .pipeline import Shot

PROMPT = """You are turning a recorded website/UX review into a clear feedback document for a product/design team.

The reviewer talked out loud while clicking around. Below is a timeline that merges what they said
(transcribed, may have small errors) with screenshots taken at clicks, scroll stops, manual markers,
and at moments they were talking. Screenshot files are in this folder: open them with the Read tool
(look at every screenshot whose moment carries feedback; you can skip ones during pure navigation).
On click screenshots, a soft pink spot marks where they clicked.

TIMELINE
{timeline}

TASK
Split the review into distinct feedback items (one point per item; merge repeats of the same point).
Only include things the reviewer actually raised — do not invent issues, but do use the screenshots to
describe precisely what they were pointing at (the element, its text, where it sits on the page).
Ignore filler, navigation chatter and test-the-mic talk.

The reader should understand each point without the recording: describe the problem and the wanted change in full sentences, without padding.

Return ONLY a JSON object, no prose, in this shape:
{{
  "title": "specific title naming what was reviewed and the main theme of the feedback, max ~9 words. Not generic ('Feedback review', 'Homepage review'). Good: 'Pricing page: plan cards and checkout copy', 'Signup flow: unclear errors on the email step'",
  "items": [
    {{
      "title": "specific headline naming the element and the change, max ~8 words (e.g. 'Rename vague CTA button label', not 'Button issue')",
      "issue": "2-4 plain sentences: what's wrong today, why it matters to the reviewer, and what they want instead. Name the exact UI element (use the screenshot to be precise) and keep the reviewer's reasoning and any specifics they gave. Don't compress it into a slogan.",
      "page": "URL or page/screen name, if known",
      "quote": "the reviewer's own words for this point, cleaned up (remove ums, false starts, repeats); keep their voice, trim to the core 1-2 sentences",
      "time": 123.4,
      "images": ["S3"],
      "links": ["https://… (only links from COPIED LINK lines that belong to this point; omit or [] if none)"]
    }}
  ]
}}
Use 1 image per item (2 only if a before/after or two places matter). Use only screenshot ids from the timeline.
Order items as they happened.
COPIED LINK lines are URLs the reviewer copied while talking (often the page, file or reference they mean):
put each into "links" of the item it belongs to, copied exactly; don't invent links.
"""


def _fmt(t: float) -> str:
    t = max(0, int(round(t)))
    return f"{t // 60:02d}:{t % 60:02d}"


def build_timeline(segments: list[dict], shots: "list[Shot]", copies: list[dict] | None = None) -> str:
    rows: list[tuple[float, int, str]] = []
    for c in copies or []:
        rows.append((c["t"], 0, f"[{_fmt(c['t'])}] COPIED LINK: {c['url']}"))
    for seg in segments:
        rows.append((seg["start"], 1, f"[{_fmt(seg['start'])}] SAID: {seg['text']}"))
    last_page = None
    for s in shots:
        label = {"click": "click", "right_click": "right-click", "marker": "MARKER (reviewer flagged this moment)",
                 "scroll": "scroll stopped", "frame": "screen while talking"}[s.kind]
        page = s.url or s.title
        where = f" on {page}" if page and page != last_page else ""
        last_page = page or last_page
        rows.append((s.t, 0, f"[{_fmt(s.t)}] SCREENSHOT {s.id} ({label}{where}) file: {s.doc_path}"))
    rows.sort(key=lambda r: (r[0], r[1]))
    return "\n".join(r[2] for r in rows)


def _extract_json(text: str) -> dict:
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("No JSON object in the AI reply")
    return json.loads(text[start:end + 1])


def engine(preferred: str | None = None) -> str | None:
    """Which AI CLI writes the doc: FEEDBACK_AI / --ai if set, else Claude Code, else Codex."""
    choice = (preferred or os.environ.get("FEEDBACK_AI") or "").strip().lower()
    if choice:
        return choice if choice in ("claude", "codex") and shutil.which(choice) else None
    return next((c for c in ("claude", "codex") if shutil.which(c)), None)


def _finish(text: str, shots: "list[Shot]") -> dict:
    doc = _extract_json(text)
    valid = {s.id for s in shots}
    for item in doc.get("items", []):
        item["images"] = [i for i in item.get("images", []) if i in valid]
    return doc


def write(session: Path, info: dict, segments: list[dict], shots: "list[Shot]", model: str | None = None,
          copies: list[dict] | None = None, ai: str | None = None) -> dict:
    which = engine(ai)
    if which == "claude":
        return with_claude(session, info, segments, shots, model=model, copies=copies)
    if which == "codex":
        return with_codex(session, info, segments, shots, model=model, copies=copies)
    raise RuntimeError(f"no AI CLI found ({ai or os.environ.get('FEEDBACK_AI') or 'claude or codex'} not on PATH)")


def with_codex(session: Path, info: dict, segments: list[dict], shots: "list[Shot]", model: str | None = None,
               copies: list[dict] | None = None) -> dict:
    """Same prompt through the Codex CLI (`codex exec`): screenshots are attached as images, read-only sandbox."""
    codex = shutil.which("codex")
    if not codex:
        raise RuntimeError("`codex` CLI not found on PATH")
    attached = [s for s in shots if (session / s.doc_path).exists()]
    order = ", ".join(f"image {n} = {s.id}" for n, s in enumerate(attached, 1))
    prompt = PROMPT.format(timeline=build_timeline(segments, shots, copies)).replace(
        "Screenshot files are in this folder: open them with the Read tool\n(look at every screenshot whose moment carries feedback; you can skip ones during pure navigation).",
        f"The screenshots are attached as images, in this order: {order}.\nLook at every screenshot whose moment carries feedback.")
    (session / "prompt.txt").write_text(prompt)
    reply = session / "ai-reply.txt"
    reply.unlink(missing_ok=True)
    cmd = [codex, "exec", "--skip-git-repo-check", "--sandbox", "read-only", "-C", str(session)]
    for s in attached:
        cmd += ["--image", str(session / s.doc_path)]
    if model:
        cmd += ["--model", model]
    # A plain flag after the images so "-" isn't read as one more image; "-" = prompt on stdin.
    cmd += ["--output-last-message", str(reply), "-"]
    print("Writing feedback with Codex…", flush=True)
    proc = subprocess.run(cmd, input=prompt, cwd=session, capture_output=True, text=True, timeout=1200)
    if proc.returncode != 0:
        raise RuntimeError(f"codex exited {proc.returncode}: {proc.stderr.strip()[-500:] or proc.stdout[-500:]}")
    text = reply.read_text() if reply.exists() else proc.stdout
    return _finish(text, shots)


def with_claude(session: Path, info: dict, segments: list[dict], shots: "list[Shot]", model: str | None = None,
                copies: list[dict] | None = None) -> dict:
    claude = shutil.which("claude")
    if not claude:
        raise RuntimeError("`claude` CLI not found on PATH")
    prompt = PROMPT.format(timeline=build_timeline(segments, shots, copies))
    (session / "prompt.txt").write_text(prompt)
    cmd = [claude, "-p", "--output-format", "json", "--allowedTools", "Read", "--max-turns", "60"]
    if model:
        cmd += ["--model", model]
    print("Writing feedback with Claude…", flush=True)
    # Use the CLI's own login: drop variables inherited from a parent Claude Code session
    # (they point at that session's proxy and break auth).
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("CLAUDE") or k.startswith("ANTHROPIC_BASE") or k == "CLAUDECODE")}
    proc = subprocess.run(cmd, input=prompt, cwd=session, capture_output=True, text=True, timeout=1200, env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"claude exited {proc.returncode}: {proc.stderr.strip()[:500] or proc.stdout[:500]}")
    envelope = json.loads(proc.stdout)
    if envelope.get("is_error"):
        raise RuntimeError(f"claude error: {envelope.get('result')}")
    return _finish(envelope.get("result", ""), shots)


def without_ai(segments: list[dict], shots: "list[Shot]") -> dict:
    """One item per click/marker with whatever was said around it."""
    items = []
    anchors = [s for s in shots if s.kind in {"click", "right_click", "marker"}] or shots
    for s in anchors:
        said = " ".join(s.near_text).strip()
        if not said and s.kind != "marker":
            continue
        items.append({
            "title": (said.split(".")[0][:80] or "Marked moment"),
            "page": s.url or s.title or "",
            "quote": said, "issue": said, "time": s.t, "images": [s.id],
        })
    if not items and segments:
        items.append({"title": "Notes", "page": "", "quote": " ".join(x["text"] for x in segments),
                      "issue": " ".join(x["text"] for x in segments), "time": 0, "images": []})
    return {"title": "Feedback session", "items": items}
