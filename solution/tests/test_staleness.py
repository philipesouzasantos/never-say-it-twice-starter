"""Tests for scripts/staleness.py and the stale lines in SessionStart.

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
SESSION_START = os.path.join(PLUGIN_ROOT, "hooks", "session_start.py")
sys.path.insert(0, os.path.join(PLUGIN_ROOT, "scripts"))

from staleness import find_stale  # noqa: E402

FIX = "Fix the line in place (replace it, don't add a new one) and tell the user."


class StalenessTestCase(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.project = os.path.realpath(self.folder.name)
        self.env = dict(
            os.environ, CLAUDE_PROJECT_DIR=self.project, CLAUDE_PLUGIN_ROOT=PLUGIN_ROOT,
            TMPDIR=self.project, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
            GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.com",
            GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.com",
        )
        self.rules_path = os.path.join(self.project, ".claude", "never-say-it-twice", "rules.jsonl")
        self.git("init", "-q", "-b", "main")

    def tearDown(self):
        self.folder.cleanup()

    def git(self, *args):
        result = subprocess.run(["git", "-C", self.project, *args],
                                capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)

    def write(self, name, text):
        path = os.path.join(self.project, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def commit_all(self, message="work"):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def stale(self, limit=5):
        return find_stale(self.project, self.rules_path, limit=limit)

    def memory(self, *argv):
        result = subprocess.run([sys.executable, MEMORY, *argv],
                                capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()


class TestPaths(StalenessTestCase):

    def test_a_file_renamed_with_git_mv_points_to_the_new_name(self):
        self.write("src/config.py", "x = 1\n")
        self.write("CLAUDE.md", "# Project\n\nSettings:\nEdit `src/config.py` for settings.\n")
        self.commit_all()
        self.git("mv", "src/config.py", "src/settings.py")
        self.commit_all("rename")
        self.assertEqual(self.stale(), [
            "Possibly stale: CLAUDE.md:4 mentions src/config.py, which was renamed to "
            f"src/settings.py. {FIX}"
        ])

    def test_a_chain_of_renames_ends_at_the_current_name(self):
        self.write("a/one.py", "x\n")
        self.commit_all()
        self.git("mv", "a/one.py", "a/two.py")
        self.commit_all()
        self.git("mv", "a/two.py", "a/three.py")
        self.commit_all()
        self.write("CLAUDE.md", "See `a/one.py`.\n")
        [line] = self.stale()
        self.assertIn("a/one.py, which was renamed to a/three.py", line)

    def test_a_renamed_folder_points_to_the_new_folder(self):
        self.write("lib/old/a.py", "a\n")
        self.write("lib/old/b.py", "b\n")
        self.commit_all()
        self.git("mv", "lib/old", "lib/core")
        self.commit_all()
        self.write("CLAUDE.md", "Code lives in `lib/old/`.\n")
        [line] = self.stale()
        self.assertIn("lib/old/, which was renamed to lib/core", line)

    def test_a_deleted_path_no_longer_exists(self):
        self.write("CLAUDE.md", "Run `scripts/deploy.sh` to deploy.\n")
        [line] = self.stale()
        self.assertIn("CLAUDE.md:1 mentions scripts/deploy.sh, which no longer exists.", line)

    def test_an_existing_path_is_not_reported(self):
        self.write("src/app.py", "x\n")
        self.write("CLAUDE.md", "Start at `src/app.py` and `./src/` and `README.md`.\n")
        self.write("README.md", "hi\n")
        self.assertEqual(self.stale(), [])

    def test_urls_examples_and_long_code_blocks_are_ignored(self):
        self.write("CLAUDE.md", "\n".join([
            "Docs: `https://example.com/src/gone.py` and https://x.org/a/b.py",
            "Put files in `path/to/file.py`, `<folder>/x.py`, `src/foo.py`, `src/*.py`.",
            "Version `1.2.3` and option `--out=dist/x.js` and `~/notes.md`.",
            "```bash",
            "cat src/missing1.py",
            "cat src/missing2.py",
            "cat src/missing3.py",
            "cat src/missing4.py",
            "```",
            "`memory.py` is a bare name with no history here.",
        ]) + "\n")
        self.assertEqual(self.stale(), [])

    def test_a_short_code_block_is_checked(self):
        self.write("CLAUDE.md", "```\nsrc/gone.py\n```\n")
        [line] = self.stale()
        self.assertIn("CLAUDE.md:2 mentions src/gone.py", line)

    def test_claude_local_md_is_read_too(self):
        self.write("CLAUDE.local.md", "My notes: `tmp/gone.txt`\n")
        [line] = self.stale()
        self.assertIn("CLAUDE.local.md:1 mentions tmp/gone.txt", line)


class TestCommands(StalenessTestCase):

    def package(self, **scripts):
        self.write("package.json", json.dumps({"name": "x", "scripts": scripts}))

    def test_a_script_removed_from_package_json_is_reported(self):
        self.package(build="tsc", **{"lint:fix": "eslint --fix"})
        self.write("CLAUDE.md", "Before committing run `npm run lint`.\nThen `npm run build`.\n")
        self.assertEqual(self.stale(), [
            'Possibly stale: CLAUDE.md:1 mentions `npm run lint`, but package.json has no '
            f'"lint" script (did you mean "lint:fix"?). {FIX}'
        ])

    def test_pnpm_yarn_and_npm_test(self):
        self.package(build="tsc")
        self.write("CLAUDE.md", "`pnpm run dev`\n`yarn run build`\n`npm test`\n")
        lines = self.stale()
        self.assertEqual(len(lines), 2)
        self.assertIn('`pnpm run dev`, but package.json has no "dev" script', lines[0])
        self.assertIn('`npm test`, but package.json has no "test" script', lines[1])

    def test_no_package_json_means_nothing_to_check(self):
        self.write("CLAUDE.md", "`npm run lint`\n")
        self.assertEqual(self.stale(), [])

    def test_a_command_in_another_folder_is_not_checked(self):
        self.package(build="tsc")
        self.write("CLAUDE.md", "`cd web && npm run lint`\n")
        self.assertEqual(self.stale(), [])

    def test_a_missing_make_target_is_reported(self):
        self.write("Makefile", ".PHONY: test\ntest:\n\tpytest\nbuild-docs: docs/x\n\tmkdocs build\nVAR := 1\n")
        self.write("CLAUDE.md", "Run `make test` and `make docs`.\n")
        [line] = self.stale()
        self.assertIn('`make docs`, but the Makefile has no "docs" target', line)
        self.assertIn('(did you mean "build-docs"?)', line)

    def test_makefiles_with_includes_are_not_checked(self):
        self.write("Makefile", "include common.mk\ntest:\n\tpytest\n")
        self.write("CLAUDE.md", "`make docs`\n")
        self.assertEqual(self.stale(), [])


class TestRulesAndOutput(StalenessTestCase):

    def test_a_rule_naming_a_gone_folder_says_to_supersede(self):
        self.write("src/legacy/old.py", "x\n")
        self.commit_all()
        rule_id = self.memory("add", "--rule", "Do not touch src/legacy", "--why", "redesign",
                              "--paths", "src/legacy/**")
        self.memory("add", "--rule", "Keep `src/app.py` small", "--why", "x")
        self.git("mv", "src/legacy", "src/old")
        self.commit_all()
        self.write("src/app.py", "x\n")
        [line] = self.stale()
        self.assertEqual(
            line,
            f"Possibly stale: rule {rule_id} (.claude/never-say-it-twice/rules.jsonl:1) "
            "mentions src/legacy, which was renamed to src/old. Update it with memory.py "
            f"supersede {rule_id}, keeping who/source/expires, and tell the user.",
        )

    def test_retired_rules_are_not_checked(self):
        rule_id = self.memory("add", "--rule", "r", "--why", "w", "--paths", "gone/**")
        self.assertEqual(len(self.stale()), 1)
        self.memory("retire", rule_id, "--reason", "done")
        self.assertEqual(self.stale(), [])

    def test_at_most_five_items(self):
        self.write("CLAUDE.md", "".join(f"`src/gone{i}.py`\n" for i in range(8)))
        lines = self.stale()
        self.assertEqual(len(lines), 6)
        self.assertIn("CLAUDE.md:5 mentions src/gone4.py", lines[4])
        self.assertEqual(lines[5], "(3 more not shown.)")

    def test_session_start_lists_the_findings(self):
        self.write("CLAUDE.md", "Use `src/gone.py`.\n")
        result = subprocess.run([sys.executable, SESSION_START], input="{}",
                                capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Possibly stale: CLAUDE.md:1 mentions src/gone.py, which no longer exists.",
                      result.stdout)

    def test_errors_never_stop_the_session(self):
        os.makedirs(os.path.join(self.project, "CLAUDE.md"))  # a folder: cannot be read
        os.makedirs(os.path.dirname(self.rules_path))
        with open(self.rules_path, "w") as f:
            f.write("{not json\n")
        self.assertEqual(self.stale(), [])
        result = subprocess.run([sys.executable, SESSION_START], input="{}",
                                capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0)
        self.assertIn("To record a new decision", result.stdout)

    def test_without_git_renames_are_unknown_but_nothing_breaks(self):
        self.write("CLAUDE.md", "`src/gone.py`\n")
        empty = os.path.join(self.project, "no-git")
        os.makedirs(empty)
        result = subprocess.run([sys.executable, SESSION_START], input="{}",
                                capture_output=True, text=True, env=dict(self.env, PATH=empty))
        self.assertEqual(result.returncode, 0)
        self.assertIn("mentions src/gone.py, which no longer exists", result.stdout)


if __name__ == "__main__":
    unittest.main()
