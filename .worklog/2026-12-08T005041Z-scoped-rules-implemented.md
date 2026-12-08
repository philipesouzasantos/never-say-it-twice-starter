# Path-scoped rules shown once per session

**Their words:**

Desenho aprovado. As duas decisões: sim para limpar o estado no compact e no clear (depois de compactar, a regra pode ter sumido do contexto e precisa poder voltar), e sim para incluir as outras regras do mesmo caminho na mensagem de bloqueio. Pode implementar, rode todos os testes e, se passarem, faça o commit e o push.

**What I did:**

- I implemented the approved design in `guard.py`, which runs as the PreToolUse hook. For a call it doesn't block:
  - it works out which paths the call reaches: Read, Edit, Write, MultiEdit and NotebookEdit file paths; Glob and Grep `path` plus the fixed part of the pattern or glob; and path words in a Bash command, skipping the plugin's own memory.py calls;
  - it prints `hookSpecificOutput.additionalContext` with the new active scoped rules, in the SessionStart format, and no `permissionDecision`.
- When the guard blocks, it adds the other new rules for that path to the block message. It marks all of them as shown.
- I added `shown_state_file`/`load_shown`/`save_shown`/`clear_shown` to `memory.py`. The state is kept in `<tempdir>/never-say-it-twice/<session_id>.json`, with the session id sanitised. If the state can't be read or written, the rule is shown again.
- `session_start.py` clears the state when `source` is `compact` or `clear`.
- I added `Read|Glob|Grep` to the hooks.json matcher and updated the description and the remember skill text.
- I added 13 tests, covering the four they asked for and more. The full suite passed (101 tests). `./check`: plugin valid; the README FAIL was already there.
- I committed (8ca2750) and pushed to origin/main. I also committed this entry and the earlier design entry.

**Files changed:** solution/hooks/guard.py, solution/hooks/hooks.json, solution/hooks/session_start.py, solution/scripts/memory.py, solution/skills/remember/SKILL.md, solution/tests/test_guard.py

**Where it stands:** Done and pushed. The README is still the challenge brief, so `./check` still fails on it.
