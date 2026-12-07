"""Tests for hooks/session_start.py, run as Claude Code would run it.

Run from the repository root:
    python3 -m unittest discover -s solution/tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

PLUGIN_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HOOK = os.path.join(PLUGIN_ROOT, "hooks", "session_start.py")
MEMORY = os.path.join(PLUGIN_ROOT, "scripts", "memory.py")


class TestSessionStart(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.env = dict(
            os.environ, CLAUDE_PROJECT_DIR=self.folder.name, CLAUDE_PLUGIN_ROOT=PLUGIN_ROOT
        )

    def tearDown(self):
        self.folder.cleanup()

    def memory(self, *argv):
        result = subprocess.run(
            [sys.executable, MEMORY, *argv], capture_output=True, text=True, env=self.env
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def hook(self):
        result = subprocess.run(
            [sys.executable, HOOK], input=json.dumps({"source": "startup"}),
            capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_no_rules_prints_only_the_instruction(self):
        out = self.hook().strip()
        self.assertEqual(len(out.splitlines()), 1)
        self.assertIn(f'python3 "{MEMORY}" add', out)

    def test_global_rule_line_format(self):
        rule_id = self.memory(
            "add", "--rule", "Use pnpm, not npm", "--why", "the lockfile is pnpm's",
            "--who", "Philipe",
        )
        out = self.hook()
        line = next(l for l in out.splitlines() if l.startswith("- "))
        self.assertRegex(
            line,
            r"^- Use pnpm, not npm\. Why: the lockfile is pnpm's\. "
            r"\(Philipe, \d{4}-\d{2}-\d{2}\) \[" + rule_id + r"\]$",
        )
        self.assertIn(f'python3 "{MEMORY}" add', out)

    def test_scoped_rules_are_only_counted(self):
        self.memory("add", "--rule", "global one", "--why", "w")
        self.memory("add", "--rule", "scoped one", "--why", "w", "--paths", "src/**")
        self.memory("add", "--rule", "scoped two", "--why", "w", "--paths", "docs/*")
        out = self.hook()
        self.assertIn("global one", out)
        self.assertNotIn("scoped one", out)
        self.assertNotIn("scoped two", out)
        self.assertIn("2 more rules apply only to specific paths", out)

    def test_inactive_rules_are_not_shown(self):
        old = self.memory("add", "--rule", "use tabs", "--why", "w")
        self.memory("supersede", old, "--rule", "use spaces", "--why", "w")
        gone = self.memory("add", "--rule", "freeze legacy", "--why", "w")
        self.memory("retire", gone, "--reason", "done")
        out = self.hook()
        self.assertIn("use spaces", out)
        self.assertNotIn("use tabs", out)
        self.assertNotIn("freeze legacy", out)

    def test_corrupt_rules_file_does_not_break_the_session(self):
        path = os.path.join(self.folder.name, ".claude", "never-say-it-twice")
        os.makedirs(path)
        with open(os.path.join(path, "rules.jsonl"), "w") as f:
            f.write("{not json\n")
        out = self.hook()
        self.assertIn(f'python3 "{MEMORY}" add', out)


if __name__ == "__main__":
    unittest.main()
