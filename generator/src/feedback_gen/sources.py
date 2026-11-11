"""Sources: the pages, docs and files you had open while recording, each with its favicon or app icon."""

import base64
import hashlib
import io
import re
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

from PIL import Image

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
CACHE = Path.home() / ".cache" / "feedback-capture" / "favicons"
MIN_SECONDS = 3            # a visit shorter than this (alt-tabbing past it) isn't a source...
ACTIVITY = {"click", "right_click", "marker", "scroll"}   # ...unless you did something there
SKIP_APPS = {"Finder", "FeedbackCapture", "loginwindow", "Dock", "System Settings"}
SKIP_URL = re.compile(r"^(about:|chrome:|arc:|edge:|brave:|file:|chrome-extension:|data:)")
BROWSER_SUFFIX = re.compile(r"\s+[-–—]\s+(Google Chrome|Arc|Safari|Brave|Microsoft Edge|Comet|Vivaldi)$")
# Google's apps share one domain; use each app's own icon.
GOOGLE_ICONS = {
    "/spreadsheets/": "https://ssl.gstatic.com/docs/spreadsheets/favicon3.ico",
    "/document/": "https://ssl.gstatic.com/docs/documents/images/kix-favicon7.ico",
    "/presentation/": "https://ssl.gstatic.com/docs/presentations/images/favicon5.ico",
    "/forms/": "https://ssl.gstatic.com/docs/forms/device_home/android_192.png",
}


def _norm(url: str) -> str:
    """One entry per page: drop the #fragment (sheet tabs, anchors) and a trailing slash."""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc.lower(), p.path.rstrip("/") or "/", p.query, ""))


def _fetch_icon(url: str) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=4) as r:
            data = r.read(512_000)
        img = Image.open(io.BytesIO(data))
        img = img.convert("RGBA")
        if img.width < 8:
            return None
        img.thumbnail((64, 64), Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, "PNG")
        return out.getvalue()
    except Exception:  # noqa: BLE001 — any failure just means "no icon"
        return None


def _icon_from_page(home: str) -> bytes | None:
    """Sites without /favicon.ico (Framer, Webflow...) declare their icon in <link rel="icon">."""
    req = urllib.request.Request(home, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=4) as r:
            page = r.read(300_000).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return None
    for tag in re.findall(r"<link\b[^>]*>", page, re.I):
        if re.search(r"rel=[\"'][^\"']*\b(icon|apple-touch-icon)\b", tag, re.I):
            m = re.search(r"href=[\"']([^\"']+)", tag, re.I)
            if m and not m.group(1).startswith("data:"):
                href = urljoin(home, m.group(1))
                data = _fetch_svg(href) if href.split("?")[0].endswith(".svg") else _fetch_icon(href)
                if data:
                    return data
    return None


def _fetch_svg(url: str) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=4) as r:
            data = r.read(200_000)
    except Exception:  # noqa: BLE001
        return None
    head = data[:2000].lower()
    return data if b"<svg" in head and b"<script" not in data.lower() else None


def _favicon(url: str) -> str | None:
    """Favicon for a page as a data URI, cached on disk (including misses)."""
    p = urlsplit(url)
    candidates = [v for k, v in GOOGLE_ICONS.items() if p.netloc == "docs.google.com" and k in p.path]
    candidates += [f"{p.scheme}://{p.netloc}/favicon.ico", f"{p.scheme}://{p.netloc}/apple-touch-icon.png"]
    key = hashlib.sha1(candidates[0].encode()).hexdigest()[:16]
    CACHE.mkdir(parents=True, exist_ok=True)
    hit, miss = CACHE / f"{key}.img", CACHE / f"{key}.none"
    if hit.exists():
        data = hit.read_bytes()
    elif miss.exists():
        return None
    else:
        data = next((d for d in map(_fetch_icon, candidates) if d), None) or _icon_from_page(f"{p.scheme}://{p.netloc}/")
        if not data:
            miss.touch()
            return None
        hit.write_bytes(data)
    mime = "image/svg+xml" if b"<svg" in data[:2000].lower() else "image/png"
    return f"data:{mime};base64," + base64.b64encode(data).decode()


def _app_icon(session: Path, bundle_id: str | None) -> str | None:
    if not bundle_id:
        return None
    f = session / "appicons" / f"{bundle_id}.png"
    return "data:image/png;base64," + base64.b64encode(f.read_bytes()).decode() if f.exists() else None


