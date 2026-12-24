"""Write the feedback doc as Markdown (primary) and a docs-style HTML page (sidebar nav, embedded images)."""

import base64
import html
import json
import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .pipeline import Shot


def _fmt(t: float) -> str:
    t = max(0, int(round(float(t or 0))))
    return f"{t // 60:02d}:{t % 60:02d}"


def _page_link(page: str) -> str:
    if not page:
        return ""
    if page.startswith("http"):
        url, _, rest = page.partition(" ")  # e.g. "https://x.com/ (product section)"
        short = url.split("://", 1)[1].rstrip("/")
        return f"[{short}]({url})" + (f" {rest}" if rest else "")
    return page


def transcript_paragraphs(segments: list[dict]) -> list[tuple[float, str]]:
    """Join Whisper's fragments into readable paragraphs: break on pauses or every few sentences."""
    paras: list[tuple[float, str]] = []
    start, buf, last_end = None, [], None
    for s in segments:
        pause = last_end is not None and s["start"] - last_end > 2.0
        if buf and (pause or sum(len(b) for b in buf) > 450):
            paras.append((start, " ".join(buf)))
            buf = []
        if not buf:
            start = s["start"]
        buf.append(s["text"].strip())
        last_end = s["end"]
    if buf:
        paras.append((start, " ".join(buf)))
    return paras


def transcript_markdown(segments: list[dict], title: str = "Transcript") -> str:
    out = [f"# {title}", ""]
    for t, text in transcript_paragraphs(segments):
        out += [f"**[{_fmt(t)}]** {text}", ""]
    return "\n".join(out)


def _pages(shots: "list[Shot]") -> list[str]:
    pages: list[str] = []
    for s in shots:
        if s.url and s.url not in pages:
            pages.append(s.url)
    return pages


def _length(seconds: float) -> str:
    """Recording length in words, so it can't be mistaken for a time of day: '45 sec', '2 min 5 sec'."""
    t = max(0, int(round(seconds)))
    m, sec = divmod(t, 60)
    if not m:
        return f"{sec} sec"
    return f"{m} min" + (f" {sec} sec" if sec else "")


def _read_minutes(doc: dict) -> int:
    """Rough reading time for the feedback (not the transcript): ~200 words/min plus ~10 s per screenshot."""
    words = len((doc.get("title") or "").split())
    shots = 0
    for it in doc.get("items", []):
        words += sum(len((it.get(k) or "").split()) for k in ("title", "issue"))
        shots += len(it.get("images", []))
    return max(1, round((words / 200 * 60 + shots * 10) / 60))


def _meta_parts(doc: dict, recorded: datetime, duration: float) -> list[tuple[str, str]]:
    n = len(doc.get("items", []))
    return [("calendar", f"Recorded {recorded:%a %d %b %Y} at {recorded:%H:%M}"),
            ("mic", f"{_length(duration)} recording"),
            ("list", f"{n} item{'s' if n != 1 else ''}"),
            ("book", f"{_read_minutes(doc)} min read")]


def _meta_line(doc: dict, recorded: datetime, duration: float) -> str:
    return " · ".join(text for _, text in _meta_parts(doc, recorded, duration))


def _items_md(doc: dict, shots: "list[Shot]", markers: bool = False, steps: list | None = None) -> list[str]:
    by_id = {s.id: s for s in shots}
    out: list[str] = []
    for n, it in enumerate(doc.get("items", []), 1):
        step = (steps or [None] * n)[n - 1] if steps and n <= len(steps) else None
        out += [f'<a id="item-{n}"></a>', "", f"## {n}. {it.get('title', '')}", ""]
        if it.get("issue"):
            out += [it["issue"], ""]
        out += [f"`{_fmt(it.get('time', 0))}`" + (f" · Source: [{step['title']}]({step['url']})" if step else ""), ""]
        for img in it.get("images", []):
            s = by_id.get(img)
            if s:
                out += [f"![{it.get('title', '')}]({s.doc_path})", ""]
        links = [u for u in it.get("links") or [] if isinstance(u, str) and u.startswith("http")]
        if links:
            out += ["Links: " + " · ".join(f"<{u}>" for u in links), ""]
        if markers:
            out += [f"<!--comments:item-{n}-->", ""]
    return out


def _sources_or_pages(shots: "list[Shot]", sources: list[dict] | None) -> list[dict]:
    """Sources from the recorder (see sources.py); older sessions fall back to the clicked pages' URLs."""
    if sources is not None:
        return sources
    out = []
    for p in _pages(shots):
        url = p.partition(" ")[0] if p.startswith("http") else None
        where = url.split("://", 1)[1].split("/", 1)[0].removeprefix("www.") if url else p
        out.append({"title": where, "url": url, "where": where, "icon": None})
    return out


def _sources_md(sources: list[dict]) -> str:
    def one(s):
        label = s["title"].replace("[", "(").replace("]", ")")
        return f"[{label}]({s['url']}) ({s['where']})" if s.get("url") else f"{label} ({s['where']})"
    return "*Sources:* " + " · ".join(one(s) for s in sources)


def _split_sources(shots, sources, steps):
    """Sources shown on a step aren't repeated at the top."""
    srcs = _sources_or_pages(shots, sources)
    on_steps = {s["url"] for s in steps or [] if s}
    return [s for s in srcs if not s.get("url") or s["url"] not in on_steps]


def feedback_markdown(doc: dict, shots: "list[Shot]", recorded: datetime, duration: float,
                      markers: bool = False, sources: list[dict] | None = None, steps: list | None = None) -> str:
    """The doc without the transcript (what the HTML's Copy / Download buttons export)."""
    items = doc.get("items", [])
    out = [f"# {doc.get('title') or 'Feedback'}", "", f"*{_meta_line(doc, recorded, duration)}*", ""]
    if doc.get("notice"):
        out += [f"> **{doc['notice']}**", ""]
    srcs = _split_sources(shots, sources, steps)
    if srcs:
        out += [_sources_md(srcs), ""]
    if markers:
        out += ["<!--comments:doc-->", ""]
    if items:
        out += [f"{n}. [{it.get('title', '')}](#item-{n})" for n, it in enumerate(items, 1)] + [""]
    out += _items_md(doc, shots, markers, steps)
    if markers:
        out += ["<!--comments:transcript-->", ""]
    return "\n".join(out)


def markdown_doc(doc: dict, shots: "list[Shot]", segments: list[dict], recorded: datetime, duration: float,
                 sources: list[dict] | None = None, steps: list | None = None) -> str:
    out = [feedback_markdown(doc, shots, recorded, duration, sources=sources, steps=steps)]
    if segments:
        out += ["## Transcript", ""]
        for t, text in transcript_paragraphs(segments):
            out += [f"**[{_fmt(t)}]** {text}", ""]
    return "\n".join(out)


FONTS = ("<link rel='preconnect' href='https://fonts.googleapis.com'>"
         "<link rel='preconnect' href='https://fonts.gstatic.com' crossorigin>"
         "<link href='https://fonts.googleapis.com/css2?family=Host+Grotesk:wght@400;500;600;700&display=swap' rel='stylesheet'>")

