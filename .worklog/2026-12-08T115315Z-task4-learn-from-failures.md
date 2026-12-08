## Their words

sim

## What I did

- I wrote `solution/hooks/learn.py`, one hook for two events. On PostToolUseFailure (Bash) it skips interrupts and expected failures: grep/rg/diff/cmp with exit 1, test/[/[[, which, command -v, git diff --exit-code/--quiet, and the plugin's own commands. Otherwise it stores the redacted command, the last 5 redacted error lines and the time in a per-session temp file, keeping at most 5. It also shows active lessons that mention the command or its program plus main arguments, once per lesson per session.
- On PostToolUse (Bash) it checks for failures from the last 10 minutes. If there are any, it injects a short note: failed command, error, the command that worked, and a request to record a lesson with `--kind lesson` or ignore it. Then it clears the list. Commands that only look around (ls, cat, pwd, echo, cd, grep, rg) don't count as the fix.
- I registered the hook for PostToolUseFailure and as a second PostToolUse Bash hook in hooks.json.
- I added `--kind decision|lesson` to `add` and `supersede` in memory.py. `list` and SessionStart now mark lessons with "(lesson)".
- I added a "Lessons from failures" section and a `--kind` row to the remember skill.
- I wrote `solution/tests/test_learn.py` (15 tests) covering the six cases they asked for plus a few more. The full suite passes: 167 tests. `./check` fails only because README.md is still the challenge brief, which was already true and is not part of this task.
- I did not run `./try-plugin` for this task. So I have not yet seen the real PostToolUseFailure payload, which a docs helper agent described earlier. I did not commit.

## Files changed

- solution/hooks/learn.py (new)
- solution/tests/test_learn.py (new)
- solution/hooks/hooks.json
- solution/hooks/session_start.py
- solution/scripts/memory.py
- solution/skills/remember/SKILL.md

## Where it stands

Done and unit-tested. Not yet checked in a real session with ./try-plugin, and not committed. Both are waiting for them.
