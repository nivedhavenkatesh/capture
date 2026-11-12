"""Turn a FeedbackCapture session folder into an annotated feedback doc."""

import argparse
import sys
from pathlib import Path

from .pipeline import run


def main() -> None:
    parser = argparse.ArgumentParser(prog="feedback-gen", description=__doc__)
    parser.add_argument("session", type=Path, help="Session folder written by FeedbackCapture.app")
    parser.add_argument("--no-ai", action="store_true", help="Skip the AI write-up; build a simpler doc")
    parser.add_argument("--retranscribe", action="store_true", help="Ignore cached transcript.json")
    parser.add_argument("--from-json", action="store_true", help="Re-render from an edited feedback.json (no AI)")
    parser.add_argument("--ai", choices=["claude", "codex"], default=None,
                        help="Which AI CLI writes the doc (default: $FEEDBACK_AI, else claude if installed, else codex)")
    parser.add_argument("--model", default=None, help="Model for that CLI (e.g. sonnet / opus for Claude)")
    args = parser.parse_args()
    if not (args.session / "session.json").exists():
        sys.exit(f"Not a session folder (no session.json): {args.session}")
    run(args.session.resolve(), use_ai=not args.no_ai, retranscribe=args.retranscribe, model=args.model, from_json=args.from_json, ai=args.ai)