CSS = """
:root { --fg:#111113; --fg2:#3f3f46; --muted:#7c7c86; --line:#e8e8ec; --bg:#fff; --chip:#f3f3f5;
        --blue:#2563eb; --blue-ink:#1d4ed8; --rail:#dbe5fb;
        --frame:rgba(37,99,235,.07); --frame-line:rgba(37,99,235,.12); --act-label:var(--blue);
        --link:var(--blue); --c:var(--blue); --c-bg:#f5f7fe; --c-line:#d3ddf7; --hl:rgba(37,99,235,.07); }
@media (prefers-color-scheme: dark) { :root { --fg:#f2f2f4; --fg2:#c9c9cf; --muted:#8c8c96; --line:#29292e; --bg:#141416;
        --chip:#232328; --blue:#7c9bf2; --blue-ink:#9db4f6; --rail:#2a3350;
        --frame:rgba(124,155,242,.09); --frame-line:rgba(124,155,242,.16); --act-label:var(--blue);
        --link:var(--blue); --c:var(--blue); --c-bg:#1a1f30; --c-line:#2f3b63; --hl:rgba(124,155,242,.12); } }
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body { margin: 0; font: 15.5px/1.6 "Host Grotesk", Inter, -apple-system, "Helvetica Neue", sans-serif;
       color: var(--fg); background: var(--bg); -webkit-font-smoothing: antialiased; }
a { color: var(--link); text-decoration: none; }

/* Layout: wide article, "On this page" outline on the right (like most docs sites) */
.wrap { display: grid; grid-template-columns: minmax(0, 1fr) 220px; gap: 56px; max-width: 1180px;
        margin: 0 auto; padding: 84px 40px 120px; }
.toc { position: sticky; top: 84px; align-self: start; max-height: calc(100vh - 108px); overflow-y: auto; }
.toc .lbl { font-size: 12px; font-weight: 600; color: var(--fg); margin: 0 0 10px; }
.toc ul { list-style: none; margin: 0; padding: 0; border-left: 1px solid var(--rail); }
.toc a { display: flex; gap: 6px; align-items: baseline; margin-left: -1px; padding: 4px 0 4px 14px;
         border-left: 1px solid transparent; font-size: 13px; line-height: 1.4; color: var(--fg); }
.toc a.sub { padding-left: 26px; color: var(--muted); }
.toc a:hover { color: var(--blue); border-left-color: var(--blue); }
.toc a.active { color: var(--blue); font-weight: 500; border-left: 2px solid var(--blue); padding-left: 13px; }
.toc a.sub.active { padding-left: 25px; }
.toc .cc { margin-left: auto; font-size: 11px; color: var(--c); font-weight: 600; }

header.top { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 12px 16px; }
header.top .t { flex: 1 1 440px; min-width: 0; }
h1 { font-size: 30px; font-weight: 600; letter-spacing: -.02em; line-height: 1.15; margin: 0 0 6px; }
.sub { color: var(--muted); font-size: 13.5px; display: flex; flex-wrap: wrap; gap: 4px 16px; }
.sub .m { display: inline-flex; align-items: center; gap: 6px; }
.sub .m svg { width: 14px; height: 14px; opacity: .75; }
.pages { margin-top: 10px; display: flex; flex-wrap: wrap; gap: 6px; }
.sources { margin-top: 12px; display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.sources .lbl { font-size: 11px; font-weight: 600; letter-spacing: .06em; text-transform: uppercase; color: var(--muted); margin-right: 4px; }
.src { display: inline-flex; align-items: center; gap: 7px; max-width: 340px; padding: 4px 10px 4px 5px; border: 1px solid var(--line);
       border-radius: 999px; font-size: 12.5px; color: var(--fg); text-decoration: none; background: var(--bg); min-width: 0; }
a.src:hover { border-color: var(--frame-line); background: var(--hl); }
.src img, .src .fl { width: 18px; height: 18px; border-radius: 5px; flex: none; object-fit: contain; }
.src .fl { display: grid; place-items: center; background: var(--chip); font-size: 10px; font-weight: 600; color: var(--fg2); }
.src .st { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.src .sw { color: var(--muted); font-size: 11.5px; white-space: nowrap; }
.src .cp { display: inline-flex; color: var(--blue); }
.src .cp svg { width: 12px; height: 12px; }
.links { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 12px; }

.item { margin-top: 40px; scroll-margin-top: 20px; }
h2 { font-size: 20px; font-weight: 600; letter-spacing: -.01em; margin: 0 0 8px; line-height: 1.3; }
h2 .n { color: var(--muted); font-weight: 500; margin-right: 8px; }
.tags { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px; }
.tag { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; line-height: 1; padding: 5px 8px;
       border-radius: 6px; background: var(--chip); color: var(--fg2); white-space: nowrap; max-width: 100%;
       overflow: hidden; text-overflow: ellipsis; }
.tag svg { width: 12px; height: 12px; flex: none; opacity: .7; }
.shot { background: var(--frame); border: 1px solid var(--frame-line); border-radius: 14px; padding: 14px; }
.shot img { display: block; width: 100%; height: auto; border-radius: 8px; cursor: zoom-in;
            box-shadow: 0 1px 2px rgba(20,40,110,.06), 0 4px 16px rgba(20,40,110,.07); }
.shot.zoom { position: fixed; inset: 0; z-index: 50; border-radius: 0; display: grid; place-items: center;
             background: rgba(12,20,48,.84); padding: 32px; }
.shot.zoom img { max-width: 100%; max-height: 100%; width: auto; cursor: zoom-out; }
.issue { margin: -2px 0 10px; color: var(--fg2); font-size: 15px; }
/* Editing (local doc, until it's shared) */
.ed { display: none; }
body.editing .ed { display: inline-flex; }
body.editing [data-edit] { outline: none; border-radius: 4px; cursor: text; transition: background .12s; }
body.editing [data-edit]:hover { background: var(--hl); }
body.editing [data-edit]:focus { background: var(--hl); box-shadow: 0 0 0 2px var(--c-line); }
body.editing .issue[data-edit]:empty::before { content: "Add a description…"; color: var(--muted); }
body.commenting [data-edit] { cursor: pointer; }
h2 .delitem { margin-left: 8px; padding: 3px; border: 0; background: none; color: var(--muted); opacity: 0; vertical-align: middle; }
.item:hover h2 .delitem { opacity: 1; }
h2 .delitem:hover, .shot .delimg:hover { color: #e5484d; background: var(--chip); }
.shot { position: relative; }
.shot .delimg { position: absolute; top: 22px; right: 22px; padding: 6px; border-radius: 8px; background: var(--bg);
                border: 1px solid var(--line); color: var(--fg2); opacity: 0; box-shadow: 0 2px 8px rgba(0,0,0,.12); }
.shot:hover .delimg { opacity: 1; }
.removed { display: none !important; }
.editbar { display: none; }
body.editing.edited .editbar { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); padding: 0 6px; }
.editbar button { padding: 4px 7px; font-size: 12px; }
.btns { display: flex; gap: 6px; flex: none; }
button { display: inline-flex; align-items: center; gap: 6px; font: 500 12.5px "Host Grotesk", -apple-system, sans-serif;
         padding: 6px 10px; border-radius: 7px; cursor: pointer; border: 1px solid var(--line); background: var(--bg); color: var(--fg); }
button svg { width: 14px; height: 14px; flex: none; }
button:hover { background: var(--hl); border-color: var(--frame-line); color: var(--blue-ink); }
button.primary { background: var(--blue); border-color: var(--blue); color: #fff; }
button.primary:hover { background: var(--blue-ink); border-color: var(--blue-ink); color: #fff; }
.transcript { margin-top: 56px; padding-top: 28px; border-top: 1px solid var(--line); scroll-margin-top: 20px; }
.transcript header { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; }
.transcript h2 { margin: 0; flex: 1; }
.transcript p { margin: 0 0 10px; color: var(--fg2); }
.transcript time { color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; margin-right: 8px; }

/* Comments: pins on blocks + one floating popover placed beside the block (never on top of it) */
[data-cid] { position: relative; border-radius: 8px; transition: box-shadow .12s, background .12s; }
body.commenting [data-cid] { cursor: pointer; }
body.commenting [data-cid]:hover { box-shadow: 0 0 0 2px var(--c-line); background: var(--hl); }
[data-cid].selected, body.commenting [data-cid].selected:hover { box-shadow: 0 0 0 2px var(--blue); background: var(--hl); }
.pin { position: absolute; top: -10px; right: -10px; z-index: 5; display: inline-flex; align-items: center; gap: 3px;
       height: 22px; min-width: 22px; padding: 0 7px 0 6px; border-radius: 11px 11px 11px 3px; background: var(--blue);
       color: #fff; font: 600 11px/1 "Host Grotesk", sans-serif; border: 2px solid var(--bg); cursor: pointer;
       box-shadow: 0 2px 8px rgba(20,40,110,.25); }
.pin svg { width: 11px; height: 11px; }
.pin:hover { background: var(--blue-ink); border-color: var(--bg); color: #fff; }
.pop { position: absolute; z-index: 60; width: 320px; background: var(--bg); border: 1px solid var(--line);
       border-radius: 12px; padding: 10px; font-size: 14px; line-height: 1.45;
       box-shadow: 0 14px 36px rgba(15,25,60,.16), 0 2px 6px rgba(15,25,60,.08); }
.pop .hd { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); margin: 0 2px 8px; }
.pop .hd svg { width: 13px; height: 13px; color: var(--blue); }
.pop .hd .close { margin-left: auto; border: 0; padding: 3px; background: none; color: var(--muted); }
.pop .hd .close:hover { color: var(--fg); background: var(--chip); }
.pop .cm { padding: 8px 10px; border-radius: 8px; background: var(--c-bg); border: 1px solid var(--c-line); margin-bottom: 6px; }
.pop .txt { white-space: pre-wrap; }
.notice { margin: 20px 0; padding: 12px 16px; border: 1px solid #f0c36d; border-radius: 10px; background: #fff8e6; color: #5c4300; font-size: 14px; line-height: 1.5; }
.pop .meta { display: flex; align-items: center; gap: 6px; margin-top: 6px; font-size: 11.5px; color: var(--muted); }
.pop .meta .sp { flex: 1; }
.pop .meta button { padding: 3px 7px; font-size: 11.5px; gap: 4px; }
.pop .meta button svg { width: 12px; height: 12px; }
.pop .meta .del { border-color: transparent; background: none; color: var(--muted); padding: 3px; }
.pop textarea { width: 100%; min-height: 70px; resize: vertical; border: 1px solid var(--line); border-radius: 8px;
                padding: 8px 10px; font: inherit; color: var(--fg); background: var(--bg); outline: 0; display: block; }
.pop textarea:focus { border-color: var(--blue); box-shadow: 0 0 0 3px var(--hl); }
.pop .row { display: flex; gap: 6px; align-items: center; justify-content: flex-end; margin-top: 8px; }
.pop .hint { margin-right: auto; color: var(--muted); font-size: 11.5px; }
.pop.list { width: 360px; max-height: 64vh; overflow-y: auto; }
.pop .rs { padding: 10px 2px; border-top: 1px solid var(--line); }
.pop .rs:first-of-type { border-top: 0; padding-top: 2px; }
.pop .rs .on { font-size: 11.5px; color: var(--muted); margin-bottom: 2px; }
.pop .rs .on a { color: var(--blue); }
.pop .rs .txt { color: var(--fg2); }
.pop .reply { margin: 8px 0 0 4px; padding-left: 10px; border-left: 2px solid var(--c-line); }
.pop .replybox textarea { min-height: 52px; margin-top: 8px; }
.pop input.name { width: 100%; box-sizing: border-box; border: 1px solid var(--line); border-radius: 8px; padding: 7px 9px;
                  font: inherit; font-size: 13px; margin-bottom: 6px; background: var(--bg); color: var(--fg); outline: none; }
.pop input.name:focus { border-color: var(--blue); box-shadow: 0 0 0 3px var(--hl); }
.pop input.name.need { border-color: #e5484d; }
.pop .empty { color: var(--muted); font-size: 13px; padding: 4px 2px 6px; }
.cbar { position: fixed; top: 16px; right: 20px; z-index: 55; display: flex; align-items: center; gap: 2px; padding: 5px;
        background: var(--bg); border: 1px solid var(--line); border-radius: 12px; box-shadow: 0 2px 12px rgba(20,40,110,.10); }
.cbar button { border-color: transparent; background: none; padding: 6px 9px; }
.cbar button:hover { background: var(--hl); border-color: transparent; }
.cbar button.primary { background: var(--blue); color: #fff; }
.cbar button.primary:hover { background: var(--blue-ink); color: #fff; }
.cbar button.ico { padding: 6px 7px; }
.cbar .sep { width: 1px; height: 20px; background: var(--line); margin: 0 5px; }
.sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
button[hidden] { display: none; }
.switch { display: inline-flex; align-items: center; gap: 8px; padding: 5px 8px; font: 500 12.5px "Host Grotesk", -apple-system, sans-serif;
          cursor: pointer; user-select: none; border-radius: 7px; position: relative; }
.switch:hover { background: var(--hl); }
.switch input { position: absolute; opacity: 0; pointer-events: none; }
.switch .track { width: 30px; height: 18px; border-radius: 9px; background: var(--line); position: relative; transition: background .15s; flex: none; }
.switch .knob { position: absolute; top: 2px; left: 2px; width: 14px; height: 14px; border-radius: 50%; background: #fff;
                box-shadow: 0 1px 2px rgba(0,0,0,.25); transition: transform .15s; }
.switch input:checked + .track { background: var(--blue); }
.switch input:checked + .track .knob { transform: translateX(12px); }
.switch input:focus-visible + .track { outline: 2px solid var(--blue); outline-offset: 2px; }
@media (max-width: 720px) { .switch .sl, #allc > span:not(.ct), #sharebtn span, #copylink span { display: none; } }
#allc .ct { min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px; background: var(--blue); color: #fff;
            font-size: 11px; font-weight: 600; display: inline-grid; place-items: center; }
#allc .ct:empty { display: none; }
.pop.fixed { position: fixed; }
.pop .tabs { display: flex; gap: 4px; margin: 0 0 8px; padding: 3px; background: var(--chip); border-radius: 8px; }
.pop .tabs button { flex: 1; justify-content: center; border: 0; background: none; padding: 5px 8px; color: var(--fg2); }
.pop .tabs button.on { background: var(--bg); color: var(--fg); box-shadow: 0 1px 3px rgba(0,0,0,.08); }
.banner { position: fixed; left: 50%; bottom: 20px; transform: translateX(-50%); z-index: 40; display: none;
          background: var(--fg); color: var(--bg); font-size: 13px; padding: 8px 14px; border-radius: 999px; }
body.commenting .banner { display: block; }

@media (max-width: 960px) { .wrap { grid-template-columns: 1fr; padding: 22px 18px 72px; } .toc { display: none; }
                            header.top { flex-direction: column; } .pin { right: -4px; } .wrap { padding-top: 72px; } }
@media print { .toc, .btns, .banner, .pin, .pop, .cbar { display: none; } .wrap { display: block; } }
"""

