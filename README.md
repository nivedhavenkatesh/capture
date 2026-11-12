# Feedback Capture

A Mac menu bar app for giving website and product feedback out loud. Press a hotkey, talk while you click around
(a website, a Figma file, a doc), and press it again. A minute later you get a clean, docs-style feedback page:

- **One section per point.** Each has a clear title, a description of what's wrong and what you want instead,
  the moment in the recording, the page it was about, and the screenshots you asked for.
- **Screenshots only when you ask.** Press **Marker** or say "take a screenshot". A soft pink spot shows where your pointer was.
- **Sources.** Every page, doc and app you had open, with its favicon or app icon. Links you copy while
  recording are attached to the point they belong to.
- **Comments.** Turn on *Comment mode* and click any heading, line or screenshot. Comments can be resolved and replied to.
- **Editable until shared.** Fix a title, rewrite a description, or drop a screenshot or a whole point before you share.
- **Export.** Copy or download as Markdown (images and comments included), download a self-contained HTML file,
  or create a share link (optional, on your own free Cloudflare account) where anyone with the link can read and comment.
- **Full transcript**, transcribed on your Mac.

Everything stays on your Mac unless you create a share link.

## Requirements

- An Apple Silicon Mac on macOS 15 or later, with the Xcode Command Line Tools (`xcode-select --install`)
- [uv](https://docs.astral.sh/uv/) (Python tooling): `curl -LsSf https://astral.sh/uv/install.sh | sh`
- Optional but recommended: an AI CLI to write the doc from your transcript and screenshots, using your own
  subscription. Either [Claude Code](https://claude.com/claude-code) (`claude`, logged in) or
  [Codex](https://github.com/openai/codex) (`codex`, logged in). If both are installed, Claude Code is used;
  set `FEEDBACK_AI=codex` (or pass `--ai codex`) to pick Codex. With neither, you still get a simpler doc
  built straight from the transcript and markers.
- Optional, for share links: a free Cloudflare account and Node.js (for `npx wrangler`)

## Install

```bash
git clone https://github.com/nivedhavenkatesh/capture.git
cd capture
uv sync --project generator          # Python deps (Whisper via mlx, Pillow, PyAV)
./scripts/build-app.sh               # builds and installs /Applications/FeedbackCapture.app
```

Open **FeedbackCapture** from Applications. It lives in the menu bar (a small record icon).

### Permissions (first run)

macOS asks once for each:
1. **Screen & System Audio Recording.** Turn on *FeedbackCapture* in System Settings → Privacy & Security,
   then use the app's **Relaunch** button.
2. **Microphone**
3. **Documents folder** (sessions are saved in `~/Documents/Feedback`)
4. **Automation → your browser** (optional: lets it read the current tab's URL)
5. **Paste from Other Apps** (optional, off by default). To include links you copy while recording, use the menu
   bar's **Include Copied Links** and set FeedbackCapture to *Allow*. Until then the app never reads your
   clipboard, so you don't get a paste alert every time you copy something.

After that it shouldn't ask again, except for macOS's own monthly "continue to allow screen recording?"
reminder, which every screen recorder gets. The app is signed ad hoc, so macOS forgets the Screen Recording
permission after each rebuild. To keep
permissions across rebuilds, run `./scripts/setup-signing.sh` once. It creates a local self-signed code-signing
certificate in your login keychain.

## Use it

| | |
|---|---|
| **⌃⌥⌘R** | Start recording / stop and write the doc |
| **⌃⌥⌘M** | Marker: screenshot this moment |
| Say "take a screenshot" | Same as Marker, pulled from the video afterwards |
| Menu bar icon | Same actions, plus *Open Last Feedback Doc*, *Regenerate*, *Share*, *Open Folder* |

While recording, a small floating pill shows the timer, **Marker** and **Stop**. It never appears in
your recording or in screen shares.

Each session is saved to `~/Documents/Feedback/<date_time>/`:

```
<Title>.html            ← the doc (images embedded); opens automatically when it's ready
<Title>.md              ← same doc in Markdown (relative image links)
<Title> - transcript.md ← the transcript
feedback.json           ← the structured doc; edit it and re-render with --from-json
images/                 ← doc-sized screenshots
recording.mov, audio.wav, events.json, transcript.json, shots/, appicons/   ← raw capture
```

## Share links (optional)

Share links are hosted on **your own** Cloudflare account (the free plan is enough). Nothing is shared
with anyone else's setup. Anyone with a link can read the doc and comment; only your Mac can upload,
update or delete docs.

```bash
npx wrangler@4 login                 # once: sign in to Cloudflare in the browser
./hosting/deploy.sh                  # creates storage + database, deploys, saves the upload key on this Mac
```

If deploy says you need a workers.dev subdomain, run `cd hosting && npx wrangler@4 deploy` once,
pick a name when asked, then run `./hosting/deploy.sh` again.

Then use **Share link** in a doc, or the menu bar's **Share Last Doc**. You confirm first. Your edits are
written into the doc, the doc on your Mac is locked from further editing, and the link is copied and opened.
Sharing again updates the same link and keeps its comments. **Stop Sharing Last Doc** deletes the hosted
copy and its comments.

**Slack DM of each link (optional):** create a Slack app from `hosting/slack-manifest.json`
(api.slack.com/apps → *Create New App* → *From a manifest*), install it to your workspace, then run
`./scripts/setup-slack.sh` and paste its Bot User OAuth Token and your Slack member ID.

Secrets (the upload key, the Slack token) live only in `~/.config/feedback-capture/share.json` on your
Mac, never in this repo.

## Develop

```bash
uv run --project generator feedback-gen ~/Documents/Feedback/<session>              # regenerate a doc
uv run --project generator feedback-gen <session> --no-ai                           # skip Claude
uv run --project generator feedback-gen <session> --from-json                       # re-render after editing feedback.json
uv run --project generator feedback-share <session> [--stop]                        # share / unshare from a terminal
uv run --project generator python scripts/make_test_session.py <raw_pngs> <out>     # build a synthetic test session
```

- `app/Sources/FeedbackCapture/`: the Swift menu bar app (ScreenCaptureKit, AVFoundation). It's built with
  `swiftc` directly; `scripts/build-app.sh` also works around a duplicate `module.modulemap` that some
  Command Line Tools installs ship with.
- `generator/`: Python (uv). `transcribe.py` → `pipeline.py` (picks screenshots) → `compose.py` (the
  AI prompt: edit it to change what the doc says) → `render.py` (HTML/Markdown) → `share.py`.
- `hosting/`: the share-link host (Cloudflare Worker, with KV for docs and D1 for comments).
- `scripts/make_icon.py` draws the app icon and the browser-tab icon.

Hand-placed pink spots: add `"marks": {"S3": [[x, y]]}` (screenshot pixels) to `feedback.json` and re-render
with `--from-json`.

## License

MIT. See [LICENSE](LICENSE).
