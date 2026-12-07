"""Tests for hooks/guard.py, run as Claude Code would run it.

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
HOOK = os.path.join(PLUGIN_ROOT, "hooks", "guard.py")
MEMORY = os.path.join(PLUGIN_ROOT, "scripts", "memory.py")


class GuardTestCase(unittest.TestCase):
    """Each test gets an empty project; rules are made with the real memory.py."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.project = os.path.realpath(self.folder.name)
        self.env = dict(
            os.environ, CLAUDE_PROJECT_DIR=self.project, CLAUDE_PLUGIN_ROOT=PLUGIN_ROOT
        )
        self.rules_path = os.path.join(
            self.project, ".claude", "never-say-it-twice", "rules.jsonl"
        )

    def tearDown(self):
        self.folder.cleanup()

    def memory(self, *argv, expect=0):
        result = subprocess.run(
            [sys.executable, MEMORY, *argv], capture_output=True, text=True, env=self.env
        )
        self.assertEqual(result.returncode, expect, result.stderr)
        return result.stdout.strip()

    def guard(self, tool, **tool_input):
        """Run the hook; return (exit code, stderr)."""
        payload = {
            "hook_event_name": "PreToolUse",
            "cwd": self.project,
            "tool_name": tool,
            "tool_input": tool_input,
        }
        result = subprocess.run(
            [sys.executable, HOOK], input=json.dumps(payload),
            capture_output=True, text=True, env=self.env,
        )
        return result.returncode, result.stderr

    def read_rules(self):
        with open(self.rules_path, encoding="utf-8") as f:
            return {r["id"]: r for r in map(json.loads, f) if r}

    def add_npm_rule(self):
        return self.memory(
            "add", "--rule", "Use pnpm, not npm", "--why", "the lockfile is pnpm's",
            "--who", "Philipe", "--enforce", r"\bnpm\b",
        )

    def add_legacy_rule(self):
        return self.memory(
            "add", "--rule", "Do not touch src/legacy", "--why", "it is being rewritten",
            "--who", "Ana", "--paths", "src/legacy/**", "--block-edits",
        )

    def legacy_file(self):
        return os.path.join(self.project, "src", "legacy", "old.py")