JS = r"""
const $ = (q, r = document) => r.querySelector(q), $$ = (q, r = document) => [...r.querySelectorAll(q)];
const ICONS = JSON.parse(document.getElementById('icons').textContent);
function flash(btn, text) {
  const span = btn.querySelector('span'), o = span.textContent, svg = btn.querySelector('svg').outerHTML;
  btn.querySelector('svg').outerHTML = ICONS.check; span.textContent = text;
  setTimeout(() => { btn.querySelector('svg').outerHTML = svg; span.textContent = o; }, 1500);
}
function data(id) { const el = document.getElementById(id); return el ? JSON.parse(el.textContent) : ''; }
function download(name, text, type = 'text/markdown') {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], {type})); a.download = name; a.click();
}

/* ---------- comments: kept in this browser (localStorage); "Download HTML" bakes them into a shareable file ---------- */
const KEY = 'fc-comments:' + (document.body.dataset.session || location.pathname);
// Comments deleted here stay deleted even when this file has them baked in.
function deletedIds() { try { return JSON.parse(localStorage.getItem(KEY + ':deleted') || '[]'); } catch (e) { return []; } }
function forget(c) { try { localStorage.setItem(KEY + ':deleted', JSON.stringify(deletedIds().concat(c.id))); } catch (e) {} }
let comments = (() => {
  let saved = []; try { saved = JSON.parse(localStorage.getItem(KEY) || '[]'); } catch (e) {}
  const embedded = data('comments-data') || [];
  const ids = new Set(saved.map(c => c.id).concat(deletedIds()));
  return saved.concat(embedded.filter(c => !ids.has(c.id)));
})();
const isOpen = c => !c.resolved;
const isTop = c => !c.parent;                      // replies hang off a top-level comment
const replies = c => comments.filter(x => x.parent === c.id).sort((a, b) => a.at.localeCompare(b.at));
// On a share link (https://…/d/<id>) the server holds the comments, so everyone sees the same thread.
const SHARE = location.protocol.startsWith('http') ? ((location.pathname.match(/^\/d\/([A-Za-z0-9_-]{16,40})\/?$/) || [])[1] || null) : null;
const API = SHARE ? `/api/docs/${SHARE}/comments` : null;
if (SHARE) comments = [];
let me = ''; try { me = localStorage.getItem('fc-name') || ''; } catch (e) {}
function persist() { if (!SHARE) try { localStorage.setItem(KEY, JSON.stringify(comments)); } catch (e) {} render(); }
function newCommentId() {
  return (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2, 10)).replace(/[^\w-]/g, '');
}
async function api(method, path = '', body) {
  const r = await fetch(API + path, {method, headers: body ? {'content-type': 'application/json'} : {},
                                     body: body ? JSON.stringify(body) : undefined});
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || ('HTTP ' + r.status));
  return r.json();
}
function saveFailed(e) { alert('Could not save that change. Check your connection and try again.\n(' + e.message + ')'); sync(); }
async function addComment(c) {
  comments.push(c); persist();
  if (API) try { const {comment} = await api('POST', '', c); Object.assign(c, comment); render(); }
           catch (e) { comments = comments.filter(x => x !== c); render(); saveFailed(e); }
}
async function setResolved(c, resolved) {
  if (resolved) { c.resolved = true; c.resolvedAt = new Date().toISOString(); if (me) c.resolvedBy = me; }
  else { delete c.resolved; delete c.resolvedAt; delete c.resolvedBy; }
  persist();
  if (API) try { await api('PATCH', '/' + c.id, {resolved, by: me}); } catch (e) { saveFailed(e); }
}
async function removeComment(c) {
  forget(c); comments = comments.filter(x => x !== c && x.parent !== c.id); persist();
  if (API) try { await api('DELETE', '/' + c.id); } catch (e) { saveFailed(e); }
}
async function sync() {
  if (!API) return;
  try { const {comments: list} = await api('GET'); comments = list; render(); refreshPop(); } catch (e) {}
}
function refreshPop() {
  // Pull in other people's comments without wiping anything you're typing.
  if (!pop) return;
  if ([...pop.querySelectorAll('textarea, input')].some(t => t.value.trim() || t === document.activeElement)) return;
  if (pop.classList.contains('list')) { const b = $('#allc'); b.dataset.keep = 1; showComments(b, pop.dataset.tab || 'open'); }
  else if (popEl) showPop(popEl, false);
}
function by(c) { return c.author ? `<b>${esc(c.author)}</b> · ` : ''; }
function nameField() { return API && !me ? '<input class="name" placeholder="Your name (shown with your comments)" maxlength="60">' : ''; }
function takeName() {
  const n = pop && pop.querySelector('input.name'); if (!n) return true;
  const v = n.value.trim(); if (!v) { n.classList.add('need'); n.focus(); return false; }
  me = v; try { localStorage.setItem('fc-name', me); } catch (e) {} return true;
}
function esc(s) { return String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c])); }
function when(iso) { return new Date(iso).toLocaleString([], {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}); }
function groupTitle(cid) {
  const g = cid.split(':')[0];
  if (g === 'doc') return 'Title';
  if (g === 'transcript') return 'Transcript';
  const h = document.querySelector(`#${g} h2`); return h ? h.firstChild.textContent + '. ' + h.childNodes[1].textContent : g;
}

function render() {
  $$('.pin').forEach(p => p.remove());
  const byBlock = {};
  for (const c of comments.filter(c => isTop(c) && isOpen(c))) (byBlock[c.cid] ||= []).push(c);
  for (const [cid, cs] of Object.entries(byBlock)) {
    const el = $(`[data-cid="${cid}"]`); if (!el) continue;
    const pin = document.createElement('button');
    pin.className = 'pin'; pin.type = 'button'; pin.title = `${cs.length} comment${cs.length > 1 ? 's' : ''}`;
    pin.innerHTML = ICONS.comment + cs.length;
    pin.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); showPop(el, false); });
    el.appendChild(pin);
  }
  $$('.toc a[data-group]').forEach(a => {
    const n = comments.filter(c => isTop(c) && isOpen(c) && c.cid.split(':')[0] === a.dataset.group).length;
    let cc = a.querySelector('.cc'); if (!cc) { cc = document.createElement('span'); cc.className = 'cc'; a.appendChild(cc); }
    cc.textContent = n ? n : '';
  });
  const open = comments.filter(c => isTop(c) && isOpen(c)).length;
  const sw = $('#cmode'); if (sw) sw.checked = document.body.classList.contains('commenting');
  const all = $('#allc'); if (all) all.querySelector('.ct').textContent = open || '';
}

/* one floating popover at a time */
let pop = null, popEl = null;
function closePop() { if (pop) pop.remove(); pop = null; if (popEl) popEl.classList.remove('selected'); popEl = null; }
function clamp(v, lo, hi) { return Math.max(lo, Math.min(v, hi)); }
function placeBeside(el) {
  // Right of the block if it fits, else left, else below, else above: never over the block itself.
  const r = el.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight, gap = 14, M = 8;
  let x, y;
  if (r.right + gap + w <= innerWidth - M) { x = r.right + gap; y = clamp(r.top, M, Math.max(M, innerHeight - h - M)); }
  else if (r.left - gap - w >= M) { x = r.left - gap - w; y = clamp(r.top, M, Math.max(M, innerHeight - h - M)); }
  else if (innerHeight - r.bottom >= h + gap || r.top < h + gap) { y = r.bottom + gap; x = clamp(r.left, M, innerWidth - w - M); }
  else { y = r.top - gap - h; x = clamp(r.left, M, innerWidth - w - M); }
  pop.style.left = (x + scrollX) + 'px'; pop.style.top = (y + scrollY) + 'px';
}
function newPop(cls = '') {
  closePop();
  pop = document.createElement('div'); pop.className = 'pop ' + cls;
  pop.addEventListener('click', e => e.stopPropagation());
  document.body.appendChild(pop);
  return pop;
}
function showPop(el, focus = true) {
  newPop(); popEl = el; el.classList.add('selected');
  const cs = comments.filter(c => c.cid === el.dataset.cid && isTop(c) && isOpen(c));
  pop.innerHTML =
    `<div class="hd">${ICONS.comment}<span>${esc(el.dataset.label ? 'On ' + el.dataset.label : 'Comment')}</span>` +
    `<button class="close" title="Close (Esc)">${ICONS.x}</button></div>` +
    cs.map(c => `<div class="cm" data-id="${c.id}"><div class="txt">${esc(c.text)}</div><div class="meta"><span>${by(c)}${when(c.at)}</span>` +
      `<span class="sp"></span><button class="rep" title="Reply">${ICONS.reply}<span>Reply</span></button>` +
      `<button class="res" title="Resolve">${ICONS.check}<span>Resolve</span></button>` +
      `<button class="del" title="Delete">${ICONS.x}</button></div>` +
      replies(c).map(r => `<div class="reply" data-id="${r.id}"><div class="txt">${esc(r.text)}</div><div class="meta">` +
        `<span>${by(r)}${when(r.at)}</span><span class="sp"></span><button class="del" title="Delete reply">${ICONS.x}</button></div></div>`).join('') +
      `</div>`).join('') +
    nameField() +
    `<textarea class="new" placeholder="${cs.length ? 'Start a new comment…' : 'Add a comment…'}"></textarea>` +
    `<div class="row"><span class="hint">⌘↵ to save · Esc to close</span>` +
    `<button class="primary save">${ICONS.send}<span>Comment</span></button></div>`;
  const ta = pop.querySelector('textarea.new');
  const keys = (box, save) => box.addEventListener('keydown', e => {
    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); save(); }
    if (e.key === 'Escape') closePop();
  });
  pop.querySelector('.close').onclick = closePop;
  const nm = pop.querySelector('input.name');
  if (nm) nm.addEventListener('keydown', e => { nm.classList.remove('need'); if (e.key === 'Enter') { e.preventDefault(); ta.focus(); } });
  pop.querySelectorAll('.cm').forEach(d => {
    const c = comments.find(x => x.id === d.dataset.id);
    d.querySelector('.res').onclick = async () => { await setResolved(c, true); showPop(el, false); };
    d.querySelector(':scope > .meta .del').onclick = async () => {
      if (replies(c).length && !confirm('Delete this comment and its replies?')) return;
      await removeComment(c); showPop(el, false);
    };
    d.querySelectorAll('.reply').forEach(rd => {
      const r = comments.find(x => x.id === rd.dataset.id);
      rd.querySelector('.del').onclick = async () => { await removeComment(r); showPop(el, false); };
    });
    d.querySelector('.rep').onclick = () => {
      let box = d.querySelector('.replybox');
      if (!box) {
        box = document.createElement('div'); box.className = 'replybox';
        box.innerHTML = `<textarea placeholder="Reply…"></textarea><div class="row">` +
          `<button class="cancel">${ICONS.x}<span>Cancel</span></button><button class="primary send">${ICONS.reply}<span>Reply</span></button></div>`;
        d.appendChild(box);
        const rt = box.querySelector('textarea');
        const send = () => {
          const text = rt.value.trim(); if (!text || !takeName()) return;
          addComment({id: newCommentId(), cid: c.cid, label: c.label || '', parent: c.id, text, at: new Date().toISOString(),
                      ...(me ? {author: me} : {})}).then(() => showPop(el, false));
        };
        box.querySelector('.send').onclick = send;
        box.querySelector('.cancel').onclick = () => { box.remove(); placeBeside(el); };
        keys(rt, send);
        placeBeside(el);
      }
      box.querySelector('textarea').focus({preventScroll: true});
    };
  });
  const save = () => {
    const text = ta.value.trim(); if (!text || !takeName()) return;
    addComment({id: newCommentId(), cid: el.dataset.cid, label: el.dataset.label || '', text, at: new Date().toISOString(),
                ...(me ? {author: me} : {})}).then(() => showPop(el, false));
  };
  pop.querySelector('.save').onclick = save;
  keys(ta, save);
  placeBeside(el);
  if (focus) (nm || ta).focus({preventScroll: true});
}
function showComments(btn, tab = 'open') {
  if (pop && pop.classList.contains('list') && !btn.dataset.keep) return closePop();
  delete btn.dataset.keep;
  newPop('list fixed'); pop.dataset.tab = tab;
  const open = comments.filter(c => isTop(c) && isOpen(c)), rs = comments.filter(c => isTop(c) && c.resolved);
  const list = tab === 'open' ? open.sort((a, b) => a.at.localeCompare(b.at))
                              : rs.sort((a, b) => (b.resolvedAt || '').localeCompare(a.resolvedAt || ''));
  const empty = tab === 'open'
    ? 'No open comments. Turn on <b>Comment</b> (or press C) and click any block.'
    : 'Nothing resolved yet. Resolve a comment and it lands here.';
  pop.innerHTML = `<div class="hd">${ICONS.comment}<span>Comments</span><button class="close" title="Close (Esc)">${ICONS.x}</button></div>` +
    `<div class="tabs"><button data-tab="open" class="${tab === 'open' ? 'on' : ''}">Open · ${open.length}</button>` +
    `<button data-tab="resolved" class="${tab === 'resolved' ? 'on' : ''}">${ICONS.resolved}Resolved · ${rs.length}</button></div>` +
    (list.length ? list.map(c => `<div class="rs" data-id="${c.id}"><div class="on"><a href="#" class="go">${esc(groupTitle(c.cid))}</a>` +
      `${c.label ? ' · ' + esc(c.label) : ''}</div><div class="txt">${by(c)}${esc(c.text)}</div>` +
      `<div class="meta"><span>${c.resolved ? 'Resolved ' + (c.resolvedBy ? 'by ' + esc(c.resolvedBy) + ' ' : '') + when(c.resolvedAt || c.at) : when(c.at)}` +
      `${replies(c).length ? ' · ' + replies(c).length + (replies(c).length > 1 ? ' replies' : ' reply') : ''}</span><span class="sp"></span>` +
      (c.resolved ? `<button class="reopen">${ICONS.comment}<span>Reopen</span></button>`
                  : `<button class="res">${ICONS.check}<span>Resolve</span></button>`) +
      `<button class="del" title="Delete">${ICONS.x}</button></div></div>`).join('')
      : `<div class="empty">${empty}</div>`);
  pop.querySelector('.close').onclick = closePop;
  pop.querySelectorAll('.tabs button').forEach(t => t.onclick = () => { btn.dataset.keep = 1; showComments(btn, t.dataset.tab); });
  pop.querySelectorAll('.rs').forEach(d => {
    const c = comments.find(x => x.id === d.dataset.id);
    const target = () => $(`[data-cid="${c.cid}"]`);
    const reshow = () => { btn.dataset.keep = 1; showComments(btn, tab); };
    d.querySelector('.go').onclick = e => {
      e.preventDefault(); closePop(); const t = target();
      if (t) { t.scrollIntoView({block: 'center', behavior: 'instant'}); if (isOpen(c)) showPop(t, false);
               else { t.classList.add('selected'); setTimeout(() => t.classList.remove('selected'), 1600); } }
    };
    const res = d.querySelector('.res'); if (res) res.onclick = async () => { await setResolved(c, true); reshow(); };
    const ro = d.querySelector('.reopen'); if (ro) ro.onclick = async () => { await setResolved(c, false); reshow(); };
    d.querySelector('.del').onclick = async () => {
      if (replies(c).length && !confirm('Delete this comment and its replies?')) return;
      await removeComment(c); reshow();
    };
  });
  const r = btn.getBoundingClientRect();
  pop.style.top = (r.bottom + 8) + 'px';
  pop.style.left = clamp(r.right - pop.offsetWidth, 8, innerWidth - pop.offsetWidth - 8) + 'px';
}
function toggleComments(force) {
  document.body.classList.toggle('commenting', force);
  if (typeof EDITABLE !== 'undefined' && EDITABLE) setEditable(!document.body.classList.contains('commenting'));
  if (!document.body.classList.contains('commenting')) closePop();
  render();
}
document.addEventListener('click', e => {
  if (e.target.closest('.pop, .pin, button, .toc, .cbar')) return;
  if (e.target.isContentEditable && !document.body.classList.contains('commenting')) return;
  const el = e.target.closest('[data-cid]');
  if (document.body.classList.contains('commenting') && el) { e.preventDefault(); showPop(el); return; }
  if (pop) { closePop(); return; }
  const shot = e.target.closest('.shot'); if (shot) shot.classList.toggle('zoom');
});
document.addEventListener('keydown', e => {
  if (e.target.closest('textarea, input:not([type=checkbox])') || e.target.isContentEditable) return;
  if (e.key === 'c' && !e.metaKey && !e.ctrlKey) toggleComments();
  if (e.key === 'Escape') {
    if (pop) return closePop();
    $$('.shot.zoom').forEach(s => s.classList.remove('zoom')); toggleComments(false);
  }
});
addEventListener('resize', () => { if (pop && popEl) placeBeside(popEl); });
function cleanClone(root) {
  root.querySelectorAll('.pin, .pop').forEach(x => x.remove());
  root.querySelectorAll('.selected').forEach(x => x.classList.remove('selected'));
  root.querySelectorAll('.shot.zoom').forEach(x => x.classList.remove('zoom'));
  return root;
}
function downloadHtml() {
  // A copy of this page (with your edits) and its comments (open + resolved) baked in: shareable, works on any machine.
  const clone = cleanClone(document.documentElement.cloneNode(true));
  clone.querySelector('body').classList.remove('commenting', 'editing', 'edited');
  clone.querySelector('body').dataset.editable = '0';
  clone.querySelectorAll('[contenteditable]').forEach(x => x.removeAttribute('contenteditable'));
  clone.querySelectorAll('.removed, .ed').forEach(x => x.remove());
  clone.querySelector('#comments-data').textContent = JSON.stringify(comments).replace(/<\//g, '<\\/');
  download(document.body.dataset.name + ' (with comments).html', '<!doctype html>' + clone.outerHTML, 'text/html');
}

/* ---------- editing: the local doc is editable until it's shared ---------- */
// Edits live in this browser (keyed to this version of the doc) and are written into the doc when you click Share link.
const EDITABLE = !SHARE && location.protocol === 'file:' && document.body.dataset.editable === '1';
const EDIT_KEY = 'fc-edits:' + document.body.dataset.session;
let edits = {};
try { const saved = JSON.parse(localStorage.getItem(EDIT_KEY) || 'null');
      if (saved && saved.rev === document.body.dataset.rev) edits = saved.edits || {}; } catch (e) {}
function saveEdits() {
  try { localStorage.setItem(EDIT_KEY, JSON.stringify({rev: document.body.dataset.rev, edits})); } catch (e) {}
  document.body.classList.toggle('edited', Object.keys(edits).length > 0);
}
function syncToc() {
  $$('.item').forEach(sec => {
    const a = $(`.toc a[href="#${sec.id}"]`); if (!a) return;
    a.parentElement.classList.toggle('removed', sec.classList.contains('removed'));
    const t = a.querySelector('span'); if (t) t.textContent = sec.querySelector('h2 .tt').textContent;
  });
}
function setEditable(on) { $$('[data-edit]').forEach(el => el.contentEditable = on ? 'plaintext-only' : 'false'); }
if (EDITABLE) {
  document.body.classList.add('editing');
  $$('[data-edit]').forEach(el => {
    const k = el.dataset.edit;
    el.dataset.orig = el.textContent;
    if (k in edits) el.textContent = edits[k];
    el.addEventListener('input', () => {
      const v = el.textContent.replace(/\s+\n/g, '\n').trim();
      if (v === el.dataset.orig) delete edits[k]; else edits[k] = v;
      saveEdits(); syncToc();
    });
    el.addEventListener('keydown', e => { if (e.key === 'Enter' && el.tagName !== 'P') { e.preventDefault(); el.blur(); } });
  });
  setEditable(true);
  $$('.shot[data-shot]').forEach(sh => {
    const k = `img:${sh.closest('.item').dataset.i}:${sh.dataset.shot}`;
    if (edits[k]) sh.classList.add('removed');
    sh.querySelector('.delimg').onclick = e => { e.stopPropagation(); sh.classList.add('removed'); edits[k] = true; saveEdits(); };
  });
  $$('.item').forEach(sec => {
    const k = `item:${sec.dataset.i}`;
    if (edits[k]) sec.classList.add('removed');
    sec.querySelector('.delitem').onclick = e => {
      e.stopPropagation();
      if (!confirm('Delete this point from the doc?')) return;
      sec.classList.add('removed'); edits[k] = true; saveEdits(); syncToc();
    };
  });
  saveEdits(); syncToc();
}
function undoEdits() {
  if (!confirm('Undo all your edits to this doc?')) return;
  edits = {}; saveEdits(); location.reload();
}
function applyEditsToMd(md) {
  // Same edits, applied to the Markdown export.
  if (edits.title) md = md.replace(/^# .*$/m, '# ' + edits.title);
  const blocks = md.split(/(?=<a id="item-\d+"><\/a>)/);
  return blocks.map(b => {
    const m = b.match(/^<a id="item-(\d+)"><\/a>/); if (!m) return b;
    const i = +m[1] - 1;
    if (edits[`item:${i}`]) return b.replace(/^[\s\S]*?(<!--comments:transcript-->[\s\S]*)?$/, (x, tail) => tail || '');
    const sec = $(`.item[data-i="${i}"]`);
    if (edits[`items.${i}.title`] != null) b = b.replace(/^## \d+\. .*$/m, h => h.replace(/(## \d+\. ).*/, '$1' + edits[`items.${i}.title`]));
    if (edits[`items.${i}.issue`] != null && sec) {
      const orig = sec.querySelector('.issue').dataset.orig;
      b = orig ? b.replace(orig, edits[`items.${i}.issue`]) : b.replace(/(## .*\n\n)/, `$1${edits[`items.${i}.issue`]}\n\n`);
    }
    Object.keys(edits).filter(k => k.startsWith(`img:${i}:`)).forEach(k => {
      b = b.replace(new RegExp(`!\\[[^\\]]*\\]\\(images/${k.split(':')[2]}\\.png\\)\\n\\n`), '');
    });
    return b;
  }).join('');
}

/* ---------- Markdown export (images embedded, comments included) ---------- */
function quoteLines(s) { return s.split('\n').map(l => '> ' + l).join('\n'); }
function commentsMd(group) {
  const cs = comments.filter(c => isTop(c) && isOpen(c) && c.cid.split(':')[0] === group);
  if (!cs.length) return '';
  return cs.map(c => quoteLines(`💬 **Comment${c.label ? ' on ' + c.label : ''}${c.author ? ' (' + c.author + ')' : ''}:** ${c.text}` +
    replies(c).map(r => `\n↳ **${r.author || 'Reply'}:** ${r.text}`).join(''))).join('\n>\n') + '\n';
}
function docMarkdown() {
  return applyEditsToMd(data('doc-md'))
    .replace(/\]\((images\/[^)]+)\)/g, (m, p) => { const img = $(`img[data-path="${p}"]`); return img ? `](${img.src})` : m; })
    .replace(/<!--comments:([\w-]+)-->\n?/g, (m, g) => {
      const md = commentsMd(g);
      return g === 'transcript' && md ? '## Comments on the transcript\n\n' + md : md;
    });
}
async function copyDoc(btn) {
  const md = docMarkdown();
  const html = $('#doc-body').cloneNode(true);
  cleanClone(html).querySelectorAll('.btns').forEach(b => b.remove());
  try {
    await navigator.clipboard.write([new ClipboardItem({
      'text/html': new Blob([html.innerHTML], {type: 'text/html'}),
      'text/plain': new Blob([md], {type: 'text/plain'})})]);
  } catch (e) { await navigator.clipboard.writeText(md); }
  flash(btn, 'Copied');
}
function downloadDoc() { download(document.body.dataset.name + '.md', docMarkdown()); }
function copyTranscript(btn) { navigator.clipboard.writeText(data('transcript-md')).then(() => flash(btn, 'Copied')); }
function downloadTranscript() { download(document.body.dataset.name + ' - transcript.md', data('transcript-md')); }

/* ---------- outline highlighting ---------- */
const links = $$('.toc a[href^="#"]');
const targets = links.map(l => document.getElementById(l.getAttribute('href').slice(1)));
function spy() {
  let i = 0;
  targets.forEach((t, k) => { if (t && t.getBoundingClientRect().top <= 140) i = k; });
  if (innerHeight + scrollY >= document.body.scrollHeight - 4) i = targets.length - 1;
  links.forEach((l, k) => l.classList.toggle('active', k === i));
}
addEventListener('scroll', spy, {passive: true}); spy(); render();
// Local file only: hand off to the Feedback Capture app, which uploads the doc (after you confirm),
// copies the link, DMs it to your Slack and opens it.
function shareLink(btn) {
  const e = Object.keys(edits).length ? '&rev=' + encodeURIComponent(document.body.dataset.rev) +
            '&edits=' + encodeURIComponent(JSON.stringify(edits)) : '';
  location.href = 'feedbackcapture://share?session=' + encodeURIComponent(document.body.dataset.session) + e;
  flash(btn, 'Sharing…');
}
if (location.protocol === 'file:') $('#sharebtn').hidden = false;
function copyLink(btn) { navigator.clipboard.writeText(location.href.split('#')[0]).then(() => flash(btn, 'Link copied')); }
if (SHARE) {
  $('#copylink').hidden = false;
  sync();
  setInterval(() => { if (!document.hidden) sync(); }, 15000);
  addEventListener('focus', sync);
}
"""

