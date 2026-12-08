# Rule expiry and stale instructions

**Their words:**

Desenho aprovado. As duas decisões: sim para a proteção da branch recém-criada (contar como mergeada só se a ponta não estava no branch principal quando a regra foi gravada), e sim para rodar o PostToolUse quando qualquer parte do comando começar com git. Pode implementar, rode todos os testes e, se passarem, faça o commit e o push.

**What I did:**

- `memory.py`: `--expires` accepts `file_exists` and `tag_exists`. I added `expire_rules()`, which runs under the rules lock and gives each git call a 3 s timeout. It:
  - checks `branch_merged`, `date`, `file_missing`, `file_exists` and `tag_exists`;
  - for `branch_merged`, uses the approved protection for a just-created branch, and falls back to a merge commit for a deleted branch;
  - sets `status: expired`, `expired_reason` and `expired_at`; if a check can't run, the rule stays active.
- `list` shows why a rule expired.
- Callers:
  - `session_start.py` calls `expire_rules()` first and prints "Rule r-… ended: …".
  - New `hooks/after_git.py` (PostToolUse, Bash) runs it when any part of the command starts with git.
  - `guard.py` runs it only when a rule about to block or be shown has `expires`, then decides again.
- New `scripts/staleness.py`, called by SessionStart. It reports at most 5 items: missing paths (with git renames, chains and renamed folders) and npm/pnpm/yarn/make commands whose script or target is gone (with a suggestion). It reads CLAUDE.md, CLAUDE.local.md and the active rules, ignores URLs, long fences and generic examples, and fails open.
- Running the tests showed two real issues, which I fixed: weak suggestions ("docs" didn't find "build-docs"), and one-word folders in rule paths being skipped.
- I added `test_expiry.py` (18 tests) and `test_staleness.py` (20 tests). The full suite passed (152 tests).
- Staleness on this repo's own CLAUDE.md finds nothing, and SessionStart takes about 0.04 s here. `./check`: plugin valid; the README FAIL was already there.
- I committed (8c37835) and pushed. I committed this entry with the two earlier uncommitted ones.

**Files changed:** solution/scripts/memory.py, solution/scripts/staleness.py (new), solution/hooks/session_start.py, solution/hooks/after_git.py (new), solution/hooks/guard.py, solution/hooks/hooks.json, solution/skills/remember/SKILL.md, solution/tests/test_expiry.py (new), solution/tests/test_staleness.py (new)

**Where it stands:** Done and pushed. The README is still the challenge brief, so `./check` still fails on it.
