"""Tests for hooks/prompt_nudge.py.

Run from the repository root:
    python3 -m unittest discover -s solution/tests -v
"""
import json
import os
import subprocess
import sys
import unittest

PLUGIN_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HOOKS = os.path.join(PLUGIN_ROOT, "hooks")
HOOK = os.path.join(HOOKS, "prompt_nudge.py")
MEMORY = os.path.join(PLUGIN_ROOT, "scripts", "memory.py")
sys.path.insert(0, HOOKS)

from prompt_nudge import find_decision_phrase  # noqa: E402


class TestDetector(unittest.TestCase):

    def test_every_phrase_is_detected(self):
        for prompt in (
            "From now on, run the linter before committing",
            "Going forward we deploy on Tuesdays",
            "always use pnpm",
            "Never push to main",
            "Don't touch src/legacy until the redesign merges",
            "We decided to drop moment.js",
            "we agreed on 2-space indents",
            "Let's not add more dependencies",
            "Stop using print for logging",
            "use date-fns instead of moment",
            "we pin versions because of the outage",
            "The reason is that CI is slow",
            "Remember that staging is shared",
            "Make sure to update the changelog",
            "That's wrong, tests go next to the code",
            "Actually, use tabs",
        ):
            self.assertIsNotNone(find_decision_phrase(prompt), prompt)

    def test_case_insensitive(self):
        self.assertEqual(find_decision_phrase("FROM NOW ON use pnpm"), "FROM NOW ON")
        self.assertEqual(find_decision_phrase("We Agreed on this"), "We Agreed")

    def test_apostrophe_variants(self):
        for prompt in (
            "don’t merge until QA signs off",  # typographic apostrophe
            "dont merge until QA signs off",
            "do not merge until QA signs off",
            "that’s wrong",
            "lets not do that",
        ):
            self.assertIsNotNone(find_decision_phrase(prompt), prompt)

    def test_dont_until_spans_lines(self):
        self.assertIsNotNone(find_decision_phrase("Don't deploy\nuntil Friday"))

    def test_dont_or_until_alone_is_not_enough(self):
        self.assertIsNone(find_decision_phrase("don't forget the semicolon"))
        self.assertIsNone(find_decision_phrase("wait until the build finishes"))
        # "until" before "don't" is not the "don't ... until" pattern.
        self.assertIsNone(find_decision_phrase("until then, don't worry"))

    def test_whole_words_only(self):
        for prompt in (
            "nevertheless, rename the variable",
            "the factually correct value",
            "alwaysOn flag is set",
        ):
            self.assertIsNone(find_decision_phrase(prompt), prompt)

    def test_plain_task_prompts_are_not_detected(self):
        for prompt in (
            "rename this variable to user_id",
            "run the tests",
            "add a log line in the login handler",
            "",
        ):
            self.assertIsNone(find_decision_phrase(prompt), prompt)

    def test_non_string_prompt(self):
        self.assertIsNone(find_decision_phrase(None))
        self.assertIsNone(find_decision_phrase(42))


class TestHookProcess(unittest.TestCase):
    """The hook run as Claude Code runs it."""

    def run_hook(self, stdin):
        env = dict(os.environ, CLAUDE_PLUGIN_ROOT=PLUGIN_ROOT)
        result = subprocess.run(
            [sys.executable, HOOK], input=stdin, capture_output=True, text=True, env=env
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_decision_prints_short_reminder(self):
        out = self.run_hook(json.dumps({"prompt": "From now on use pnpm"}))
        lines = out.strip().splitlines()
        self.assertLessEqual(len(lines), 3)
        self.assertIn(f'python3 "{MEMORY}"', out)
        self.assertIn("remember", out)
        for flag in ("--why", "--who", "--source", "--paths", "--expires"):
            self.assertIn(flag, out)
        self.assertIn("one-off", out)

    def test_long_dont_until_match_stays_short(self):
        prompt = "Don't " + "touch the old billing module at all " * 5 + "until Friday"
        lines = self.run_hook(json.dumps({"prompt": prompt})).strip().splitlines()
        self.assertLessEqual(len(lines), 3)
        self.assertLess(len(lines[0]), 120)

    def test_task_prints_nothing(self):
        self.assertEqual(self.run_hook(json.dumps({"prompt": "run the tests"})), "")

    def test_bad_input_prints_nothing(self):
        self.assertEqual(self.run_hook("not json"), "")
        self.assertEqual(self.run_hook(json.dumps(["a list"])), "")
        self.assertEqual(self.run_hook(json.dumps({"no_prompt": "always"})), "")


if __name__ == "__main__":
    unittest.main()