def _svg(paths: str) -> str:
    return ("<svg viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2' stroke-linecap='round' "
            f"stroke-linejoin='round' aria-hidden='true'>{paths}</svg>")


ICONS = {
    "comment": _svg("<path d='M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z'/>"),
    "copy": _svg("<rect x='9' y='9' width='12' height='12' rx='2'/><path d='M5 15V5a2 2 0 0 1 2-2h10'/>"),
    "download": _svg("<path d='M12 3v12m0 0-4.5-4.5M12 15l4.5-4.5'/><path d='M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2'/>"),
    "save": _svg("<path d='M5 3h11l3 3v13a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2z'/><path d='M8 3v5h7M8 21v-7h8v7'/>"),
    "check": _svg("<path d='M5 12.5l4.5 4.5L19 7.5'/>"),
    "x": _svg("<path d='M6 6l12 12M18 6 6 18'/>"),
    "send": _svg("<path d='M4 12 20 4l-6 16-3-7z'/>"),
    "share": _svg("<path d='M10 14a4.5 4.5 0 0 0 6.4 0l3-3a4.5 4.5 0 0 0-6.4-6.4l-1 1'/><path d='M14 10a4.5 4.5 0 0 0-6.4 0l-3 3a4.5 4.5 0 0 0 6.4 6.4l1-1'/>"),
    "calendar": _svg("<rect x='3.5' y='5' width='17' height='15.5' rx='2.5'/><path d='M3.5 10h17M8 3v4M16 3v4'/>"),
    "mic": _svg("<rect x='9' y='3' width='6' height='11' rx='3'/><path d='M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21'/>"),
    "list": _svg("<path d='M9 6h11M9 12h11M9 18h11'/><circle cx='4.5' cy='6' r='.6'/><circle cx='4.5' cy='12' r='.6'/><circle cx='4.5' cy='18' r='.6'/>"),
    "book": _svg("<path d='M3.5 5.5A2.5 2.5 0 0 1 6 3h5v17H6a2.5 2.5 0 0 0-2.5 2.5zM20.5 5.5A2.5 2.5 0 0 0 18 3h-5v17h5a2.5 2.5 0 0 1 2.5 2.5z'/>"),
    "trash": _svg("<path d='M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3'/>"),
    "undo": _svg("<path d='M9 14 4 9l5-5'/><path d='M4 9h11a5 5 0 0 1 0 10h-3'/>"),
    "reply": _svg("<path d='M9 14 4 9l5-5'/><path d='M4 9h10a6 6 0 0 1 6 6v4'/>"),
    "resolved": _svg("<circle cx='12' cy='12' r='9'/><path d='M8.5 12.5l2.5 2.5 4.5-5'/>"),
}


