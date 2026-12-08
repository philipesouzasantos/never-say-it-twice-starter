# Escalation from reminder to blocking

**Their words:**

> [pasted: the task spec for escalating from reminder to blocking, about 6 lines. In Portuguese, all in English: add a second phrase group to prompt_nudge.py ("again", "I told you", "I already said", "I said not to", "how many times", "you keep", "stop doing", "still doing") whose reminder says the user seems to repeat a broken rule, to record it with blocking (supersede if it is in the rules, add with --source quoting the line if it is only in CLAUDE.md; --enforce for commands, --block-edits with --paths for files) and to confirm it will be blocked next time; add a "When to block" section to the remember skill, with the \bnpm\b regex example and a full escalation example; update the detector tests and run all tests]

**What I did:**

- prompt_nudge.py: I added the repeat phrase group (whole words, case-insensitive) and a 3-line repeat reminder with the absolute memory.py path. When both groups match, the repeat group wins.
- remember SKILL.md: I added the "When to block" section, covering first time vs. complaint or "never", supersede vs. add from CLAUDE.md, --enforce vs. --block-edits, writing the regex with \b using the npm/pnpm example, and confirming to the user. I added --enforce and --block-edits rows to the fields table, a note that supersede must repeat the old fields, and the full escalation example. I also mentioned complaints in the description so the skill triggers on them.
- test_prompt_nudge.py: I added 5 tests (every new phrase, case, whole words, decisions are not repeats, the hook output). All 69 tests pass.
- I ran the skill's escalation example end to end on a temporary project. The guard blocked "npm install" and "cd web && npm test" (exit 2) and allowed "pnpm install" (exit 0).
- I did not commit; they did not ask.

**Files changed:** solution/hooks/prompt_nudge.py, solution/skills/remember/SKILL.md, solution/tests/test_prompt_nudge.py

**Where it stands:** done, not committed. Waiting for them to review or test. The README is still the open FAIL in ./check.
