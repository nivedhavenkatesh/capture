"""Turn the timeline into structured feedback items, with Claude (via the `claude` CLI) or without."""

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
        raise ValueError("No JSON object in Claude's reply")
    return json.loads(text[start:end + 1])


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
    doc = _extract_json(envelope.get("result", ""))
    valid = {s.id for s in shots}
    for item in doc.get("items", []):
        item["images"] = [i for i in item.get("images", []) if i in valid]
    return doc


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