def _ibtn(icon: str, label: str, onclick: str) -> str:
    """Icon-only button; the label is the tooltip (and is read out by screen readers)."""
    return (f"<button class='ico' onclick=\"{onclick}\" title='{label}' aria-label='{label}'>"
            f"{ICONS[icon]}<span class='sr'>{label}</span></button>")


def _btn(icon: str, label: str, onclick: str, extra: str = "") -> str:
    return f"<button onclick=\"{onclick}\" {extra}>{ICONS[icon]}<span>{label}</span></button>"


ICON_LINK = ("<svg viewBox='0 0 16 16' fill='none' stroke='currentColor' stroke-width='1.6' stroke-linecap='round'>"
             "<path d='M6.5 9.5l3-3M7 4.5l1-1a2.8 2.8 0 014 4l-1 1M9 11.5l-1 1a2.8 2.8 0 01-4-4l1-1'/></svg>")
ICON_TIME = ("<svg viewBox='0 0 16 16' fill='none' stroke='currentColor' stroke-width='1.6' stroke-linecap='round'>"
             "<circle cx='8' cy='8' r='6'/><path d='M8 5v3l2 1.5'/></svg>")


def _tag(text: str, icon: str = "", href: str | None = None) -> str:
    body = f"{icon}<span>{html.escape(text)}</span>"
    if href:
        return f"<a class='tag' href='{html.escape(href)}' title='{html.escape(href)}'>{body}</a>"
    return f"<span class='tag'>{body}</span>"


