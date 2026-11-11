#!/usr/bin/env bash
# One-time setup so macOS permissions survive rebuilds.
#
# Ad-hoc signed apps get a new identity on every build, so macOS forgets the
# Screen Recording / Microphone grants (Settings still shows them "on", but they
# no longer apply). This creates a local self-signed code-signing certificate in
# your login keychain; build-app.sh signs with it automatically, giving the app
# a stable identity. Then it rebuilds and clears the stale permission entries
# so macOS asks one last time.
set -euo pipefail

NAME="FeedbackCapture Local Signing"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

if security find-certificate -c "$NAME" >/dev/null 2>&1; then
  echo "Certificate \"$NAME\" already exists."
else
  TMP="$(mktemp -d)"
  trap 'rm -rf "$TMP"' EXIT
  cat > "$TMP/cfg.cnf" <<EOF
[req]
distinguished_name=dn
x509_extensions=ext
prompt=no
[dn]
CN=$NAME
[ext]
basicConstraints=critical,CA:false
keyUsage=critical,digitalSignature
extendedKeyUsage=critical,codeSigning
EOF
  openssl req -x509 -newkey rsa:2048 -nodes -keyout "$TMP/key.pem" -out "$TMP/cert.pem" \
    -days 3650 -config "$TMP/cfg.cnf" 2>/dev/null
  PW="$(openssl rand -hex 12)"
  openssl pkcs12 -export -inkey "$TMP/key.pem" -in "$TMP/cert.pem" -out "$TMP/id.p12" \
    -passout "pass:$PW" -name "$NAME"
  security import "$TMP/id.p12" -k "$HOME/Library/Keychains/login.keychain-db" -P "$PW" -T /usr/bin/codesign
  echo "Created certificate \"$NAME\" in your login keychain."
fi

# New keys must be cleared for Apple's command-line tools before codesign can use them
# (otherwise: errSecInternalComponent). Test, and if needed fix it (asks for your Mac password).
TEST="$(mktemp -d)/sign-test"
cp /bin/echo "$TEST"
if ! codesign --force --sign "$NAME" "$TEST" >/dev/null 2>&1; then
  echo
  echo "Allowing codesign to use the new key. Enter your Mac login password when asked:"
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s -l "$NAME" \
    "$HOME/Library/Keychains/login.keychain-db" >/dev/null
  codesign --force --sign "$NAME" "$TEST" >/dev/null
  echo "OK."
fi
rm -rf "$(dirname "$TEST")"

"$ROOT/scripts/build-app.sh"

# Forget the grants that belonged to the old ad-hoc builds; the app will ask again once.
for svc in ScreenCapture Microphone AppleEvents; do
  tccutil reset "$svc" dev.feedbackcapture.app >/dev/null 2>&1 || true
done

open /Applications/FeedbackCapture.app
echo
echo "Done. Press ⌃⌥⌘R and approve the prompts one last time."
echo "For Screen Recording: turn on FeedbackCapture in System Settings, then quit & reopen the app."
