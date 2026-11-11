"""Share a feedback doc as a link: upload it to your Cloudflare share host, or take it down.

The host and upload token live in ~/.config/feedback-capture/share.json (created when the
host was deployed). The doc's link is saved in <session>/share.json, so sharing again updates
the same link and keeps its comments.
"""

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CONFIG = Path.home() / ".config" / "feedback-capture" / "share.json"


def load_config() -> dict:
    if not CONFIG.exists():
        sys.exit(f"Sharing isn't set up: {CONFIG} is missing.")
    cfg = json.loads(CONFIG.read_text())
    if not cfg.get("endpoint") or not cfg.get("token"):
        sys.exit(f"{CONFIG} needs 'endpoint' and 'token'.")
    return cfg


def doc_html(session: Path) -> Path:
    record = session / "docfiles.json"
    if record.exists():
        for name in json.loads(record.read_text()):
            if name.endswith(".html") and (session / name).exists():
                return session / name
    if (session / "feedback.html").exists():
        return session / "feedback.html"
    sys.exit(f"No HTML doc found in {session}")


def _call(method: str, url: str, token: str, body: bytes | None = None, ctype: str = "text/html; charset=utf-8") -> dict:
    req = urllib.request.Request(url, data=body, method=method, headers={
        "Authorization": f"Bearer {token}", "User-Agent": "feedback-capture/1",
        **({"Content-Type": ctype} if body is not None else {})})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        raise RuntimeError(f"{method} {url} → {e.code}: {detail}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Couldn't reach the share host ({e.reason}). Check your connection and try again.") from None


def apply_edits(session: Path) -> bool:
    """Write edits made in the doc (saved by the app as edits.json) into feedback.json. Returns True if any."""
    path = session / "edits.json"
    if not path.exists():
        return False
    import hashlib
    payload = json.loads(path.read_text())
    doc_path = session / "feedback.json"
    doc = json.loads(doc_path.read_text())
    rev = hashlib.sha1(json.dumps(doc, sort_keys=True).encode()).hexdigest()[:12]
    if payload.get("rev") and payload["rev"] != rev:
        path.unlink()
        raise RuntimeError("The doc changed since you edited it. Reopen it, redo the edits, then share again.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (session / f"feedback.before-share-{stamp}.json").write_text(doc_path.read_text())
    items, drop = doc.get("items", []), set()
    for key, val in (payload.get("edits") or {}).items():
        parts = key.split(":") if ":" in key else key.split(".")
        if key == "title" and isinstance(val, str) and val.strip():
            doc["title"] = val.strip()
        elif parts[0] == "items" and len(parts) == 3 and parts[2] in {"title", "issue"} and parts[1].isdigit():
            i = int(parts[1])
            if i < len(items) and isinstance(val, str):
                items[i][parts[2]] = val.strip()
        elif parts[0] == "img" and len(parts) == 3 and parts[1].isdigit() and val:
            i = int(parts[1])
            if i < len(items):
                items[i]["images"] = [x for x in items[i].get("images", []) if x != parts[2]]
        elif parts[0] == "item" and len(parts) == 2 and parts[1].isdigit() and val:
            drop.add(int(parts[1]))
    doc["items"] = [it for i, it in enumerate(items) if i not in drop]
    doc_path.write_text(json.dumps(doc, indent=2))
    path.unlink()
    return True


def _finalize(session: Path) -> None:
    """Apply any edits, lock the local doc (no more editing) and re-render it, before it goes online."""
    edited = apply_edits(session)
    if edited or not (session / "locked").exists():
        (session / "locked").touch()
        from .pipeline import run
        run(session, from_json=True, refresh_share=False)


def share(session: Path, copy: bool = True) -> str:
    _finalize(session)
    cfg = load_config()
    base = cfg["endpoint"].rstrip("/")
    html = doc_html(session).read_bytes()
    record = session / "share.json"
    prev = json.loads(record.read_text()) if record.exists() else {}
    result = None
    if prev.get("id"):
        try:
            result = _call("PUT", f"{base}/api/docs/{prev['id']}", cfg["token"], html)
        except RuntimeError as e:
            if "→ 404" not in str(e):
                raise
    if result is None:
        result = _call("POST", f"{base}/api/docs", cfg["token"], html)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    record.write_text(json.dumps({"id": result["id"], "url": result["url"],
                                  "sharedAt": prev.get("sharedAt", now), "updatedAt": now}, indent=2))
    if copy:
        subprocess.run(["pbcopy"], input=result["url"].encode(), check=False)
    return result["url"]


def _title(session: Path) -> str:
    try:
        return json.loads((session / "feedback.json").read_text()).get("title") or "Feedback doc"
    except (OSError, ValueError):
        return "Feedback doc"


def notify_slack(session: Path, url: str, updated: bool) -> str:
    """DM the link to you on Slack (if set up with scripts/setup-slack.sh). Returns a status line."""
    slack = load_config().get("slack") or {}
    if not slack.get("token") or not slack.get("user"):
        return "Slack isn't set up, so no DM was sent."
    title = _title(session)
    lead = "Updated feedback doc" if updated else "New feedback doc"
    body = {"channel": slack["user"], "unfurl_links": False, "unfurl_media": False,
            "text": f"{lead}: {title} {url}",
            "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": f"*{title}*\n{lead} · <{url}|Open the doc>"}}]}
    req = urllib.request.Request("https://slack.com/api/chat.postMessage", data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {slack['token']}",
                                          "Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.loads(r.read())
    except urllib.error.URLError as e:
        return f"Couldn't reach Slack ({e.reason})."
    return "Sent to your Slack." if res.get("ok") else f"Slack DM failed: {res.get('error', 'unknown error')}."


def unshare(session: Path) -> None:
    cfg = load_config()
    record = session / "share.json"
    if not record.exists():
        sys.exit("This doc isn't shared.")
    doc_id = json.loads(record.read_text())["id"]
    try:
        _call("DELETE", f"{cfg['endpoint'].rstrip('/')}/api/docs/{doc_id}", cfg["token"])
    except RuntimeError as e:
        if "→ 404" not in str(e):
            raise
    record.unlink()


def refresh_if_shared(session: Path) -> None:
    """After re-generating a doc, push the new version to its existing link (comments are kept)."""
    if (session / "share.json").exists() and CONFIG.exists():
        try:
            print(f"Updated shared link: {share(session, copy=False)}", flush=True)
        except Exception as e:  # noqa: BLE001 — the local doc is what matters; sharing can be retried
            print(f"Could not update the shared link: {e}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(prog="feedback-share", description=__doc__.split("\n\n")[0])
    parser.add_argument("session", type=Path, help="Session folder")
    parser.add_argument("--stop", action="store_true", help="Take the doc (and its comments) off the web")
    parser.add_argument("--no-copy", action="store_true", help="Don't copy the link to the clipboard")
    parser.add_argument("--no-slack", action="store_true", help="Don't DM the link to Slack")
    args = parser.parse_args()
    session = args.session.resolve()
    try:
        if args.stop:
            unshare(session)
            print("Stopped sharing. The link no longer works.")
        else:
            updated = (session / "share.json").exists()
            url = share(session, copy=not args.no_copy)
            if not args.no_slack:
                print(notify_slack(session, url, updated), file=sys.stderr)
            print(url)
    except RuntimeError as e:
        sys.exit(str(e))