def _item_links(it: dict, srcs: list[dict]) -> str:
    """Links attached to an item (ones you copied while making this point), as chips."""
    urls = [u for u in it.get("links") or [] if isinstance(u, str) and u.startswith("http")]
    if not urls:
        return ""
    from .sources import _norm, describe
    known = {_norm(s["url"]): s for s in srcs if s.get("url")}
    return "<div class='links'>" + "".join(_source_chip(known.get(_norm(u)) or describe(u)) for u in urls) + "</div>"


def _source_chip(s: dict) -> str:
    """Favicon (or app icon, or a letter) + page / file title + where it lives; links out when it has a URL."""
    title, where = s.get("title") or s["where"], s["where"]
    icon = (f"<img src='{s['icon']}' alt=''>" if s.get("icon")
            else f"<span class='fl'>{html.escape((where or '?')[:1].upper())}</span>")
    short = title if len(title) <= 48 else title[:46].rstrip() + "…"
    inner = f"{icon}<span class='st'>{html.escape(short)}</span>"   # site / app name stays in the tooltip
    if s.get("copied"):
        inner += f"<span class='cp' title='You copied this link while recording'>{ICONS['copy']}</span>"
    if s.get("url"):
        return (f"<a class='src' href='{html.escape(s['url'], quote=True)}' target='_blank' rel='noopener noreferrer' "
                f"title='{html.escape(title + chr(10) + s['url'], quote=True)}'>{inner}</a>")
    return f"<span class='src' title='{html.escape(where + ': ' + title, quote=True)}'>{inner}</span>"


