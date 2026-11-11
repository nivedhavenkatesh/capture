#!/bin/bash
# Connect sharing to Slack: each shared link is DM'd to you by your "Feedback Capture" Slack app.
# Asks for the app's bot token (hidden) and your member ID, sends a test DM, then saves both to
# ~/.config/feedback-capture/share.json (readable only by you).
set -euo pipefail
CFG="$HOME/.config/feedback-capture/share.json"
[[ -f "$CFG" ]] || { echo "Set up the share host first (hosting/deploy.sh)."; exit 1; }
printf 'Paste the Bot User OAuth Token (starts with xoxb-); it stays hidden: '
read -rs FC_SLACK_TOKEN; echo
printf 'Paste your Slack member ID (starts with U): '
read -r FC_SLACK_USER
export FC_SLACK_TOKEN FC_SLACK_USER
# The project Python (uv) has working HTTPS certificates; python.org builds may not.
uv run --quiet --project "$(dirname "$0")/../generator" python - "$CFG" <<'PY'
import json, os, sys, urllib.request
cfg_path = sys.argv[1]
token, user = os.environ["FC_SLACK_TOKEN"].strip(), os.environ["FC_SLACK_USER"].strip()
if not token.startswith("xoxb-"):
    sys.exit("That doesn't look like a bot token (it should start with xoxb-). Nothing saved.")
body = {"channel": user, "text": "Feedback Capture is connected. Links you share will arrive here."}
req = urllib.request.Request("https://slack.com/api/chat.postMessage", data=json.dumps(body).encode(), method="POST",
                             headers={"Authorization": "Bearer " + token, "Content-Type": "application/json; charset=utf-8"})
res = json.loads(urllib.request.urlopen(req, timeout=30).read())
if not res.get("ok"):
    sys.exit(f"Slack said: {res.get('error', 'unknown error')}. Nothing saved.")
cfg = json.load(open(cfg_path))
cfg["slack"] = {"token": token, "user": user}
with open(cfg_path, "w") as f:
    json.dump(cfg, f)
os.chmod(cfg_path, 0o600)
print("Connected. Check Slack: you should have a DM from Feedback Capture.")
PY
