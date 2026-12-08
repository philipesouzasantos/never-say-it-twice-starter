"""Tests for hooks/learn.py and memory.py --kind, run as Claude Code would run them.

Run from the repository root:
    python3 -m unittest discover -s solution/tests -v
"""
import datetime
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest

PLUGIN_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HOOK = os.path.join(PLUGIN_ROOT, "hooks", "learn.py")
MEMORY = os.path.join(PLUGIN_ROOT, "scripts", "memory.py")
SESSION_START = os.path.join(PLUGIN_ROOT, "hooks", "session_start.py")


class TestLearn(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.tmp = tempfile.TemporaryDirectory()  # where the session files go
        self.env = dict(
            os.environ, CLAUDE_PROJECT_DIR=self.folder.name,
            CLAUDE_PLUGIN_ROOT=PLUGIN_ROOT, TMPDIR=self.tmp.name,
        )
        self.session = "test-" + secrets.token_hex(4)

    def tearDown(self):
        self.folder.cleanup()
        self.tmp.cleanup()

    # helpers ---------------------------------------------------------------

    def run_hook(self, payload):
        result = subprocess.run(
            [sys.executable, HOOK], input=json.dumps(payload),
            capture_output=True, text=True, env=self.env, cwd=self.folder.name,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        if not result.stdout.strip():
            return None
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]

    def failed(self, command, error):
        return self.run_hook({
            "hook_event_name": "PostToolUseFailure", "session_id": self.session,
            "tool_name": "Bash", "tool_input": {"command": command}, "error": error,
        })

    def succeed(self, command):
        return self.run_hook({
            "hook_event_name": "PostToolUse", "session_id": self.session,
            "tool_name": "Bash", "tool_input": {"command": command},
            "tool_response": {"stdout": "ok", "stderr": "", "interrupted": False},
        })

    def memory(self, *argv):
        result = subprocess.run(
            [sys.executable, MEMORY, *argv], capture_output=True, text=True, env=self.env
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def failures_file(self):
        return os.path.join(self.tmp.name, "never-say-it-twice", self.session + ".failures.json")

    def stored(self):
        try:
            with open(self.failures_file(), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return []

    def all_session_files_text(self):
        folder = os.path.join(self.tmp.name, "never-say-it-twice")
        text = ""
        for name in os.listdir(folder) if os.path.isdir(folder) else []:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                text += f.read()
        return text

    # failure -> recovery -----------------------------------------------------

    def test_failure_then_success_injects_once(self):
        self.assertIsNone(self.failed(
            "python3 -m unittest",
            "Exit code 1\nTraceback (most recent call last):\nImportError: No module named 'app'",
        ))
        text = self.succeed("./run-tests.sh")
        self.assertIn("python3 -m unittest", text)
        self.assertIn("ImportError: No module named 'app'", text)
        self.assertIn("./run-tests.sh", text)
        self.assertIn("--kind lesson", text)
        self.assertIn("ignore", text)
        self.assertIsNone(self.succeed("./run-tests.sh"))  # shown only once
        self.assertEqual(self.stored(), [])

    def test_success_without_pending_failure_injects_nothing(self):
        self.assertIsNone(self.succeed("make build"))

    def test_looking_around_does_not_count_as_recovery(self):
        self.failed("make build", "Exit code 2\nmake: *** No rule to make target 'build'.")
        self.assertIsNone(self.succeed("ls -la"))
        self.assertIsNone(self.succeed("cat Makefile | grep build"))
        self.assertIn("make build", self.succeed("make all"))

    def test_keeps_only_last_five_failures_and_five_lines(self):
        for i in range(7):
            self.failed(f"step{i}", "Exit code 1\n" + "\n".join(f"line {n}" for n in range(9)))
        stored = self.stored()
        self.assertEqual([f["command"] for f in stored], [f"step{i}" for i in range(2, 7)])
        self.assertEqual(stored[-1]["error"], [f"line {n}" for n in range(4, 9)])

    # expected failures ---------------------------------------------------------

    def test_grep_without_match_is_not_a_failure(self):
        self.failed("grep -rn TODO src", "Exit code 1\n")
        self.failed("cd src && rg needle", "Exit code 1")
        self.failed("cat log.txt | grep ERROR", "Exit code 1")
        self.assertEqual(self.stored(), [])
        self.assertIsNone(self.succeed("make build"))

    def test_other_expected_failures_are_ignored(self):
        for command in (
            "test -f config.yml", "[ -d build ]", "diff a.txt b.txt", "cmp a b",
            "which pnpm", "command -v pnpm", "git diff --exit-code",
            f'python3 "{MEMORY}" retire r-12345678 --reason x',
        ):
            self.failed(command, "Exit code 1\nsomething")
        self.assertEqual(self.stored(), [])

    def test_grep_real_error_is_a_failure(self):
        self.failed("grep foo missing.txt", "Exit code 2\ngrep: missing.txt: No such file or directory")
        self.assertEqual(len(self.stored()), 1)

    def test_interrupt_is_not_a_failure(self):
        self.run_hook({
            "hook_event_name": "PostToolUseFailure", "session_id": self.session,
            "tool_name": "Bash", "tool_input": {"command": "sleep 100"},
            "error": "Interrupted", "is_interrupt": True,
        })
        self.assertEqual(self.stored(), [])

    # secrets -------------------------------------------------------------------

    def test_secret_in_error_and_command_is_not_stored(self):
        self.failed(
            "API_KEY=abc123 ./deploy.sh",
            "Exit code 1\nconnecting with API_KEY=abc123\nauth failed",
        )
        stored = self.stored()
        self.assertEqual(len(stored), 1)
        self.assertNotIn("abc123", self.all_session_files_text())
        self.assertIn("[REDACTED]", json.dumps(stored))
        self.assertNotIn("abc123", self.succeed("./deploy.sh --env staging"))

    # window ----------------------------------------------------------------------

    def test_failure_older_than_ten_minutes_does_not_count(self):
        self.failed("npm test", "Exit code 1\nmissing script: test")
        stored = self.stored()
        old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=11)
        stored[0]["time"] = old.isoformat(timespec="seconds")
        with open(self.failures_file(), "w", encoding="utf-8") as f:
            json.dump(stored, f)
        self.assertIsNone(self.succeed("pnpm test"))
        self.assertEqual(self.stored(), [])

    # lesson at the time of the error -------------------------------------------

    def test_failed_command_shows_matching_lesson(self):
        lesson = self.memory(
            "add", "--kind", "lesson",
            "--rule", "Run tests with ./run-tests.sh, not python3 -m unittest.",
            "--why", "plain unittest fails with ImportError because modules live in src/",
            "--source", "learned from a failed command on 2026-12-08: python3 -m unittest",
        )
        other = self.memory(
            "add", "--kind", "lesson", "--rule", "Build with make all, not make build.",
            "--why", "there is no build target",
        )
        decision = self.memory(
            "add", "--rule", "Never run python3 -m unittest on CI.", "--why", "slow",
        )
        text = self.failed(
            "python3 -m unittest discover -s tests",
            "Exit code 1\nImportError: No module named 'app'",
        )
        self.assertIn(lesson, text)
        self.assertIn("./run-tests.sh", text)
        self.assertNotIn(other, text)
        self.assertNotIn(decision, text)  # only lessons are shown here
        # Once per session.
        self.assertIsNone(self.failed("python3 -m unittest", "Exit code 1\nImportError"))

    def test_lesson_matches_same_program_and_main_arguments_only(self):
        lesson = self.memory(
            "add", "--kind", "lesson", "--rule", "Deploy with ./deploy.sh, not git push heroku.",
            "--why", "the push needs the build step first",
        )
        self.assertIsNone(self.failed("git status --short", "Exit code 128\nfatal: not a git repository"))
        self.assertIn(lesson, self.failed("git push heroku main", "Exit code 1\nrejected"))

    # memory.py --kind ------------------------------------------------------------

    def test_kind_on_add_supersede_list_and_session_start(self):
        decision = self.memory("add", "--rule", "Use pnpm.", "--why", "lockfile")
        lesson = self.memory(
            "add", "--kind", "lesson", "--rule", "Run make all.", "--why", "no build target"
        )
        listing = self.memory("list")
        self.assertIn(f"[{lesson}] Run make all.  (lesson)", listing)
        self.assertNotIn(f"[{decision}] Use pnpm.  (lesson)", listing)

        new = self.memory(
            "supersede", lesson, "--kind", "lesson", "--rule", "Run make release.",
            "--why", "all was renamed",
        )
        self.assertIn(f"[{new}] Run make release.  (lesson)", self.memory("list"))

        result = subprocess.run(
            [sys.executable, SESSION_START], input=json.dumps({"source": "startup"}),
            capture_output=True, text=True, env=self.env,
        )
        self.assertIn("Run make release. (lesson) Why:", result.stdout)
        self.assertIn("Use pnpm. Why:", result.stdout)

    def test_bad_kind_is_refused(self):
        result = subprocess.run(
            [sys.executable, MEMORY, "add", "--kind", "idea", "--rule", "x", "--why", "y"],
            capture_output=True, text=True, env=self.env,
        )
        self.assertNotEqual(result.returncode, 0)

    def test_bad_input_is_fail_open(self):
        result = subprocess.run(
            [sys.executable, HOOK], input="not json", capture_output=True, text=True, env=self.env,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