def _page_tag(page: str) -> str:
    if page.startswith("http"):
        url, _, rest = page.partition(" ")
        label = url.split("://", 1)[1].rstrip("/") + (f" {rest}" if rest else "")
        return _tag(label, ICON_LINK, url)
    return _tag(page, ICON_LINK)


def _shot(path: Path | None, rel: str, alt: str, cid: str, label: str, shot_id: str = "") -> str:
    src = rel
    if path is not None and path.exists():
        src = "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()
    return (f"<div class='shot' data-cid='{cid}' data-label='{html.escape(label)}' data-shot='{shot_id}'>"
            f"<img src='{src}' data-path='{html.escape(rel)}' alt='{html.escape(alt)}' loading='lazy'>"
            f"<button class='ed delimg' title='Remove this screenshot'>{ICONS['trash']}</button></div>")


FAVICON = "data:image/png;base64," + base64.b64encode(
    (Path(__file__).parent / "assets" / "favicon.png").read_bytes()).decode()


def _file_name(title: str) -> str:
    from .pipeline import doc_basename
    return doc_basename(title)


def html_doc(doc: dict, shots: "list[Shot]", segments: list[dict], recorded: datetime, duration: float,
             base: Path | None = None, sources: list[dict] | None = None, steps: list | None = None,
             editable: bool = False, rev: str = "") -> str:
    """Self-contained page: wide article + right-hand outline, comment mode, Markdown export, transcript."""
    title = doc.get("title") or "Feedback"
    items = doc.get("items", [])
    by_id = {s.id: s for s in shots}
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "feedback"
    session_key = base.name if base else slug

    # Outline: Feedback (heading) → items (sub-headings); Transcript (heading)
    toc = ["<div class='lbl'>On this page</div><ul>",
           "<li><a href='#top' data-group='doc'>Feedback</a></li>"]
    toc += [f"<li><a class='sub' href='#item-{n}' data-group='item-{n}'><span>{html.escape(it.get('title', ''))}</span></a></li>"
            for n, it in enumerate(items, 1)]
    if segments:
        toc.append("<li><a href='#transcript' data-group='transcript'>Transcript</a></li>")
    toc.append("</ul>")

    srcs = _sources_or_pages(shots, sources)
    pages = "".join(_source_chip(x) for x in _split_sources(shots, sources, steps))
    parts = [f"<header class='top' id='top'><div class='t'>"
             f"<h1 data-cid='doc:title' data-label='the title'><span class='tt' data-edit='title'>{html.escape(title)}</span></h1>"
             "<div class='sub'>" + "".join(f"<span class='m'>{ICONS[i]}{html.escape(t)}</span>"
                                           for i, t in _meta_parts(doc, recorded, duration)) + "</div>"
             + (f"<div class='sources'><span class='lbl'>Sources</span>{pages}</div>" if pages else "") + "</div></header>"]
    if doc.get("notice"):
        parts.append(f"<p class='notice' role='alert'>{html.escape(doc['notice'])}</p>")
    for n, it in enumerate(items, 1):
        g = f"item-{n}"
        imgs = "".join(_shot(base / by_id[i].doc_path if base else None, by_id[i].doc_path, it.get("title", ""),
                             f"{g}:img-{k}", "the screenshot", shot_id=i)
                       for k, i in enumerate(i for i in it.get("images", []) if i in by_id))
        issue = (f"<p class='issue' data-cid='{g}:issue' data-label='the description' data-edit='items.{n - 1}.issue'>"
                 f"{html.escape(it.get('issue') or '')}</p>") if (it.get("issue") or editable) else ""
        step = steps[n - 1] if steps and n <= len(steps) else None
        parts.append(f"<section class='item' id='{g}' data-i='{n - 1}'>"
                     f"<h2 data-cid='{g}:title' data-label='the heading'><span class='n'>{n}</span>"
                     f"<span class='tt' data-edit='items.{n - 1}.title'>{html.escape(it.get('title', ''))}</span>"
                     f"<button class='ed delitem' title='Delete this point'>{ICONS['trash']}</button></h2>"
                     f"{issue}<div class='tags'>{_tag(_fmt(it.get('time', 0)), ICON_TIME)}{_source_chip(step) if step else ''}</div>"
                     f"{_item_links(it, srcs)}{imgs}</section>")

    def blob(id_: str, value) -> str:
        safe = json.dumps(value).replace("</", "<\\/")   # JSON-legal escape so </script> can't end the tag
        return f"<script type='application/json' id='{id_}'>{safe}</script>"

    data = (blob("doc-md", feedback_markdown(doc, shots, recorded, duration, markers=True, sources=sources, steps=steps))
            + blob("comments-data", []) + blob("icons", ICONS))

    transcript = ""
    if segments:
        paras = "".join(f"<p data-cid='transcript:p-{k}' data-label='the transcript at {_fmt(t)}'>"
                        f"<time>{_fmt(t)}</time>{html.escape(text)}</p>"
                        for k, (t, text) in enumerate(transcript_paragraphs(segments)))
        transcript = (f"<section class='transcript' id='transcript'><header><h2>Transcript</h2><div class='btns'>"
                      + _btn("copy", "Copy as Markdown", "copyTranscript(this)")
                      + _btn("download", "Download .md", "downloadTranscript()")
                      + f"</div></header>{paras}</section>"
                      + blob("transcript-md", transcript_markdown(segments, f"{title} — transcript")))

    return ("<!doctype html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)}</title><link rel='icon' type='image/png' href='{FAVICON}'>{FONTS}<style>{CSS}</style></head>"
            f"<body data-editable='{1 if editable else 0}' data-rev='{rev}' data-slug='{slug}' data-name='{html.escape(_file_name(title), quote=True)}' data-session='{html.escape(session_key)}'>"
            "<div class='cbar'>"
            "<label class='switch' title='Comment mode: click any block to comment (C)'>"
            "<input type='checkbox' id='cmode' onchange='toggleComments(this.checked)'>"
            "<span class='track'><span class='knob'></span></span><span class='sl'>Comment mode</span></label>"
            "<span class='sep'></span>"
            + _ibtn("copy", "Copy as Markdown", "copyDoc(this)")
            + _ibtn("download", "Download .md", "downloadDoc()")
            + _ibtn("save", "Download HTML (with comments)", "downloadHtml()")
            + "<span class='sep'></span>"
            + f"<span class='editbar'>Edited<button onclick='undoEdits()' title='Undo all edits'>{ICONS['undo']}<span>Undo</span></button></span>"
            + _btn("share", "Share link", "shareLink(this)", "id='sharebtn' class='primary' hidden "
                   "title='Upload this doc, copy the link and send it to your Slack'")
            + f"<button id='copylink' onclick='copyLink(this)' title='Copy this link to share' hidden>{ICONS['copy']}<span>Copy link</span></button>"
            "<button id='allc' onclick='showComments(this)' title='All comments'>"
            f"{ICONS['comment']}<span>Comments</span><span class='ct'></span></button></div>"
            f"<div class='wrap'><main><div id='doc-body'>{''.join(parts)}</div>{transcript}</main>"
            f"<aside class='toc'>{''.join(toc)}</aside></div>{data}"
            "<div class='banner'>Comment mode: click any heading, line, screenshot or to-do · C or Esc to exit</div>"
            f"<script>{JS}</script></body></html>")
