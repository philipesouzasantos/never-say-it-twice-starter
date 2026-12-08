# Checking the five allow-once cases against the tests

**Their words:**

Os cinco casos eram: head src/app.py 2>&1 passa; cat x > src/legacy/y continua bloqueado; depois de um allow-once, a primeira edição em src/legacy passa e a segunda é bloqueada; uma exceção com mais de 30 minutos não vale; e o allow-once não altera nenhum outro campo da regra. Confirme se todos estão cobertos pelos testes, sem mudar nada se estiverem.

**What I did:**

- I checked each case against `solution/tests/test_guard.py`:
  - Cases 1 and 2 are covered by stronger variants: `head src/legacy/old.py 2>&1` passes, and `cat ... > src/legacy/new.py` and `grep x src/app.py > src/legacy/old.py` are blocked.
  - Case 3 is `test_an_edit_passes_once`, case 4 is `test_an_expired_exception_blocks` (31 minutes), and case 5 is `test_allow_once_changes_nothing_else`.
- I ran their two exact commands through the guard in a throwaway project in the scratchpad: `head src/app.py 2>&1` exited 0 and `cat x > src/legacy/y` exited 2.
- I changed nothing in the repo, as they asked.

**Files changed:** none (only this entry)

**Where it stands:** Done. All five cases are covered. Nothing to commit except this entry.