class TestBash(GuardTestCase):

    def test_npm_blocked_pnpm_allowed(self):
        self.add_npm_rule()
        code, err = self.guard("Bash", command="npm install")
        self.assertEqual(code, 2, err)
        code, err = self.guard("Bash", command="pnpm install")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")

    def test_no_rules_file_allows(self):
        code, err = self.guard("Bash", command="npm install")
        self.assertEqual((code, err), (0, ""))

    def test_rule_without_enforce_does_not_block_commands(self):
        self.memory("add", "--rule", "Use pnpm", "--why", "lockfile")
        self.assertEqual(self.guard("Bash", command="npm install")[0], 0)

    def test_broken_regex_skips_only_that_rule(self):
        self.add_npm_rule()
        with open(self.rules_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": "r-bad", "status": "active", "enforce": "rm ("}) + "\n")
        self.assertEqual(self.guard("Bash", command="npm ci")[0], 2)
        self.assertEqual(self.guard("Bash", command="ls")[0], 0)


class TestEdits(GuardTestCase):

    def test_legacy_blocked_app_allowed(self):
        self.add_legacy_rule()
        code, err = self.guard("Edit", file_path=self.legacy_file(),
                               old_string="a", new_string="b")
        self.assertEqual(code, 2, err)
        code, err = self.guard("Edit", file_path=os.path.join(self.project, "src", "app.py"),
                               old_string="a", new_string="b")
        self.assertEqual(code, 0, err)

    def test_relative_path_is_resolved_against_cwd(self):
        self.add_legacy_rule()
        self.assertEqual(self.guard("Write", file_path="src/legacy/old.py", content="x")[0], 2)

    def test_every_edit_tool_is_guarded(self):
        self.add_legacy_rule()
        self.assertEqual(self.guard("Write", file_path=self.legacy_file(), content="x")[0], 2)
        self.assertEqual(self.guard("MultiEdit", file_path=self.legacy_file(), edits=[])[0], 2)
        notebook = os.path.join(self.project, "src", "legacy", "nb.ipynb")
        self.assertEqual(self.guard("NotebookEdit", notebook_path=notebook, new_source="x")[0], 2)

    def test_paths_without_block_edits_do_not_block(self):
        self.memory("add", "--rule", "Careful in legacy", "--why", "fragile",
                    "--paths", "src/legacy/**")
        self.assertEqual(self.guard("Edit", file_path=self.legacy_file())[0], 0)

    def test_file_outside_the_project_is_allowed(self):
        self.memory("add", "--rule", "r", "--why", "w", "--paths", "**", "--block-edits")
        with tempfile.TemporaryDirectory() as other:
            outside = os.path.join(other, "src", "legacy", "old.py")
            self.assertEqual(self.guard("Edit", file_path=outside)[0], 0)

    def test_enforce_rule_does_not_block_edits(self):
        self.add_npm_rule()
        self.assertEqual(self.guard("Edit", file_path=self.legacy_file())[0], 0)


class TestInactiveAndBroken(GuardTestCase):

    def test_superseded_and_retired_rules_block_nothing(self):
        npm_id = self.add_npm_rule()
        legacy_id = self.add_legacy_rule()
        self.memory("supersede", npm_id, "--rule", "Any package manager", "--why", "changed")
        self.memory("retire", legacy_id, "--reason", "redesign merged")
        self.assertEqual(self.guard("Bash", command="npm install")[0], 0)
        self.assertEqual(self.guard("Edit", file_path=self.legacy_file())[0], 0)

    def test_corrupt_rules_file_allows_everything(self):
        self.add_npm_rule()
        self.add_legacy_rule()
        with open(self.rules_path, "a", encoding="utf-8") as f:
            f.write("{this is not json\n")
        self.assertEqual(self.guard("Bash", command="npm install"), (0, ""))
        self.assertEqual(self.guard("Edit", file_path=self.legacy_file()), (0, ""))

    def test_garbage_on_stdin_allows(self):
        result = subprocess.run(
            [sys.executable, HOOK], input="not json", capture_output=True,
            text=True, env=self.env,
        )
        self.assertEqual(result.returncode, 0)

    def test_unknown_tool_allows(self):
        self.add_npm_rule()
        self.assertEqual(self.guard("Read", file_path="npm")[0], 0)


class TestMessageAndCounting(GuardTestCase):

    def test_message_explains_rule_and_retire_path(self):
        rule_id = self.add_npm_rule()
        _, err = self.guard("Bash", command="npm install")
        self.assertIn("blocked by a project rule", err)
        self.assertIn("Use pnpm, not npm", err)
        self.assertIn(rule_id, err)
        self.assertIn("the lockfile is pnpm's", err)
        self.assertIn("Philipe", err)
        self.assertRegex(err, r"on \d{4}-\d{2}-\d{2}")
        self.assertIn("What to do instead", err)
        self.assertIn(f'python3 "{MEMORY}" retire {rule_id} --reason', err)
        self.assertIn("Do not work around this block", err)

    def test_edit_message_names_the_file(self):
        self.add_legacy_rule()
        _, err = self.guard("Edit", file_path=self.legacy_file())
        self.assertIn("src/legacy/old.py", err)

    def test_each_block_counts_a_violation(self):
        rule_id = self.add_npm_rule()
        other_id = self.memory("add", "--rule", "r", "--why", "w")
        self.guard("Bash", command="npm install")
        rules = self.read_rules()
        self.assertEqual(rules[rule_id]["violations"], 1)
        self.assertTrue(rules[rule_id]["last_violation"].endswith("+00:00"))
        self.assertEqual(rules[other_id]["violations"], 0)
        self.assertNotIn("last_violation", rules[other_id])
        self.guard("Bash", command="npm test")
        self.guard("Bash", command="pnpm test")  # allowed: not counted
        self.assertEqual(self.read_rules()[rule_id]["violations"], 2)

    def test_list_shows_violations_only_when_above_zero(self):
        self.add_npm_rule()
        self.assertNotIn("violations", self.memory("list"))
        self.guard("Bash", command="npm install")
        self.assertIn("violations: 1 (last: ", self.memory("list"))

    def test_every_matching_rule_is_reported_and_counted(self):
        first = self.add_npm_rule()
        second = self.memory("add", "--rule", "No installs", "--why", "frozen",
                             "--enforce", r"\binstall\b")
        code, err = self.guard("Bash", command="npm install")
        self.assertEqual(code, 2)
        self.assertIn(first, err)
        self.assertIn(second, err)
        rules = self.read_rules()
        self.assertEqual((rules[first]["violations"], rules[second]["violations"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
