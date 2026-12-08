# Bash bypass of block_edits

**Their words:**
[pasted: request in Portuguese to close the gap where `sed -i` through Bash got past a block_edits rule on src/legacy/**: check Bash commands for protected paths, a closed read-only list, the same block message as edits, fail-open, a given list of tests, then run all tests and show the result, about 10 lines]

**What I did:**
- I changed `solution/hooks/guard.py`. A Bash command is now also checked against active `block_edits` rules. Each word is checked: relative paths, absolute paths inside the project, `--opt=path`, and globs, which are expanded on disk. A word counts if it matches the rule's paths, sits inside a protected folder, or is a folder that holds protected files (for example `rm -rf src`). The command is blocked unless every part is on the read-only list: cat, less, head, tail, grep, rg, ls, wc, diff, file, stat, find without -delete/-exec, or git log/show/diff/blame/status, with no `>`/`>>`. Command substitution counts as a write. The message is the edit message, and it now says that changing the files by any route, Bash included, breaks the rule. The guard still lets the call through if anything goes wrong.
- I added the `TestBashOnProtectedPaths` tests to `solution/tests/test_guard.py`, including every case they asked for. All 76 tests pass.
- I ran two demo commands, and the live guard in this session blocked both. They mentioned the protected path as an argument, and `python3` is not read-only. Each block added a violation to the real rule r-e60253b5 in projeto-teste. I stopped the demo rather than work around the block.

**Files changed:** solution/hooks/guard.py, solution/tests/test_guard.py

**Where it stands:** done; waiting for them on the known gaps (cd into a folder, paths built in variables, scripts that write files themselves) and on whether to reset the two violations.
