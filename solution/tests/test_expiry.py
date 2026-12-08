"""Tests for rules that end by themselves (--expires) and the hooks that end them.

Run from the repository root:
    python3 -m unittest discover -s solution/tests -v
"""
import datetime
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
AFTER_GIT = os.path.join(PLUGIN_ROOT, "hooks", "after_git.py")

OLD = "2020-01-01T12:00:00+00:00"  # commits made before the rule
RULE_TIME = "2025-01-01T12:00:00+00:00"  # when the rules in these tests were recorded


class ExpiryTestCase(unittest.TestCase):
    """Each test gets an empty project that is a git repository on main."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.project = os.path.realpath(self.folder.name)
        tmp = os.path.join(self.project, ".tmp")
        os.makedirs(tmp)
        self.env = dict(
            os.environ, CLAUDE_PROJECT_DIR=self.project, CLAUDE_PLUGIN_ROOT=PLUGIN_ROOT,
            TMPDIR=tmp, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
            GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.com",
            GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.com",
        )
        self.rules_path = os.path.join(self.project, ".claude", "never-say-it-twice", "rules.jsonl")
        self.git("init", "-q", "-b", "main")
        self.commit("README.md", "start", date=OLD)

    def tearDown(self):
        self.folder.cleanup()

    def git(self, *args, date=None):
        env = dict(self.env)
        if date:
            env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
        result = subprocess.run(["git", "-C", self.project, *args],
                                capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def commit(self, name, text, date=None):
        with open(os.path.join(self.project, name), "a", encoding="utf-8") as f:
            f.write(text + "\n")
        self.git("add", name)
        self.git("commit", "-q", "-m", f"Change {name}", date=date)
        return self.git("rev-parse", "--short", "HEAD")

    def memory(self, *argv, env=None, expect=0):
        result = subprocess.run([sys.executable, MEMORY, *argv],
                                capture_output=True, text=True, env=env or self.env)
        self.assertEqual(result.returncode, expect, result.stderr)
        return result.stdout.strip()

    def add_rule(self, expires, *extra):
        """A rule with --expires, recorded at RULE_TIME."""
        rule_id = self.memory("add", "--rule", "Do not touch src/legacy", "--why", "redesign",
                              "--expires", expires, "--force", *extra)
        self.set_field(rule_id, "when", RULE_TIME)
        return rule_id

    def read_rules(self):
        """Every rule, active (rules.jsonl) and archived (archive.jsonl)."""
        rules = []
        for path in (self.rules_path, os.path.join(os.path.dirname(self.rules_path), "archive.jsonl")):
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    rules += [json.loads(line) for line in f if line.strip()]
        return {r["id"]: r for r in rules}

    def set_field(self, rule_id, field, value):
        """Change a field of an active rule in rules.jsonl."""
        with open(self.rules_path, encoding="utf-8") as f:
            rules = [json.loads(line) for line in f if line.strip()]
        for rule in rules:
            if rule["id"] == rule_id:
                rule[field] = value
        with open(self.rules_path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in rules)

    def session_start(self, env=None):
        result = subprocess.run(
            [sys.executable, SESSION_START], input=json.dumps({"source": "startup"}),
            capture_output=True, text=True, env=env or self.env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def status(self, rule_id):
        return self.read_rules()[rule_id]["status"]


class TestBranchMerged(ExpiryTestCase):

    def make_branch(self, date=OLD, main="main"):
        self.git("checkout", "-q", "-b", "redesign")
        tip = self.commit("new.py", "redesign work", date=date)
        self.git("checkout", "-q", main)
        return tip

    def test_merged_branch_ends_the_rule(self):
        self.make_branch()
        rule_id = self.add_rule("branch_merged:redesign")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'redesign'", "redesign")
        merge = self.git("rev-parse", "--short", "HEAD")
        out = self.session_start()
        reason = f"branch redesign was merged into main in commit {merge}"
        self.assertIn(
            f"Rule {rule_id} ended: {reason}. It no longer applies; tell the user if it comes up.",
            out,
        )
        rule = self.read_rules()[rule_id]
        self.assertEqual((rule["status"], rule["expired_reason"]), ("expired", reason))
        self.assertIn("expired_at", rule)
        self.assertNotIn("Do not touch src/legacy", out.split("ended:")[0].split("\n")[-1])

    def test_unmerged_branch_keeps_the_rule(self):
        self.make_branch()
        rule_id = self.add_rule("branch_merged:redesign")
        out = self.session_start()
        self.assertNotIn("ended", out)
        self.assertEqual(self.status(rule_id), "active")

    def test_a_branch_just_created_from_main_is_not_merged(self):
        self.git("branch", "redesign")  # no work of its own: already "in" main
        rule_id = self.add_rule("branch_merged:redesign")
        self.commit("other.py", "more work on main")
        self.session_start()
        self.assertEqual(self.status(rule_id), "active")

    def test_fast_forward_merge_names_the_branch_tip(self):
        rule_id = self.add_rule("branch_merged:redesign")
        tip = self.make_branch(date=None)  # work done after the rule was recorded
        self.git("merge", "-q", "--ff-only", "redesign")
        self.session_start()
        self.assertEqual(self.read_rules()[rule_id]["expired_reason"],
                         f"branch redesign was merged into main in commit {tip}")

    def test_deleted_branch_is_found_by_its_merge_commit(self):
        self.make_branch()
        rule_id = self.add_rule("branch_merged:redesign")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'redesign'", "redesign")
        merge = self.git("rev-parse", "--short", "HEAD")
        self.git("branch", "-q", "-D", "redesign")
        self.session_start()
        reason = self.read_rules()[rule_id]["expired_reason"]
        self.assertTrue(reason.startswith(f"branch redesign was merged into main in commit {merge}"), reason)

    def test_deleted_branch_without_a_merge_keeps_the_rule(self):
        self.make_branch()
        rule_id = self.add_rule("branch_merged:redesign")
        self.git("branch", "-q", "-D", "redesign")
        self.commit("x.py", "Merge branch 'redesign-old' is not a merge commit")
        self.session_start()
        self.assertEqual(self.status(rule_id), "active")

    def test_master_is_a_main_branch_too(self):
        self.git("branch", "-q", "-m", "main", "master")
        self.make_branch(main="master")
        rule_id = self.add_rule("branch_merged:redesign")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'redesign'", "redesign")
        self.session_start()
        self.assertIn("merged into master", self.read_rules()[rule_id]["expired_reason"])

    def test_without_git_the_rule_stays_active(self):
        self.make_branch()
        rule_id = self.add_rule("branch_merged:redesign")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'redesign'", "redesign")
        empty = os.path.join(self.project, ".tmp", "no-git")
        os.makedirs(empty)
        out = self.session_start(env=dict(self.env, PATH=empty))
        self.assertIn("To record a new decision", out)
        self.assertEqual(self.status(rule_id), "active")

    def test_git_merge_mid_session_ends_the_rule(self):
        self.make_branch()
        rule_id = self.add_rule("branch_merged:redesign")
        self.git("merge", "-q", "--no-ff", "-m", "Merge branch 'redesign'", "redesign")

        def after(command):
            payload = {"hook_event_name": "PostToolUse", "cwd": self.project,
                       "tool_name": "Bash", "tool_input": {"command": command},
                       "tool_response": {}}
            result = subprocess.run([sys.executable, AFTER_GIT], input=json.dumps(payload),
                                    capture_output=True, text=True, env=self.env)
            self.assertEqual((result.returncode, result.stderr), (0, ""))
            return result.stdout

        self.assertEqual(after("ls -la"), "")  # not a git command: nothing checked
        self.assertEqual(after('echo "git merge"'), "")
        self.assertEqual(self.status(rule_id), "active")
        out = json.loads(after("cd . && git merge redesign"))["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUse")
        self.assertIn(f"Rule {rule_id} ended: branch redesign was merged into main", out["additionalContext"])
        self.assertEqual(self.status(rule_id), "expired")
        self.assertEqual(after("git status"), "")  # already ended: said once


class TestOtherConditions(ExpiryTestCase):

    def test_past_date_ends_and_today_does_not(self):
        today = datetime.date.today()
        past = self.add_rule(f"date:{today - datetime.timedelta(days=1)}")
        current = self.add_rule(f"date:{today}")
        future = self.add_rule(f"date:{today + datetime.timedelta(days=3)}")
        self.session_start()
        self.assertEqual(self.read_rules()[past]["expired_reason"],
                         f"its end date {today - datetime.timedelta(days=1)} has passed")
        self.assertEqual(self.status(current), "active")  # "until Friday" holds on Friday
        self.assertEqual(self.status(future), "active")

    def test_file_exists_and_file_missing(self):
        appears = self.add_rule("file_exists:src/new_api.py")
        goes = self.add_rule("file_missing:old_api.py")
        self.commit("old_api.py", "old")
        self.session_start()
        self.assertEqual(self.status(appears), "active")
        self.assertEqual(self.status(goes), "active")
        os.makedirs(os.path.join(self.project, "src"))
        open(os.path.join(self.project, "src", "new_api.py"), "w").close()
        os.remove(os.path.join(self.project, "old_api.py"))
        self.session_start()
        rules = self.read_rules()
        self.assertEqual(rules[appears]["expired_reason"], "src/new_api.py now exists")
        self.assertEqual(rules[goes]["expired_reason"], "old_api.py no longer exists")

    def test_tag_exists(self):
        rule_id = self.add_rule("tag_exists:v2.0")
        self.git("tag", "v1.0")
        self.session_start()
        self.assertEqual(self.status(rule_id), "active")
        self.git("tag", "-a", "v2.0", "-m", "release")
        head = self.git("rev-parse", "--short=7", "HEAD")
        self.session_start()
        self.assertEqual(self.read_rules()[rule_id]["expired_reason"],
                         f"tag v2.0 now exists (commit {head})")

    def test_new_types_are_accepted_and_bad_ones_refused(self):
        for value in ("file_exists:src/a.py", "tag_exists:v1"):
            rule_id = self.memory("add", "--rule", "r", "--why", "w", "--expires", value, "--force")
            kind, _, val = value.partition(":")
            self.assertEqual(self.read_rules()[rule_id]["expires"], {"type": kind, "value": val})
        self.memory("add", "--rule", "r", "--why", "w", "--expires", "tag_gone:v1", expect=1)

    def test_list_shows_why_a_rule_ended(self):
        rule_id = self.add_rule("file_exists:README.md")
        self.session_start()
        out = self.memory("list", "--all")
        self.assertIn(f"[{rule_id}] Do not touch src/legacy  (expired)", out)
        self.assertIn("expired: README.md now exists (at ", out)
        self.assertEqual(self.memory("list"), "No active rules.")


class TestGuard(ExpiryTestCase):

    def guard(self, tool, **tool_input):
        payload = {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": self.project,
                   "tool_name": tool, "tool_input": tool_input}
        result = subprocess.run([sys.executable, GUARD], input=json.dumps(payload),
                                capture_output=True, text=True, env=self.env)
        return result.returncode, result.stdout, result.stderr

    def test_an_expired_command_rule_does_not_block(self):
        yesterday = datetime.date.today() - datetime.timedelta(days=1)
        rule_id = self.add_rule(f"date:{yesterday}", "--enforce", r"\bnpm\b")
        code, out, err = self.guard("Bash", command="npm install")
        self.assertEqual((code, err), (0, ""))
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn(f"Rule {rule_id} ended: its end date {yesterday} has passed.", context)
        self.assertEqual(self.status(rule_id), "expired")
        self.assertEqual(self.read_rules()[rule_id]["violations"], 0)

    def test_a_rule_that_still_holds_blocks(self):
        rule_id = self.add_rule(f"date:{datetime.date.today()}", "--enforce", r"\bnpm\b")
        code, _, err = self.guard("Bash", command="npm install")
        self.assertEqual(code, 2)
        self.assertIn(rule_id, err)
        self.assertNotIn("ended", err)

    def test_an_expired_path_rule_is_neither_blocked_nor_shown(self):
        rule_id = self.add_rule("tag_exists:redesign-done", "--paths", "src/legacy/**",
                                "--block-edits")
        path = os.path.join(self.project, "src", "legacy", "old.py")
        self.assertEqual(self.guard("Edit", file_path=path)[0], 2)
        self.git("tag", "redesign-done")
        code, out, err = self.guard("Edit", file_path=path)
        self.assertEqual((code, err), (0, ""))
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn(f"Rule {rule_id} ended: tag redesign-done now exists", context)
        self.assertNotIn("Project rules for", context)

    def test_rules_without_expires_never_run_git(self):
        self.memory("add", "--rule", "Use pnpm", "--why", "lockfile", "--enforce", r"\bnpm\b")
        empty = os.path.join(self.project, ".tmp", "no-git")
        os.makedirs(empty)
        payload = {"cwd": self.project, "tool_name": "Bash", "tool_input": {"command": "npm ci"}}
        result = subprocess.run([sys.executable, GUARD], input=json.dumps(payload),
                                capture_output=True, text=True, env=dict(self.env, PATH=empty))
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
