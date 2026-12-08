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

from prompt_nudge import find_decision_phrase, find_repeat_phrase  # noqa: E402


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


class TestRepeatDetector(unittest.TestCase):

    def test_every_repeat_phrase_is_detected(self):
        for prompt in (
            "You used npm again",
            "I told you to use pnpm",
            "I already said tests go in tests/",
            "I said not to touch src/legacy",
            "How many times do I have to say it?",
            "you keep editing the generated files",
            "Stop doing that",
            "why are you still doing this?",
        ):
            self.assertIsNotNone(find_repeat_phrase(prompt), prompt)

    def test_case_insensitive(self):
        self.assertEqual(find_repeat_phrase("I TOLD YOU so"), "I TOLD YOU")
        self.assertEqual(find_repeat_phrase("Again?!"), "Again")

    def test_whole_words_only(self):
        for prompt in (
            "against the main branch",
            "the bookkeeping module",
            "the gatekeeper service",
        ):
            self.assertIsNone(find_repeat_phrase(prompt), prompt)

    def test_decisions_and_tasks_are_not_repeats(self):
        for prompt in (
            "From now on use pnpm",
            "we agreed on 2-space indents",
            "run the tests",
            "",
            None,
        ):
            self.assertIsNone(find_repeat_phrase(prompt), prompt)


class TestQuotedText(unittest.TestCase):
    """Phrases the user only cites do not count."""

    def test_quoted_phrases_are_ignored(self):
        for prompt in (
            'Commit this. It was tested: when I said "I told you again", it worked.',
            "Commit this. It was tested: when I said \u201cI told you again\u201d, it worked.",
            "The test sends `I told you again` and checks the output.",
            "Here is the log:\n```\nI told you again, never use npm\n```\nlooks fine",
            "> I told you again, never use npm\nThis message triggered the hook.",
            "  > you keep doing this\nok",
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(find_repeat_phrase(prompt))
                self.assertIsNone(find_decision_phrase(prompt))

    def test_unquoted_phrases_still_count(self):
        self.assertIsNotNone(find_repeat_phrase("I told you again, no npm!"))
        self.assertIsNotNone(find_repeat_phrase('I said "pnpm", I told you'))
        self.assertIsNotNone(find_repeat_phrase("> quoted\nyou keep doing this"))
        self.assertIsNotNone(find_decision_phrase('From now on, say "done" at the end'))

    def test_an_unclosed_quote_hides_nothing(self):
        self.assertIsNotNone(find_repeat_phrase('he wrote "I told you again'))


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

    def test_repeat_prints_blocking_reminder(self):
        out = self.run_hook(json.dumps({"prompt": "I told you, never use npm"}))
        lines = out.strip().splitlines()
        self.assertLessEqual(len(lines), 3)
        self.assertIn("repeating a rule that was broken", lines[0])
        self.assertIn('"I told you"', lines[0])  # repeat wins over "never"
        self.assertIn(f'python3 "{MEMORY}" list', out)
        for text in ("supersede <id>", "CLAUDE.md", "--source", "--enforce",
                     "--block-edits", "--paths", "next time the action will be blocked"):
            self.assertIn(text, out)

    def test_quoted_repeat_prints_nothing(self):
        prompt = 'Commit this. It was tested: when I said "I told you again", it worked.'
        self.assertEqual(self.run_hook(json.dumps({"prompt": prompt})), "")
        out = self.run_hook(json.dumps({"prompt": "I told you again, no npm!"}))
        self.assertIn("repeating a rule that was broken", out)

    def test_task_prints_nothing(self):
        self.assertEqual(self.run_hook(json.dumps({"prompt": "run the tests"})), "")

    def test_bad_input_prints_nothing(self):
        self.assertEqual(self.run_hook("not json"), "")
        self.assertEqual(self.run_hook(json.dumps(["a list"])), "")
        self.assertEqual(self.run_hook(json.dumps({"no_prompt": "always"})), "")


if __name__ == "__main__":
    unittest.main()
