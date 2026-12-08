# One-time exceptions and file-descriptor redirects

**Their words:**

Implemente o desenho abaixo, que eu já revisei e aprovei. Tudo em inglês. Duas decisões minhas: (a) acrescente echo e printf à lista de só leitura, quando não houver redirecionamento para arquivo; (b) não precisa consertar o projeto de teste, porque eu vou apagar o caderno de teste antes do próximo teste. Rode todos os testes e, se passarem, faça o commit e o push.

[pasted: the allow-once and 2>&1 design written in another session, about 75 lines]

**What I did:**

- `guard.py`:
  - `writes_output()` no longer counts `>&` followed by digits or `-` as a write.
  - I added `echo` and `printf` to the read-only list; any redirect to a file still makes them writes.
  - New allow-once step after `find_violations()`: the call goes through only if every rule that would block it has an unused exception under 30 minutes old. Those exceptions are marked used (`used_at`, `used_on`, redacted), the call isn't counted as a violation, and Claude gets the "Allowed once..." line. If marking fails, the call is blocked.
  - The block message now offers allow-once, retire and supersede, and forbids retiring a rule to re-record a weaker copy.
- `memory.py`:
  - New `allow-once <id> --reason`. It refuses rules that aren't active or block nothing. `who` comes from git `user.name`.
  - `list` shows each exception as pending, used or expired.
  - New `rules_lock()` (fcntl, lock file in the temp folder). All writes in `memory.py` run under it.
- Running the tests showed that `record_violations` saved without the lock. Concurrent blocks lost counts, and could have overwritten an exception just marked used. I put it under the lock as well.
- I updated three older tests: one had asserted that `cat ... 2>&1` blocks, and two broke because the lock now creates the temp folder.
- I added 18 tests: the redirect cases, `echo`/`printf`, and allow-once (once only, expiry, another rule still blocking, refusals, `list` statuses, marking failure, 6 concurrent calls, the message's own command). I didn't have the "five cases" the design mentions, so I wrote my own tests to cover the design.
- The full suite passed (114 tests). The concurrency test passed 20 times in a row.
- I committed (ab50834) and pushed. Following their decision (b), I didn't repair the test project.
- The design entry `2026-12-08T005907Z-allow-once-design.md` was already in `.worklog/`, written in another session. I didn't write it. I committed it with this entry, unchanged.

**Files changed:** solution/hooks/guard.py, solution/scripts/memory.py, solution/skills/remember/SKILL.md, solution/tests/test_guard.py

**Where it stands:** Done and pushed. The README is still the challenge brief, so `./check` still fails on it.
