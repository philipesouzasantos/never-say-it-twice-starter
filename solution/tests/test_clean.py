"""Tests for keeping the instructions clean: the duplicate check on add,
"Check" lines about CLAUDE.md, archive.jsonl and duplicates at SessionStart.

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
MEMORY = os.path.join(PLUGIN_ROOT, "scripts", "memory.py")
GUARD = os.path.join(PLUGIN_ROOT, "hooks", "guard.py")
SESSION_START = os.path.join(PLUGIN_ROOT, "hooks", "session_start.py")


class CleanTestCase(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.project = self.folder.name
        self.tmp = os.path.join(self.project, ".tmp")
        os.makedirs(self.tmp)
        self.env = dict(
            os.environ, CLAUDE_PROJECT_DIR=self.project, CLAUDE_PLUGIN_ROOT=PLUGIN_ROOT,
            TMPDIR=self.tmp,
        )
        self.store = os.path.join(self.project, ".claude", "never-say-it-twice")
        self.rules_path = os.path.join(self.store, "rules.jsonl")
        self.archive_path = os.path.join(self.store, "archive.jsonl")

    def tearDown(self):
        self.folder.cleanup()

    def run_memory(self, *argv):
        return subprocess.run(
            [sys.executable, MEMORY, *argv], capture_output=True, text=True, env=self.env
        )

    def memory(self, *argv):
        result = self.run_memory(*argv)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def add(self, rule, *extra):
        """Add a rule; return its id (the first line of the output)."""
        return self.memory("add", "--rule", rule, "--why", "w", *extra).splitlines()[0]

    def read(self, path):
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def write_file(self, rel, text):
        path = os.path.join(self.project, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)


class TestDuplicateCheck(CleanTestCase):

    def test_near_identical_rule_is_refused_and_force_records_it(self):
        first = self.add("Use pnpm, not npm.")
        result = self.run_memory(
            "add", "--rule", "Always use pnpm instead of npm!", "--why", "lockfile"
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn(first, result.stderr)
        self.assertIn(f"supersede {first}", result.stderr)
        self.assertIn("do not record it", result.stderr)
        self.assertIn("--force", result.stderr)
        self.assertEqual(len(self.read(self.rules_path)), 1)

        self.add("Always use pnpm instead of npm!", "--force")
        self.assertEqual(len(self.read(self.rules_path)), 2)

    def test_contradiction_is_refused_too(self):
        first = self.add("Use npm for installs.")
        result = self.run_memory("add", "--rule", "Do not use npm for installs.", "--why", "w")
        self.assertEqual(result.returncode, 1)
        self.assertIn(first, result.stderr)

    def test_same_enforce_is_refused(self):
        self.add("Use pnpm.", "--enforce", r"\bnpm\b")
        result = self.run_memory(
            "add", "--rule", "No npm in CI scripts.", "--why", "w", "--enforce", r"\bnpm\b"
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("same --enforce", result.stderr)

    def test_different_rule_is_recorded(self):
        self.add("Use pnpm, not npm.")
        self.add("Indent Python with 4 spaces.")
        self.add("Do not touch src/legacy.", "--paths", "src/legacy/**")
        self.add("Use tabs in src/legacy.", "--paths", "src/legacy/**")
        self.assertEqual(len(self.read(self.rules_path)), 4)


class TestInstructionChecks(CleanTestCase):

    def test_points_to_the_pnpm_line_when_the_rule_is_about_bun_and_pnpm(self):
        self.write_file("CLAUDE.md", "# Project\n\n- Use pnpm for installs.\n- Indent with 2 spaces.\n")
        out = self.memory("add", "--rule", "Use bun, not pnpm.", "--why", "CI is faster")
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("r-"))
        self.assertIn('Check CLAUDE.md:3: "- Use pnpm for installs."', out)
        self.assertNotIn("Indent", out)
        self.assertIn("replace that line in place", out)
        # The file is never edited by the script.
        with open(os.path.join(self.project, "CLAUDE.md"), encoding="utf-8") as f:
            self.assertIn("Use pnpm for installs.", f.read())

    def test_looks_in_local_and_rules_folder_and_skips_code_blocks(self):
        self.write_file("CLAUDE.local.md", "Run `make test` before pushing.\n")
        self.write_file(".claude/rules/build.md", "```\nmake all\n```\nThe Makefile lives in build/.\n")
        out = self.memory("add", "--rule", "Run `make check`, not `make test`.", "--why", "w")
        self.assertIn('Check CLAUDE.local.md:1: "Run `make test` before pushing."', out)
        self.assertNotIn("build.md:2", out)

    def test_at_most_three_lines(self):
        self.write_file("CLAUDE.md", "".join(f"- docker note {i}\n" for i in range(6)))
        out = self.memory("add", "--rule", "Never run docker as root.", "--why", "w")
        self.assertEqual(out.count("Check CLAUDE.md:"), 3)

    def test_supersede_checks_too(self):
        old = self.add("Use pnpm.")
        self.write_file("CLAUDE.md", "Use pnpm everywhere.\n")
        out = self.memory("supersede", old, "--rule", "Use bun, not pnpm.", "--why", "w")
        self.assertIn('Check CLAUDE.md:1: "Use pnpm everywhere."', out)

    def test_no_instruction_files_prints_only_the_id(self):
        out = self.memory("add", "--rule", "Use bun.", "--why", "w")
        self.assertEqual(len(out.splitlines()), 1)


class TestArchive(CleanTestCase):

    def test_supersede_moves_the_old_rule_to_the_archive(self):
        old = self.add("Use pnpm.")
        new = self.memory("supersede", old, "--rule", "Use bun.", "--why", "w").splitlines()[0]
        self.assertEqual([r["id"] for r in self.read(self.rules_path)], [new])
        archived = self.read(self.archive_path)
        self.assertEqual([r["id"] for r in archived], [old])
        self.assertEqual(archived[0]["status"], "superseded")
        self.assertEqual(archived[0]["superseded_by"], new)

        listing = self.memory("list")
        self.assertNotIn(old, listing)
        everything = self.memory("list", "--all")
        self.assertIn(old, everything)
        self.assertIn(new, everything)

    def test_retire_moves_the_rule_and_refuses_it_a_second_time(self):
        rule = self.add("Use pnpm.")
        self.memory("retire", rule, "--reason", "done")
        self.assertEqual(self.read(self.rules_path), [])
        self.assertEqual(self.read(self.archive_path)[0]["status"], "retired")
        result = self.run_memory("retire", rule, "--reason", "again")
        self.assertEqual(result.returncode, 1)
        self.assertIn("archive.jsonl", result.stderr)

    def test_guard_does_not_read_the_archive(self):
        rule = self.add("Use pnpm, not npm.", "--enforce", r"\bnpm\b")
        self.assertEqual(self.guard("npm install"), 2)
        self.memory("retire", rule, "--reason", "we use npm again")
        self.assertEqual(self.guard("npm install"), 0)
        # Even an "active" rule placed in the archive by hand is not read.
        archived = self.read(self.archive_path)
        archived[0]["status"] = "active"
        with open(self.archive_path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in archived)
        self.assertEqual(self.guard("npm install"), 0)

    def guard(self, command):
        payload = {
            "hook_event_name": "PreToolUse", "cwd": self.project,
            "tool_name": "Bash", "tool_input": {"command": command},
        }
        result = subprocess.run(
            [sys.executable, GUARD], input=json.dumps(payload),
            capture_output=True, text=True, env=self.env,
        )
        return result.returncode

    def test_old_rules_file_is_migrated(self):
        os.makedirs(self.store)
        old = [
            {"id": "r-00000001", "rule": "Use npm.", "why": "w", "who": "A", "source": "",
             "paths": [], "expires": None, "enforce": None, "block_edits": False,
             "when": "2026-01-01T00:00:00+00:00", "status": "superseded",
             "superseded_by": "r-00000002", "violations": 0},
            {"id": "r-00000002", "rule": "Use pnpm.", "why": "w", "who": "A", "source": "",
             "paths": [], "expires": None, "enforce": None, "block_edits": False,
             "when": "2026-02-01T00:00:00+00:00", "status": "active", "violations": 0},
            {"id": "r-00000003", "rule": "Keep src/old.", "why": "w", "who": "A", "source": "",
             "paths": [], "expires": None, "enforce": None, "block_edits": False,
             "when": "2026-02-01T00:00:00+00:00", "status": "retired", "violations": 0},
        ]
        with open(self.rules_path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in old)

        everything = self.memory("list", "--all")  # any memory.py call migrates
        self.assertEqual([r["id"] for r in self.read(self.rules_path)], ["r-00000002"])
        self.assertEqual(
            sorted(r["id"] for r in self.read(self.archive_path)), ["r-00000001", "r-00000003"]
        )
        for rule_id in ("r-00000001", "r-00000002", "r-00000003"):
            self.assertIn(rule_id, everything)

    def test_session_start_migrates_too(self):
        os.makedirs(self.store)
        rule = {"id": "r-0000000a", "rule": "Old.", "why": "w", "who": "A", "when": "2026-01-01",
                "status": "retired", "paths": []}
        with open(self.rules_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(rule) + "\n")
        subprocess.run([sys.executable, SESSION_START], input="{}", capture_output=True,
                       text=True, env=self.env)
        self.assertEqual(self.read(self.rules_path), [])
        self.assertEqual(self.read(self.archive_path)[0]["id"], "r-0000000a")


class TestSessionStartDuplicates(CleanTestCase):

    def session_start(self):
        result = subprocess.run(
            [sys.executable, SESSION_START], input=json.dumps({"source": "startup"}),
            capture_output=True, text=True, env=self.env,
        )
        return result.stdout

    def test_points_out_two_duplicate_active_rules(self):
        first = self.add("Use pnpm, not npm.")
        second = self.add("Always use pnpm instead of npm.", "--force")
        self.add("Indent with 2 spaces.")
        out = self.session_start()
        dup_lines = [l for l in out.splitlines() if l.startswith("Possible duplicates")]
        self.assertEqual(len(dup_lines), 1)
        self.assertIn(first, dup_lines[0])
        self.assertIn(second, dup_lines[0])
        self.assertIn("supersede", dup_lines[0])

    def test_no_duplicates_no_line(self):
        self.add("Use pnpm, not npm.")
        self.add("Indent with 2 spaces.")
        self.assertNotIn("Possible duplicates", self.session_start())

    def test_at_most_three_lines(self):
        for _ in range(5):
            self.add("Use pnpm, not npm.", "--force")
        out = self.session_start()
        self.assertEqual(out.count("Possible duplicates"), 3)


if __name__ == "__main__":
    unittest.main()
