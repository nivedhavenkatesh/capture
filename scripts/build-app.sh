#!/usr/bin/env bash
# Builds FeedbackCapture.app and installs it to /Applications.
# Run scripts/setup-signing.sh once so permissions survive rebuilds.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP_NAME="FeedbackCapture"
BUILD="$ROOT/build"
APP="$BUILD/$APP_NAME.app"
DEST="/Applications/$APP_NAME.app"

# Compiled with swiftc directly (SwiftPM in some CommandLineTools installs is broken).
mkdir -p "$BUILD"
BIN="$BUILD/$APP_NAME"
# Work around a stale duplicate modulemap in some CommandLineTools installs
# ("redefinition of module 'SwiftBridging'") without touching /Library.
OVERLAY_ARGS=()
CLT_MAP=/Library/Developer/CommandLineTools/usr/include/swift/module.modulemap
if [[ -f "$CLT_MAP" && -f "${CLT_MAP%module.modulemap}bridging.modulemap" ]]; then
  sed "s|@EMPTY@|$ROOT/scripts/toolchain-fix/empty.modulemap|" "$ROOT/scripts/toolchain-fix/overlay.yaml.in" > "$BUILD/overlay.yaml"
  OVERLAY_ARGS=(-vfsoverlay "$BUILD/overlay.yaml" -Xcc -ivfsoverlay -Xcc "$BUILD/overlay.yaml")
fi
xcrun swiftc ${OVERLAY_ARGS[@]+"${OVERLAY_ARGS[@]}"} -O -swift-version 5 -target arm64-apple-macos15.0 \
  -framework ScreenCaptureKit -framework AVFoundation -framework Carbon -framework CoreImage \
  "$ROOT"/app/Sources/FeedbackCapture/*.swift -o "$BIN"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/$APP_NAME"
cp "$ROOT/app/Resources/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundleDisplayName</key><string>Feedback Capture</string>
  <key>CFBundleIdentifier</key><string>dev.feedbackcapture.app</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleExecutable</key><string>$APP_NAME</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>15.0</string>
  <key>LSUIElement</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>Records your voice while you give feedback.</string>
  <key>NSAppleEventsUsageDescription</key><string>Reads the current browser tab URL so each piece of feedback is linked to its page.</string>
  <key>CFBundleURLTypes</key>
  <array><dict>
    <key>CFBundleURLName</key><string>dev.feedbackcapture.app.share</string>
    <key>CFBundleURLSchemes</key><array><string>feedbackcapture</string></array>
  </dict></array>
  <key>FCGeneratorDir</key><string>$ROOT/generator</string>
</dict>
</plist>
PLIST

# Sign with the stable local certificate if it exists (scripts/setup-signing.sh),
# so macOS permissions survive rebuilds; otherwise fall back to ad-hoc.
SIGN_ID="FeedbackCapture Local Signing"
if security find-certificate -c "$SIGN_ID" >/dev/null 2>&1; then
  codesign --force --sign "$SIGN_ID" --identifier dev.feedbackcapture.app "$APP"
else
  echo "warning: ad-hoc signing; run scripts/setup-signing.sh so permissions survive rebuilds" >&2
  codesign --force --sign - --identifier dev.feedbackcapture.app "$APP"
fi

# Quit the running copy; it saves an in-progress recording before exiting.
if pkill -x "$APP_NAME" 2>/dev/null; then
  for _ in $(seq 1 20); do pgrep -x "$APP_NAME" >/dev/null || break; sleep 0.5; done
fi
rm -rf "$HOME/Applications/$APP_NAME.app"   # older installs went here
rm -rf "$DEST"
cp -R "$APP" "$DEST"
touch "$DEST"   # refresh Finder/Dock icon cache
rm -rf "$APP"    # one copy only: a second (Spotlight-indexed) copy confuses the permission picker
echo "Installed: $DEST"
