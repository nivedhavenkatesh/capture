#!/bin/bash
# Deploy the share host to your own Cloudflare account and point this Mac at it.
# Needs: `npx wrangler@4 login` first (free Cloudflare account; set CLOUDFLARE_ACCOUNT_ID if you have several).
# First run creates the doc storage (KV) and comments database (D1), writes wrangler.toml, and creates the
# upload token: stored as a Worker secret and in ~/.config/feedback-capture/share.json (readable only by you).
set -euo pipefail
cd "$(dirname "$0")"
CFG="$HOME/.config/feedback-capture/share.json"
WR="npx -y wrangler@4"
if [[ ! -f wrangler.toml ]]; then
  echo "First run: creating storage for docs and a database for comments…"
  KV=$($WR kv namespace create feedback-capture-docs 2>&1) || { echo "$KV"; exit 1; }
  KV_ID=$(echo "$KV" | grep -Eo '"id": *"[0-9a-f]{32}"' | grep -Eo '[0-9a-f]{32}' | head -1)
  D1=$($WR d1 create feedback-capture-comments 2>&1) || { echo "$D1"; exit 1; }
  D1_ID=$(echo "$D1" | grep -Eo '"database_id": *"[0-9a-f-]{36}"' | grep -Eo '[0-9a-f-]{36}' | head -1)
  [[ -n "$KV_ID" && -n "$D1_ID" ]] || { echo "Couldn't read the new IDs:"; echo "$KV"; echo "$D1"; exit 1; }
  sed -e "s/KV_NAMESPACE_ID/$KV_ID/" -e "s/D1_DATABASE_ID/$D1_ID/" wrangler.toml.example > wrangler.toml
  $WR d1 execute feedback-capture-comments --remote --file schema.sql >/dev/null
  echo "Created. (If deploy asks you to register a workers.dev subdomain, pick any name.)"
fi
OUT=$($WR deploy 2>&1) || { echo "$OUT"; exit 1; }
echo "$OUT" | tail -5
URL=$(echo "$OUT" | grep -Eo 'https://[a-z0-9.-]+\.workers\.dev' | head -1)
[[ -n "$URL" ]] || { echo "Deployed, but couldn't find the workers.dev address in the output."; exit 1; }
if [[ ! -f "$CFG" ]]; then
  TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
  printf '%s' "$TOKEN" | $WR secret put UPLOAD_TOKEN >/dev/null
  mkdir -p "$(dirname "$CFG")"
  ( umask 077; printf '{"endpoint": "%s", "token": "%s"}\n' "$URL" "$TOKEN" > "$CFG" )
  echo "Upload token created and saved to $CFG"
else
  python3 - "$CFG" "$URL" <<'PY'
import json, sys
p, url = sys.argv[1], sys.argv[2]
c = json.load(open(p)); c["endpoint"] = url; json.dump(c, open(p, "w"))
PY
fi
echo "Share host: $URL"
