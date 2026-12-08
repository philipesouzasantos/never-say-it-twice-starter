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
        self.tmp = os.path.join(self.project, "tmp")
        os.makedirs(self.tmp)
        self.env = dict(
            os.environ, CLAUDE_PROJECT_DIR=self.project, CLAUDE_PLUGIN_ROOT=PLUGIN_ROOT,
            TMPDIR=self.tmp,  # the shown-rules state goes here, not in the real /tmp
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
        """Every rule, active (rules.jsonl) and archived (archive.jsonl)."""
        rules = []
        for path in (self.rules_path, os.path.join(os.path.dirname(self.rules_path), "archive.jsonl")):
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    rules += [json.loads(line) for line in f if line.strip()]
        return {r["id"]: r for r in rules}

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

    def test_enforce_ignores_quoted_text_and_heredocs(self):
        self.add_npm_rule()
        for command in (
            'git commit -m "remove npm references"',
            "git commit -m 'no npm here'",
            "cat > notes.md <<'EOF'\nWe use pnpm, no npm.\nEOF",
            "cat <<EOF\nno npm\nEOF\nls",
            "git commit -F - <<-EOF\n\tno npm\n\tEOF",
            "git commit -m \"$(cat <<'EOF'\nDrop npm (use pnpm)\nEOF\n)\"",
            "grep -rn 'npm' src | wc -l",
            "echo done # npm is gone",
        ):
            with self.subTest(command=command):
                code, err = self.guard("Bash", command=command)
                self.assertEqual((code, err), (0, ""))

    def test_enforce_checks_what_runs(self):
        self.add_npm_rule()
        for command in (
            "npm install",
            "echo $(npm -v)",
            'echo "$(npm -v)"',
            "echo `npm -v`",
            'git commit -m "x" && npm publish',
            "ls | npm ci",
            "true; npm test",
            "true || npm test",
            "cat <<EOF\n$(npm -v)\nEOF",
            "cat <<'EOF'\nno npm\nEOF\nnpm install",
            "echo $((1<<2))\nnpm install",
            "bash -c 'npm install'",
            'sudo sh -c "npm install"',
            "eval 'npm install'",
            'echo "unclosed npm',
        ):
            with self.subTest(command=command):
                self.assertEqual(self.guard("Bash", command=command)[0], 2)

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


class TestBashOnProtectedPaths(GuardTestCase):
    """block_edits rules also cover Bash: writing is blocked, reading is not."""

    def setUp(self):
        super().setUp()
        self.add_legacy_rule()
        os.makedirs(os.path.dirname(self.legacy_file()))
        with open(self.legacy_file(), "w", encoding="utf-8") as f:
            f.write("x = 1\n")

    def assertBlocked(self, command):
        code, err = self.guard("Bash", command=command)
        self.assertEqual(code, 2, f"not blocked: {command}")
        return err

    def assertAllowed(self, command):
        code, err = self.guard("Bash", command=command)
        self.assertEqual((code, err), (0, ""), f"blocked: {command}")

    def test_writes_are_blocked(self):
        for command in (
            "sed -i 's/1/2/' src/legacy/old.py",
            "echo x > src/legacy/old.py",
            "echo x >> src/legacy/old.py",
            "rm src/legacy/old.py",
            "mv src/legacy/old.py /tmp/",
            "rm -rf src/legacy",
            "rm -rf src",
            "cat src/legacy/old.py | tee src/legacy/old.py",
            "ls && sed -i 's/1/2/' src/legacy/old.py",
            "find src/legacy -name '*.py' -delete",
            "find src/legacy -exec rm {} ;",
            "grep x src/legacy/old.py > out.txt",
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_absolute_paths_and_globs_are_blocked(self):
        for command in (
            f"sed -i 's/1/2/' {self.legacy_file()}",
            "rm src/legacy/*.py",
            "rm src/*/old.py",
            "sed --in-place=.bak s/1/2/ src/legacy/old.py",
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_reads_are_allowed(self):
        for command in (
            "cat src/legacy/old.py",
            "grep x src/legacy/old.py",
            "git log src/legacy",
            "git diff -- src/legacy/old.py | head -5",
            "find src/legacy -name '*.py'",
            "ls src/legacy && wc -l src/legacy/old.py",
            "rg x src/legacy/*.py",
        ):
            with self.subTest(command=command):
                self.assertAllowed(command)

    def test_writes_elsewhere_are_allowed(self):
        for command in (
            "sed -i 's/1/2/' src/app.py",
            "echo x > notes.txt",
            "rm -rf /tmp/build",
        ):
            with self.subTest(command=command):
                self.assertAllowed(command)

    def test_sed_without_in_place_is_read_only(self):
        for command in (
            "sed -n '1,5p' src/legacy/old.py",
            "sed -e 's/1/2/' src/legacy/old.py | head",
            "sed -n p src/legacy/old.py | wc -l",
        ):
            with self.subTest(command=command):
                self.assertAllowed(command)
        for command in (
            "sed -i.bak 's/1/2/' src/legacy/old.py",
            "sed -Ei 's/1/2/' src/legacy/old.py",
            "sed -n --in-place p src/legacy/old.py",
            "sed -n p src/legacy/old.py > src/legacy/new.py",
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_redirect_to_dev_null_is_not_a_write(self):
        for command in (
            "grep x src/legacy/old.py 2>/dev/null",
            "cat src/legacy/old.py >/dev/null",
            "ls src/legacy > /dev/null 2>/dev/null && head src/legacy/old.py",
            "grep -r x src/legacy &>/dev/null",
        ):
            with self.subTest(command=command):
                self.assertAllowed(command)
        for command in (
            "cat src/legacy/old.py 2>/dev/null > src/legacy/new.py",
            "grep x src/app.py > src/legacy/old.py 2>/dev/null",
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_file_descriptor_redirects_are_not_writes(self):
        for command in (
            "head src/legacy/old.py 2>&1",
            "cat src/legacy/old.py >&2",
            "cat src/legacy/old.py 2>&-",
            "grep -n x src/legacy/old.py 2>&1 | head",
            "head src/app.py; echo ---; ls src/legacy",
            "echo src/legacy/old.py",
            "printf '%s\\n' src/legacy/old.py",
        ):
            with self.subTest(command=command):
                self.assertAllowed(command)
        for command in (
            "cat src/app.py 2> src/legacy/err.log",
            "cat src/app.py &> src/legacy/f",
            "cat src/app.py >& src/legacy/f",
            "head src/legacy/old.py 2>&1 > src/legacy/copy.py",
            "echo x > src/legacy/old.py",
            "printf x >> src/legacy/old.py",
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_message_explains_any_route_breaks_the_rule(self):
        err = self.assertBlocked("sed -i 's/1/2/' src/legacy/old.py")
        self.assertIn("src/legacy/old.py", err)
        self.assertIn("Do not touch src/legacy", err)
        self.assertIn("by any route breaks the rule", err)
        self.assertIn("Bash", err)
        self.assertIn("Do not work around this block", err)

    def test_block_counts_a_violation(self):
        rule_id = next(iter(self.read_rules()))
        self.assertBlocked("rm src/legacy/old.py")
        self.assertEqual(self.read_rules()[rule_id]["violations"], 1)

    def test_corrupt_rules_file_allows(self):
        with open(self.rules_path, "a", encoding="utf-8") as f:
            f.write("{this is not json\n")
        self.assertAllowed("rm src/legacy/old.py")


class TestPluginIsNeverBlocked(GuardTestCase):
    """The plugin's own memory.py always passes, even when it names a
    protected path or a word an enforce regex forbids."""

    def setUp(self):
        super().setUp()
        self.legacy_id = self.add_legacy_rule()
        self.npm_id = self.add_npm_rule()

    def assertAllowed(self, command):
        code, err = self.guard("Bash", command=command)
        self.assertEqual((code, err), (0, ""), f"blocked: {command}")

    def assertBlocked(self, command):
        code, err = self.guard("Bash", command=command)
        self.assertEqual(code, 2, f"not blocked: {command}")

    def test_memory_commands_pass(self):
        for command in (
            f'python3 "{MEMORY}" add --rule "Leave old code" --why "redesign" '
            '--paths "src/legacy/**" --block-edits',
            f'python3 "{MEMORY}" supersede {self.legacy_id} --rule "Never touch '
            'src/legacy" --why "x" --paths src/legacy --block-edits',
            f'python3 "{MEMORY}" retire {self.legacy_id} --reason "src/legacy was removed"',
            f'python3 "{MEMORY}" add --rule "Use pnpm, not npm" --why "lockfile" '
            r'--enforce "\bnpm\b"',
            f'python3 -I {MEMORY} retire {self.npm_id} --reason "we use npm again"',
            f'CLAUDE_PROJECT_DIR=. python3 "{MEMORY}" list --all 2>/dev/null',
            f'"{MEMORY}" retire {self.legacy_id} --reason "src/legacy is gone"',
            f'python3 "$CLAUDE_PLUGIN_ROOT/scripts/memory.py" retire {self.npm_id} '
            '--reason "npm is fine"',
        ):
            with self.subTest(command=command):
                self.assertAllowed(command)

    def test_the_message_retire_command_passes(self):
        _, err = self.guard("Bash", command="rm src/legacy/old.py")
        retire = next(l.strip() for l in err.splitlines() if " retire " in l)
        retire = retire.replace("<what the person said>", "src/legacy was merged")
        self.assertAllowed(retire)

    def test_the_rest_of_the_command_is_still_checked(self):
        for command in (
            f'python3 "{MEMORY}" list && rm -rf src/legacy',
            f'python3 "{MEMORY}" list; npm install',
            f'python3 "{MEMORY}" list > src/legacy/rules.txt',
            f'python3 "{MEMORY}" retire {self.legacy_id} --reason "$(rm -rf src/legacy)"',
            "python3 other/memory.py add --paths src/legacy/** ; rm src/legacy/old.py",
            "python3 -c 'open(\"src/legacy/old.py\", \"w\")'",
        ):
            with self.subTest(command=command):
                self.assertBlocked(command)

    def test_another_memory_py_is_not_the_plugin(self):
        self.assertBlocked("python3 tools/memory.py add --paths src/legacy/**")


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


class TestAllowOnce(GuardTestCase):
    """memory.py allow-once lets one blocked call through, once."""

    def setUp(self):
        super().setUp()
        self.legacy_id = self.add_legacy_rule()
        self.npm_id = self.add_npm_rule()

    def run_hook(self, tool, **tool_input):
        """Run the hook; return (exit code, stdout, stderr)."""
        payload = {"cwd": self.project, "tool_name": tool, "tool_input": tool_input}
        result = subprocess.run(
            [sys.executable, HOOK], input=json.dumps(payload),
            capture_output=True, text=True, env=self.env,
        )
        return result.returncode, result.stdout, result.stderr

    def allow_once(self, rule_id, reason="Ana said: just do it this time"):
        return self.memory("allow-once", rule_id, "--reason", reason)

    def exceptions(self, rule_id):
        return self.read_rules()[rule_id].get("exceptions") or []

    def edit(self):
        return self.run_hook("Edit", file_path=self.legacy_file(),
                             old_string="a", new_string="b")

    def test_an_edit_passes_once(self):
        self.assertIn("one action allowed", self.allow_once(self.legacy_id))
        code, out, err = self.edit()
        self.assertEqual((code, err), (0, ""))
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn(f"Allowed once by an exception to rule {self.legacy_id}, approved by ", context)
        self.assertIn("'Ana said: just do it this time'", context)
        self.assertIn("The exception is now used up and the rule still applies.", context)
        self.assertNotIn("permissionDecision", out)
        [exception] = self.exceptions(self.legacy_id)
        self.assertTrue(exception["used"])
        self.assertEqual(exception["used_on"], "src/legacy/old.py")
        self.assertIn("used_at", exception)
        self.assertEqual(self.read_rules()[self.legacy_id]["violations"], 0)
        # Used up: the next edit is blocked again and counted.
        self.assertEqual(self.edit()[0], 2)
        self.assertEqual(self.read_rules()[self.legacy_id]["violations"], 1)

    def test_a_command_passes_once(self):
        self.allow_once(self.npm_id)
        self.assertEqual(self.run_hook("Bash", command="npm install")[0], 0)
        self.assertEqual(self.exceptions(self.npm_id)[0]["used_on"], "npm install")
        self.assertEqual(self.run_hook("Bash", command="npm install")[0], 2)

    def test_one_exception_per_call(self):
        self.allow_once(self.npm_id)
        self.allow_once(self.npm_id)
        self.assertEqual(self.run_hook("Bash", command="npm ci")[0], 0)
        self.assertEqual([e["used"] for e in self.exceptions(self.npm_id)], [True, False])
        self.assertEqual(self.run_hook("Bash", command="npm ci")[0], 0)
        self.assertEqual(self.run_hook("Bash", command="npm ci")[0], 2)

    def set_exception_time(self, rule_id, minutes_ago):
        import datetime
        when = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=minutes_ago)
        with open(self.rules_path, encoding="utf-8") as f:
            rules = [json.loads(line) for line in f if line.strip()]
        for rule in rules:
            for exception in rule.get("exceptions") or []:
                if rule["id"] == rule_id:
                    exception["when"] = when.isoformat(timespec="seconds")
        with open(self.rules_path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in rules)

    def test_an_expired_exception_blocks(self):
        self.allow_once(self.legacy_id)
        self.set_exception_time(self.legacy_id, 31)
        self.assertEqual(self.edit()[0], 2)
        self.assertFalse(self.exceptions(self.legacy_id)[0]["used"])  # kept as history

    def test_an_exception_within_30_minutes_passes(self):
        self.allow_once(self.legacy_id)
        self.set_exception_time(self.legacy_id, 29)
        self.assertEqual(self.edit()[0], 0)

    def test_no_exception_is_used_while_another_rule_still_blocks(self):
        install_id = self.memory("add", "--rule", "No installs", "--why", "frozen deps",
                                 "--enforce", r"\binstall\b")
        self.allow_once(self.npm_id)
        code, _, err = self.run_hook("Bash", command="npm install")
        self.assertEqual(code, 2)
        self.assertIn(install_id, err)
        self.assertFalse(self.exceptions(self.npm_id)[0]["used"])
        # With an exception for both rules, the call goes through.
        self.allow_once(install_id)
        self.assertEqual(self.run_hook("Bash", command="npm install")[0], 0)
        self.assertTrue(self.exceptions(self.npm_id)[0]["used"])
        self.assertTrue(self.exceptions(install_id)[0]["used"])

    def test_refused_for_inactive_or_non_blocking_rules(self):
        self.memory("retire", self.legacy_id, "--reason", "rewritten")
        plain_id = self.memory("add", "--rule", "Use tabs", "--why", "linter")
        for rule_id, message in ((self.legacy_id, "is not active"),
                                 (plain_id, "blocks nothing"),
                                 ("r-00000000", "not found")):
            with self.subTest(rule_id=rule_id):
                result = subprocess.run(
                    [sys.executable, MEMORY, "allow-once", rule_id, "--reason", "x"],
                    capture_output=True, text=True, env=self.env,
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
        self.assertNotIn("exceptions", self.read_rules()[plain_id])

    def test_allow_once_changes_nothing_else(self):
        before = self.read_rules()
        self.allow_once(self.npm_id)
        after = self.read_rules()
        [exception] = after[self.npm_id].pop("exceptions")
        self.assertEqual(after, before)
        self.assertEqual(set(exception), {"reason", "who", "when", "used"})
        self.assertIs(exception["used"], False)

    def test_list_shows_each_exception_status(self):
        self.allow_once(self.npm_id, "first")
        self.allow_once(self.npm_id, "second")
        self.run_hook("Bash", command="npm ci")  # uses "first"
        self.allow_once(self.legacy_id, "third")
        self.set_exception_time(self.legacy_id, 45)
        out = self.memory("list")
        self.assertRegex(out, r"'first' \(used at \S+ on npm ci\)")
        self.assertRegex(out, r"'second' \(pending until \d\d:\d\d UTC\)")
        self.assertIn("'third' (expired, not used)", out)

    def test_if_the_exception_cannot_be_marked_used_the_call_is_blocked(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root can write to read-only folders")
        self.allow_once(self.legacy_id)
        folder = os.path.dirname(self.rules_path)
        os.chmod(folder, 0o500)  # save_rules cannot write its temporary file
        try:
            self.assertEqual(self.edit()[0], 2)
        finally:
            os.chmod(folder, 0o700)
        self.assertFalse(self.exceptions(self.legacy_id)[0]["used"])

    def test_two_calls_at_once_use_one_exception(self):
        self.allow_once(self.npm_id)
        payload = json.dumps({"cwd": self.project, "tool_name": "Bash",
                              "tool_input": {"command": "npm install"}})
        procs = [
            subprocess.Popen([sys.executable, HOOK], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             text=True, env=self.env)
            for _ in range(6)
        ]
        for proc in procs:  # every hook gets its input before any is waited on
            proc.stdin.write(payload)
        for proc in procs:
            proc.stdin.close()
        codes = sorted(proc.wait() for proc in procs)
        self.assertEqual(codes, [0, 2, 2, 2, 2, 2])
        self.assertEqual(self.read_rules()[self.npm_id]["violations"], 5)

    def test_block_message_offers_allow_once_retire_and_supersede(self):
        _, _, err = self.edit()
        command = f'python3 "{MEMORY}" allow-once {self.legacy_id} --reason'
        self.assertIn(command, err)
        self.assertIn("retry once", err)
        self.assertIn("a rule being in the way is not their approval", err)
        self.assertIn(f'python3 "{MEMORY}" retire {self.legacy_id} --reason', err)
        self.assertIn("supersede it, keeping who, source, paths, expires", err)
        self.assertIn("Never retire a rule and record it again to get past a block", err)
        # The allow-once command in the message itself is never blocked.
        line = next(l.strip() for l in err.splitlines() if " allow-once " in l)
        line = line.replace("<the person's words>", "Ana: go ahead, src/legacy/old.py")
        self.assertEqual(self.run_hook("Bash", command=line)[0], 0)
        # Run as the message says, it records the exception and the retry passes.
        subprocess.run(line, shell=True, check=True, capture_output=True, env=self.env)
        self.assertEqual(self.edit()[0], 0)


class TestScopedRules(GuardTestCase):
    """Rules with paths are shown, without blocking, the first time in a
    session that work reaches their paths."""

    session = "session-1"

    def setUp(self):
        super().setUp()
        self.legacy_id = self.add_legacy_rule()

    def run_hook(self, tool, session=None, **tool_input):
        """Run the hook; return (exit code, stdout, stderr)."""
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": session or self.session,
            "cwd": self.project,
            "tool_name": tool,
            "tool_input": tool_input,
        }
        result = subprocess.run(
            [sys.executable, HOOK], input=json.dumps(payload),
            capture_output=True, text=True, env=self.env,
        )
        return result.returncode, result.stdout, result.stderr

    def context(self, tool, session=None, **tool_input):
        """The additionalContext injected, or None if nothing was printed."""
        code, out, err = self.run_hook(tool, session, **tool_input)
        self.assertEqual((code, err), (0, ""))
        if not out.strip():
            return None
        output = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "PreToolUse")
        self.assertNotIn("permissionDecision", output)  # never skips the permission flow
        return output["additionalContext"]

    def add_style_rule(self):
        return self.memory(
            "add", "--rule", "Use tabs in src/legacy", "--why", "the old linter",
            "--who", "Bruno", "--paths", "src/legacy/**",
        )

    def test_reading_a_scoped_file_shows_the_rule(self):
        text = self.context("Read", file_path=self.legacy_file())
        self.assertIn("Project rules for src/legacy/old.py", text)
        self.assertIn("Do not touch src/legacy. Why: it is being rewritten.", text)
        self.assertIn(f"(Ana, ", text)
        self.assertIn(f"[{self.legacy_id}]", text)

    def test_reading_another_file_shows_nothing(self):
        self.assertIsNone(self.context("Read", file_path=os.path.join(self.project, "src", "app.py")))

    def test_each_rule_is_shown_once_per_session(self):
        self.assertIsNotNone(self.context("Read", file_path=self.legacy_file()))
        self.assertIsNone(self.context("Read", file_path=self.legacy_file()))
        self.assertIsNone(self.context("Grep", pattern="x", path="src/legacy"))
        self.assertIsNotNone(self.context("Read", session="session-2", file_path=self.legacy_file()))

    def test_retired_and_superseded_rules_never_show(self):
        style_id = self.add_style_rule()
        self.memory("retire", self.legacy_id, "--reason", "rewritten")
        self.memory("supersede", style_id, "--rule", "Use spaces in src/legacy",
                    "--why", "new linter", "--paths", "src/legacy/**")
        text = self.context("Read", file_path=self.legacy_file())
        self.assertIn("Use spaces", text)
        self.assertNotIn(self.legacy_id, text)
        self.assertNotIn(style_id, text)

    def test_every_tool_that_reaches_the_path_shows_it(self):
        for i, (tool, tool_input) in enumerate((
            ("Read", {"file_path": "src/legacy/old.py"}),
            ("Write", {"file_path": "src/legacy/new.py", "content": "x"}),
            ("Edit", {"file_path": self.legacy_file(), "old_string": "a", "new_string": "b"}),
            ("NotebookEdit", {"notebook_path": "src/legacy/n.ipynb", "new_source": "x"}),
            ("Glob", {"pattern": "src/legacy/**/*.py"}),
            ("Glob", {"pattern": "*.py", "path": "src/legacy"}),
            ("Grep", {"pattern": "TODO", "path": "src"}),
            ("Grep", {"pattern": "TODO", "glob": "src/legacy/*.py"}),
            ("Bash", {"command": "cat src/legacy/old.py"}),
        )):
            with self.subTest(tool=tool, tool_input=tool_input):
                code, out, err = self.run_hook(tool, session=f"s{i}", **tool_input)
                if tool in ("Write", "Edit", "NotebookEdit"):
                    self.assertEqual(code, 2)  # blocked: the block message is enough
                    self.assertEqual(out, "")
                else:
                    self.assertEqual((code, err), (0, ""))
                    self.assertIn(self.legacy_id, out)

    def test_work_elsewhere_shows_nothing(self):
        for tool, tool_input in (
            ("Glob", {"pattern": "**/*.py"}),  # the whole project: too broad
            ("Grep", {"pattern": "legacy"}),
            ("Grep", {"pattern": "x", "path": "src/app"}),
            ("Bash", {"command": "ls src/app && echo src/legacy-notes"}),
            ("Read", {"file_path": "/etc/hosts"}),
            ("WebFetch", {"url": "https://example.com/src/legacy"}),
        ):
            with self.subTest(tool=tool, tool_input=tool_input):
                self.assertIsNone(self.context(tool, **tool_input))

    def test_the_plugin_naming_the_path_is_not_work_there(self):
        command = f'python3 "{MEMORY}" add --rule r --why w --paths "src/legacy/**"'
        self.assertIsNone(self.context("Bash", command=command))

    def test_a_block_does_not_show_the_rule_again(self):
        style_id = self.add_style_rule()
        code, out, err = self.run_hook("Bash", command="rm src/legacy/old.py")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err.count(f"[{self.legacy_id}]"), 1)
        self.assertIn("Other project rules for src/legacy/old.py", err)
        self.assertIn(f"Use tabs in src/legacy. Why: the old linter. (Bruno, ", err)
        self.assertIn(f"[{style_id}]", err)
        # Both were seen in the block message: a later read shows nothing.
        self.assertIsNone(self.context("Read", file_path=self.legacy_file()))

    def test_a_block_after_the_rule_was_shown_adds_nothing(self):
        style_id = self.add_style_rule()
        self.assertIn(style_id, self.context("Read", file_path=self.legacy_file()))
        _, _, err = self.run_hook("Edit", file_path=self.legacy_file())
        self.assertIn(f"[{self.legacy_id}]", err)  # the block always names its rule
        self.assertNotIn("Other project rules", err)

    def state_file(self):
        return os.path.join(self.tmp, "never-say-it-twice", self.session + ".json")

    def test_a_broken_state_file_shows_the_rule_again(self):
        self.context("Read", file_path=self.legacy_file())
        with open(self.state_file(), "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertIsNotNone(self.context("Read", file_path=self.legacy_file()))

    def test_an_unwritable_state_shows_the_rule_every_time(self):
        os.makedirs(self.state_file())  # a folder where the file should be
        self.assertIsNotNone(self.context("Read", file_path=self.legacy_file()))
        self.assertIsNotNone(self.context("Read", file_path=self.legacy_file()))

    def test_no_session_id_shows_the_rule_every_time(self):
        for _ in range(2):
            code, out, _ = self.run_hook("Read", session="../../", file_path=self.legacy_file())
            self.assertEqual(code, 0)
            self.assertIn(self.legacy_id, out)
        folder = os.path.join(self.tmp, "never-say-it-twice")
        self.assertEqual([f for f in os.listdir(folder) if f.endswith(".json")], [])

    def test_session_start_after_compact_or_clear_shows_rules_again(self):
        session_start = os.path.join(PLUGIN_ROOT, "hooks", "session_start.py")
        for source, again in (("resume", False), ("startup", False),
                              ("compact", True), ("clear", True)):
            with self.subTest(source=source):
                self.context("Read", file_path=self.legacy_file())  # shown at most once here
                subprocess.run(
                    [sys.executable, session_start], capture_output=True, text=True,
                    input=json.dumps({"session_id": self.session, "source": source}),
                    env=self.env, check=True,
                )
                shown = self.context("Read", file_path=self.legacy_file())
                self.assertEqual(shown is not None, again)


if __name__ == "__main__":
    unittest.main()
