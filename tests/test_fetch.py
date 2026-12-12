import json
import os
import tempfile
import unittest
from pathlib import Path

from ember import fetch
from ember.store import InputError

from . import test_app
from .fixtures import NOW, claude_json


class FindTests(unittest.TestCase):
    def test_picks_the_newest_bundled_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            for version in ("2.9.1", "2.10.0"):
                binary = Path(folder, ".vscode", "extensions", f"anthropic.claude-code-{version}-win32-x64",
                              "resources", "native-binary", "claude.exe")
                binary.parent.mkdir(parents=True)
                binary.write_bytes(b"")
            self.assertIn("2.10.0", fetch.find_claude(folder))
        self.assertIsNone(fetch.find_claude(folder))

    def test_a_program_in_the_current_folder_is_not_run(self):
        before, path = os.getcwd(), os.environ.get("PATH", "")
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "claude.cmd").write_text("@echo planted", encoding="utf-8")
            Path(folder, "claude").write_text("#!/bin/sh", encoding="utf-8")
            try:
                os.chdir(folder)
                for fake in ("", ".", os.pathsep.join(["", "."])):
                    os.environ["PATH"] = fake
                    self.assertIsNone(fetch.on_path())
            finally:
                os.chdir(before)
                os.environ["PATH"] = path

    def test_command_is_fixed_and_has_no_tools(self):
        self.assertEqual(fetch.ARGS[:2], ("-p", "/usage"))
        self.assertEqual(fetch.ARGS[fetch.ARGS.index("--tools") + 1], "")
        self.assertIn("--no-session-persistence", fetch.ARGS)
        self.assertEqual(fetch.ARGS[fetch.ARGS.index("--setting-sources") + 1], "user")


class ButtonTests(test_app.ServerCase):
    def setUp(self):
        super().setUp()
        self.runs = 0
        self.reply = {"num_turns": 0, "usage": {"input_tokens": 0, "output_tokens": 0}}
        self.newer = True
        self.app.run_usage = self.fake

    def fake(self, folder):
        self.runs += 1
        if self.newer:
            claude_json(self.root / "claude.json", weekly=46, fetched=self.now)
        return self.reply

    def press(self, **headers):
        status, _, raw = self.write({"command": "calc.exe"}, "/api/refresh-usage", **headers)
        return status, json.loads(raw)

    def test_saves_the_new_reading_and_pauses_between_clicks(self):
        self.app.refresh(force=True)
        self.assertEqual(self.press()[0], 200)
        self.assertEqual(self.app.state()["weekly"]["pct"], 46)
        self.assertEqual(self.press()[0], 400)
        self.assertEqual(self.runs, 1)
        self.now += 31
        self.assertEqual(self.press()[0], 200)

    def test_needs_the_token(self):
        self.assertEqual(self.press(X_CSRF_Token="no")[0], 403)
        self.assertEqual(self.press(Origin="http://evil.example")[0], 403)
        self.assertEqual(self.runs, 0)

    def test_a_reading_from_a_moment_ago_counts_as_current(self):
        self.newer = False  # Claude Code doesn't save again within about a minute
        status, body = self.press()
        self.assertEqual((status, body["message"][:18]), (200, "Already up to date"))

    def test_says_when_nothing_new_was_saved(self):
        claude_json(self.root / "claude.json", fetched=NOW - 600)
        self.newer = False
        status, body = self.press()
        self.assertEqual(status, 400)
        self.assertIn("No new reading", body["error"])

    def test_switches_off_if_it_ever_costs_tokens(self):
        self.reply = {"num_turns": 1, "usage": {"output_tokens": 500}}
        self.assertEqual(self.press()[0], 400)
        self.now = NOW + 3600
        self.assertIn("off until", self.press()[1]["error"])
        self.assertEqual(self.runs, 1)


if __name__ == "__main__":
    unittest.main()
