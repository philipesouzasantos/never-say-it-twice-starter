"""Tests for memory.py and redact.py.

Run from the repository root:
    python3 -m unittest discover -s solution/tests -v
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

# Make memory.py and redact.py, which live in solution/scripts, importable.
SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
sys.path.insert(0, SCRIPTS)

import memory  # noqa: E402
from redact import redact  # noqa: E402

# FAKE secrets, built by concatenation: this way the text of this file
# does not look like a secret and the root ./check does not fail the test itself.
FAKE_GITHUB = "ghp_" + "A1b2C3d4" * 5          # 40 characters after ghp_
FAKE_ANTHROPIC = "sk-" + "ant-" + "x" * 30
FAKE_AWS = "AKIA" + "ABCDEFGHIJKLMNOP"
FAKE_PASSWORD = "hunter2-" + "donottell"
FAKE_URL_PASS = "s3cr3t" + "Passw0rd"
FAKE_BEARER = "eyJ" + "abc123" * 5
FAKE_KEY_BODY = "MIIEow" + "IBAAKCAQEA" * 3


class WithTempProject(unittest.TestCase):
    """Each test gets its own empty project in CLAUDE_PROJECT_DIR."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.old_env = os.environ.get("CLAUDE_PROJECT_DIR")
        os.environ["CLAUDE_PROJECT_DIR"] = self.folder.name
        self.rules_path = os.path.join(
            self.folder.name, ".claude", "never-say-it-twice", "rules.jsonl"
        )

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = self.old_env
        self.folder.cleanup()

    def run_cli(self, *argv):
        """Call memory.main() and return (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = memory.main(list(argv))
        return code, out.getvalue().strip(), err.getvalue()

    def files(self):
        """rules.jsonl and archive.jsonl, those that exist."""
        paths = (self.rules_path, os.path.join(os.path.dirname(self.rules_path), "archive.jsonl"))
        return [p for p in paths if os.path.exists(p)]

    def read_rules(self):
        """Every rule: archived ones (archive.jsonl) first, then active ones."""
        rules = []
        for path in reversed(self.files()):
            with open(path, encoding="utf-8") as f:
                rules += [json.loads(line) for line in f if line.strip()]
        return rules

    def read_raw(self):
        """Both files as they are on disk, without parsing the JSON."""
        text = ""
        for path in self.files():
            with open(path, encoding="utf-8") as f:
                text += f.read()
        return text


class TestAdd(WithTempProject):

    def test_add_writes_a_complete_rule(self):
        code, rule_id, _ = self.run_cli(
            "add", "--rule", "Do not touch src/legacy",
            "--why", "it will be rewritten in the redesign",
            "--who", "Ana", "--source", "leave legacy alone until the redesign",
            "--paths", "src/legacy/**, docs/*.md",
            "--expires", "branch_merged:redesign",
            "--enforce", r"rm\s+src/legacy",
        )
        self.assertEqual(code, 0)
        rules = self.read_rules()
        self.assertEqual(len(rules), 1)
        rule = rules[0]
        self.assertEqual(rule["id"], rule_id)
        self.assertTrue(rule_id.startswith("r-"))
        self.assertEqual(rule["rule"], "Do not touch src/legacy")
        self.assertEqual(rule["who"], "Ana")
        self.assertEqual(rule["paths"], ["src/legacy/**", "docs/*.md"])
        self.assertEqual(rule["expires"], {"type": "branch_merged", "value": "redesign"})
        self.assertEqual(rule["enforce"], r"rm\s+src/legacy")
        self.assertEqual(rule["status"], "active")
        self.assertEqual(rule["violations"], 0)
        self.assertTrue(rule["when"].endswith("+00:00"))  # UTC

    def test_add_without_paths_is_global_and_empty_who_uses_git(self):
        self.run_cli("add", "--rule", "r", "--why", "w")
        rule = self.read_rules()[0]
        self.assertEqual(rule["paths"], [])
        self.assertIsNone(rule["expires"])
        self.assertIsNone(rule["enforce"])
        self.assertEqual(rule["who"], memory.git_user_name())
        self.assertTrue(rule["who"])

    def test_add_appends_without_deleting(self):
        self.run_cli("add", "--rule", "one", "--why", "w")
        self.run_cli("add", "--rule", "two", "--why", "w")
        self.assertEqual([r["rule"] for r in self.read_rules()], ["one", "two"])

    def test_invalid_expires_writes_nothing(self):
        for bad in ("date:2026-13-40", "full_moon:yes", "date", "file_missing:"):
            code, _, err = self.run_cli("add", "--rule", "r", "--why", "w", "--expires", bad)
            self.assertEqual(code, 1, bad)
            self.assertIn("error", err)
        self.assertFalse(os.path.exists(self.rules_path))

    def test_invalid_enforce_writes_nothing(self):
        code, _, _ = self.run_cli("add", "--rule", "r", "--why", "w", "--enforce", "rm (")
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(self.rules_path))

    def test_block_edits_is_stored(self):
        self.run_cli("add", "--rule", "r", "--why", "w")
        self.run_cli("add", "--force", "--rule", "r", "--why", "w", "--paths", "src/legacy/**",
                     "--block-edits")
        first, second = self.read_rules()
        self.assertIs(first["block_edits"], False)
        self.assertIs(second["block_edits"], True)

    def test_block_edits_without_paths_writes_nothing(self):
        code, _, err = self.run_cli("add", "--rule", "r", "--why", "w", "--block-edits")
        self.assertEqual(code, 1)
        self.assertIn("--paths", err)
        self.assertFalse(os.path.exists(self.rules_path))

    def test_supersede_with_block_edits(self):
        _, old_id, _ = self.run_cli("add", "--rule", "r", "--why", "w")
        code, _, _ = self.run_cli("supersede", old_id, "--rule", "r2", "--why", "w",
                                  "--block-edits")
        self.assertEqual(code, 1)  # no --paths: usage error, old rule untouched
        self.assertEqual(self.read_rules()[0]["status"], "active")
        code, new_id, _ = self.run_cli("supersede", old_id, "--rule", "r2", "--why", "w",
                                       "--paths", "src/**", "--block-edits")
        self.assertEqual(code, 0)
        new = {r["id"]: r for r in self.read_rules()}[new_id]
        self.assertTrue(new["block_edits"])


class TestPathMatches(unittest.TestCase):

    def check(self, path, glob, expected):
        self.assertEqual(memory.path_matches(path, [glob]), expected, (path, glob))

    def test_double_star_crosses_folders(self):
        self.check("src/legacy/old.py", "src/legacy/**", True)
        self.check("src/legacy/a/b/c.py", "src/legacy/**", True)
        self.check("src/legacy", "src/legacy/**", True)
        self.check("src/app.py", "src/legacy/**", False)
        self.check("docs/a/b.md", "**/*.md", True)
        self.check("b.md", "**/*.md", True)

    def test_single_star_stays_in_one_folder(self):
        self.check("src/app.py", "src/*.py", True)
        self.check("src/legacy/old.py", "src/*.py", False)
        self.check("src/a.py", "src/?.py", True)

    def test_plain_folder_covers_its_contents(self):
        self.check("src/legacy/old.py", "src/legacy", True)
        self.check("src/legacy/old.py", "./src/legacy/", True)
        self.check("src/legacyx/old.py", "src/legacy", False)
        # "[" has no special meaning: a plain folder name that contains it.
        self.check("src/[old]/a.py", "src/[old]", True)
        self.check("src/o/a.py", "src/[old]", False)

    def test_no_globs_matches_nothing(self):
        self.assertFalse(memory.path_matches("src/app.py", []))


class TestSupersedeAndRetire(WithTempProject):

    def test_supersede_marks_the_old_rule_and_does_not_delete_it(self):
        _, old_id, _ = self.run_cli("add", "--rule", "use tabs", "--why", "old standard")
        code, new_id, _ = self.run_cli(
            "supersede", old_id, "--rule", "use 4 spaces", "--why", "team decided"
        )
        self.assertEqual(code, 0)
        rules = {r["id"]: r for r in self.read_rules()}
        self.assertEqual(len(rules), 2)  # nothing was deleted
        self.assertEqual(rules[old_id]["status"], "superseded")
        self.assertEqual(rules[old_id]["superseded_by"], new_id)
        self.assertEqual(rules[old_id]["rule"], "use tabs")
        self.assertEqual(rules[new_id]["status"], "active")
        self.assertEqual(rules[new_id]["supersedes"], old_id)

    def test_supersede_of_missing_id_fails(self):
        self.run_cli("add", "--rule", "r", "--why", "w")
        code, _, err = self.run_cli("supersede", "r-missing", "--rule", "x", "--why", "y")
        self.assertEqual(code, 1)
        self.assertIn("r-missing", err)
        self.assertEqual(len(self.read_rules()), 1)

    def test_supersede_of_already_superseded_rule_fails(self):
        _, old_id, _ = self.run_cli("add", "--rule", "r", "--why", "w")
        self.run_cli("supersede", old_id, "--rule", "r2", "--why", "w")
        code, _, _ = self.run_cli("supersede", old_id, "--rule", "r3", "--why", "w")
        self.assertEqual(code, 1)

    def test_retire_records_reason(self):
        _, rule_id, _ = self.run_cli("add", "--rule", "r", "--why", "w")
        code, _, _ = self.run_cli("retire", rule_id, "--reason", "the redesign shipped")
        self.assertEqual(code, 0)
        rule = self.read_rules()[0]
        self.assertEqual(rule["status"], "retired")
        self.assertEqual(rule["retired_reason"], "the redesign shipped")
        self.assertIn("retired_at", rule)

    def test_list_shows_only_active_and_all_shows_every_rule(self):
        _, first, _ = self.run_cli("add", "--rule", "rule one", "--why", "w")
        self.run_cli("add", "--rule", "rule two", "--why", "w")
        self.run_cli("retire", first, "--reason", "done")
        _, out, _ = self.run_cli("list")
        self.assertNotIn("rule one", out)
        self.assertIn("rule two", out)
        _, out, _ = self.run_cli("list", "--all")
        self.assertIn("rule one", out)
        self.assertIn("retired", out)


class TestSecretsNeverReachTheDisk(WithTempProject):
    """The most important test: no secret may be stored."""

    def test_fake_token_in_every_field_never_reaches_the_disk(self):
        url = "https://" + "admin:" + FAKE_URL_PASS + "@db.example.com/app"
        _, rule_id, _ = self.run_cli(
            "add",
            "--rule", f"Use the token {FAKE_GITHUB} only in CI",
            "--why", f"the key {FAKE_ANTHROPIC} belongs to the paid account",
            "--who", f"Ana {FAKE_AWS}",
            "--source", f"API_KEY={FAKE_PASSWORD} and the database at {url}",
            "--paths", f"src/{FAKE_GITHUB}/**",
            "--expires", f"file_missing:{FAKE_GITHUB}.txt",
            "--enforce", f"curl .*{FAKE_ANTHROPIC}",
        )
        self.run_cli("retire", rule_id, "--reason", f"SENHA={FAKE_PASSWORD}")

        raw = self.read_raw()
        for secret in (FAKE_GITHUB, FAKE_ANTHROPIC, FAKE_AWS, FAKE_PASSWORD, FAKE_URL_PASS):
            self.assertNotIn(secret, raw)
        self.assertIn("[REDACTED]", raw)
        # The rest of the text stays useful.
        self.assertIn("only in CI", raw)
        self.assertIn("db.example.com", raw)

    def test_supersede_also_redacts(self):
        _, old, _ = self.run_cli("add", "--rule", "r", "--why", "w")
        self.run_cli("supersede", old, "--rule", "r2", "--why", f"TOKEN={FAKE_PASSWORD}")
        self.assertNotIn(FAKE_PASSWORD, self.read_raw())

    def test_real_cli_does_not_store_secret(self):
        """Runs the script the way a person would, in another process."""
        env = dict(os.environ, CLAUDE_PROJECT_DIR=self.folder.name)
        script = os.path.join(SCRIPTS, "memory.py")
        result = subprocess.run(
            [sys.executable, script, "add", "--rule", f"token {FAKE_GITHUB}", "--why", "w"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(FAKE_GITHUB, self.read_raw())
        listing = subprocess.run(
            [sys.executable, script, "list"], capture_output=True, text=True, env=env
        )
        self.assertIn("[REDACTED]", listing.stdout)


class TestRedact(unittest.TestCase):
    """redact() on its own, pattern by pattern."""

    def assertRedacted(self, text, secret):
        clean = redact(text)
        self.assertNotIn(secret, clean)
        self.assertIn("[REDACTED]", clean)
        return clean

    def test_known_tokens(self):
        for secret in (
            FAKE_GITHUB,
            FAKE_ANTHROPIC,
            FAKE_AWS,
            "github_pat_" + "B" * 40,
            "npm_" + "c" * 36,
            "xoxb-" + "1234567890-abc",
        ):
            self.assertRedacted(f"use {secret} here", secret)

    def test_bearer_keeps_the_word(self):
        clean = self.assertRedacted(f"Authorization: Bearer {FAKE_BEARER}", FAKE_BEARER)
        self.assertIn("Bearer [REDACTED]", clean)

    def test_whole_private_key(self):
        block = (
            "-----BEGIN RSA " + "PRIVATE KEY-----\n" + FAKE_KEY_BODY
            + "\n-----END RSA " + "PRIVATE KEY-----"
        )
        clean = self.assertRedacted(f"before\n{block}\nafter", FAKE_KEY_BODY)
        self.assertEqual(clean, "before\n[REDACTED]\nafter")

    def test_truncated_private_key(self):
        self.assertRedacted("-----BEGIN " + "PRIVATE KEY-----\n" + FAKE_KEY_BODY, FAKE_KEY_BODY)

    def test_url_with_user_and_password(self):
        url = "postgres://" + "app:" + FAKE_URL_PASS + "@localhost:5432/db"
        clean = self.assertRedacted(url, FAKE_URL_PASS)
        self.assertEqual(clean, "postgres://[REDACTED]@localhost:5432/db")

    def test_assignments(self):
        for text in (
            f"SENHA={FAKE_PASSWORD}",  # Portuguese for "password": still caught
            f"DB_PASSWORD = {FAKE_PASSWORD}",
            f"export GITHUB_TOKEN='{FAKE_PASSWORD}'",
            f'"api_key": "{FAKE_PASSWORD}"',
            f"client_secret: {FAKE_PASSWORD}",
        ):
            clean = self.assertRedacted(text, FAKE_PASSWORD)
            self.assertNotIn("donottell", clean, text)

    def test_plain_text_is_unchanged(self):
        text = "Do not touch src/legacy until the redesign; see https://example.com/docs"
        self.assertEqual(redact(text), text)

    def test_none(self):
        self.assertIsNone(redact(None))


if __name__ == "__main__":
    unittest.main()