ID_LIKE = re.compile(r"^(?=.*\d)[A-Za-z0-9_-]{12,}$")


def label_for(url: str) -> str:
    """A readable name for a link we only know the URL of: Figma file name, last meaningful path part, or the site."""
    p = urlsplit(url)
    host = p.netloc.removeprefix("www.")
    parts = [x for x in p.path.split("/") if x]
    google = {"document": "Google Doc", "spreadsheets": "Google Sheet", "presentation": "Google Slides", "forms": "Google Form"}
    if host == "docs.google.com" and parts and parts[0] in google:
        return google[parts[0]]
    if host == "drive.google.com":
        return "Google Drive file"
    if host.endswith("figma.com") and len(parts) >= 3:
        return parts[2].replace("-", " ")
    for part in reversed(parts):
        part = urllib.request.unquote(part)
        if not ID_LIKE.match(part) and part not in {"edit", "view", "d", "u", "0", "htmlview", "index.html"}:
            return re.sub(r"[-_]+", " ", re.sub(r"\.(html?|php|aspx?)$", "", part)).strip() or host
    return host


def describe(url: str) -> dict:
    """Chip data for a single link (used for links attached to feedback items)."""
    return {"title": label_for(url), "url": url, "where": urlsplit(url).netloc.removeprefix("www."),
            "icon": _favicon(url), "copied": True}


def for_steps(items: list[dict], shots_by_id: dict, events: list[dict], srcs: list[dict]) -> list[dict | None]:
    """The web page each feedback point was about: its screenshot's page, else the page on screen at that moment.
    Points made in a desktop app (no URL) get None."""
    known = {_norm(s["url"]): s for s in srcs if s.get("url")}
    timed = sorted((e for e in events if e.get("type") != "copy" and (e.get("url") or e.get("app"))), key=lambda e: e["t"])
    out = []
    for it in items:
        url = next((shots_by_id[i].url for i in it.get("images", []) if i in shots_by_id and shots_by_id[i].url), None)
        if not url:
            t = float(it.get("time", 0)) + 1.5
            last = None
            for e in timed:
                if e["t"] > t:
                    break
                last = e
            url = (last or {}).get("url")
        if not url or SKIP_URL.match(url):
            out.append(None)
            continue
        out.append(known.get(_norm(url)) or describe(url))
    return out


def collect(session: Path, events: list[dict], end: float) -> list[dict]:
    """Group what was on screen into sources, in the order you first opened them.

    Each: {title, url (or None for desktop apps), where (domain or app name), icon (data URI or None), first}.
    """
    evs = sorted((e for e in events if e.get("app") or e.get("url")), key=lambda e: e["t"])
    found: dict[str, dict] = {}
    for i, e in enumerate(evs):
        app, url, title = e.get("app") or "", e.get("url") or "", (e.get("windowTitle") or "").strip()
        if (app in SKIP_APPS and e.get("type") != "copy") or (url and SKIP_URL.match(url)):
            continue
        if url:
            key = _norm(url)
        elif title:
            key = f"{app}|{title}"
        else:
            continue
        nxt = next((x["t"] for x in evs[i + 1:] if x.get("type") == "visit"), end)
        src = found.setdefault(key, {"title": "", "url": key if url else None, "app": app, "bundle": e.get("bundleID"),
                                     "first": e["t"], "seconds": 0.0, "active": False, "copied": False})
        if e.get("type") == "copy":
            src["copied"] = src["active"] = True
            continue                      # the copy happened elsewhere: its app/title aren't this page's
        if e.get("type") == "visit":
            src["seconds"] += max(0.0, nxt - e["t"])
        if e.get("type") in ACTIVITY:
            src["active"] = True
        if title and not src["title"]:
            src["title"] = BROWSER_SUFFIX.sub("", title)
        src["bundle"] = src["bundle"] or e.get("bundleID")

    out = []
    for s in sorted(found.values(), key=lambda s: s["first"]):
        if not (s["active"] or s["seconds"] >= MIN_SECONDS):
            continue
        if s["url"]:
            host = urlsplit(s["url"]).netloc.removeprefix("www.")
            icon = _favicon(s["url"])
            where = host
        else:
            icon = _app_icon(session, s["bundle"])
            where = s["app"]
        title = s["title"] or (label_for(s["url"]) if s["url"] else where)
        out.append({"title": title, "url": s["url"], "where": where, "icon": icon, "first": s["first"], "copied": s["copied"]})
    return out
