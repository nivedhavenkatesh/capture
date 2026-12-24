"""Nothing the reviewer said may silently disappear: uv run python -m unittest discover tests"""

import json
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from feedback_gen import compose, render
from feedback_gen.pipeline import Shot, said_screenshot_times
from feedback_gen.transcribe import clean_segments


def seg(start, end, text, **k):
    return {"start": start, "end": end, "text": text, **k}


def shot(id_, t, kind="frame"):
    return Shot(id=id_, t=t, kind=kind, src=Path("x.png"), url="https://example.com/a")


class Fallback(unittest.TestCase):
    SEGS = [seg(1, 5, "Move the counter up."), seg(5, 9, "Take a screenshot here."),
            seg(20, 25, "This link is not opening."), seg(40, 45, "Maybe add a diff view later.")]

    def test_keeps_everything_said_even_far_from_a_screenshot(self):
        doc = compose.without_ai(self.SEGS, [shot("S1", 9)])
        said = " ".join(i["issue"] for i in doc["items"])
        for s in self.SEGS:
            self.assertEqual(said.count(s["text"]), 1, s["text"])
        self.assertEqual([i["images"] for i in doc["items"]], [["S1"], [], []])

    def test_marker_in_silence_is_kept_in_order(self):
        doc = compose.without_ai(self.SEGS, [shot("S1", 32, "marker")])
        self.assertEqual([i["title"] for i in doc["items"]][2], "Marked moment")
        self.assertEqual(doc["items"][2]["images"], ["S1"])

    def test_no_speech(self):
        self.assertEqual(compose.without_ai([], [])["items"], [])
        self.assertEqual(len(compose.without_ai([], [shot("S1", 3, "marker")])["items"]), 1)


class SaidScreenshot(unittest.TestCase):
    def test_phrase_split_across_segments(self):
        segs = [seg(44, 50.6, "make these a little bigger take"), seg(50.6, 51.8, "a screenshot here .")]
        self.assertEqual(said_screenshot_times(segs), [51.8])

    def test_phrase_in_one_segment(self):
        self.assertEqual(said_screenshot_times([seg(1, 2, "hello"), seg(2, 4, "Take a screenshot here.")]), [4])

    def test_far_apart_segments_do_not_join(self):
        self.assertEqual(said_screenshot_times([seg(1, 2, "which one to take"), seg(30, 31, "a screenshot is missing")]), [])


class Transcript(unittest.TestCase):
    def test_keeps_quiet_speech_drops_invented_text(self):
        raw = [seg(50.6, 51.8, " a screenshot here .", avg_logprob=-0.87, no_speech_prob=0.0),
               seg(60, 62, " mobile phones....", avg_logprob=-4.82, no_speech_prob=0.0)]
        self.assertEqual([s["text"] for s in clean_segments(raw, 100)], ["a screenshot here ."])


class ClaudeError(unittest.TestCase):
    MSG = "Failed to authenticate: OAuth session expired and could not be refreshed"

    def test_error_names_the_real_reason(self):
        # The real reply puts ~1 KB of usage numbers before "result".
        out = json.dumps({"usage": {"x": "y" * 900}, "is_error": True, "result": self.MSG})
        proc = subprocess.CompletedProcess([], 1, stdout=out, stderr="")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(compose.shutil, "which", return_value="/bin/claude"), \
                mock.patch.object(compose.subprocess, "run", return_value=proc):
            with self.assertRaisesRegex(RuntimeError, "OAuth session expired"):
                compose.with_claude(Path(d), {}, [], [])

    def test_notice_tells_you_what_to_do(self):
        self.assertIn("claude auth login", compose.failure_notice(RuntimeError(self.MSG)))
        self.assertNotIn("auth login", compose.failure_notice(RuntimeError("claude exited 1: overloaded")))

    def test_notice_is_in_both_docs(self):
        doc = {"title": "T", "items": [], "notice": "AI <failed>"}
        now = datetime.now()
        self.assertIn("AI &lt;failed&gt;", render.html_doc(doc, [], [], now, 5))
        self.assertIn("> **AI <failed>**", render.markdown_doc(doc, [], [], now, 5))
        doc.pop("notice")
        self.assertNotIn("class='notice'", render.html_doc(doc, [], [], now, 5))


if __name__ == "__main__":
    unittest.main()
