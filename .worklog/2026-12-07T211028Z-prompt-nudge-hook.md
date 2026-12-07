# UserPromptSubmit nudge hook

**Their words:**

> Crie o hook UserPromtSubmit em solution/hooks/promt_nudge.py. Ele lê o JSON da entrada padrão, pega o campo promt e verifica, sem diferenciar maiúsculas, se ele contém frases típicas de decisão. Em inglês: "from now on", "going forward", "always", "never", "don't" ... until", "we decided", "we agreed", "let's not", "stop using", "instead of", "because", "the reason is","remember that", "make sure to", "that's wrong", "actually". Se encontrar, imprime em inglês um lembrete de no máximo 3 linhas: que a mensagem pode contar uma decisão; para registrá-la com a skill remember (com o caminho absoluto do memory.py), incluindo why, who,source, paths e expires; e para ignorar se for só uma tarefa pontual. Se não encontrar, não imprime nada. Registre no hooks.json e crie testes unitários para o detector.

**What I did:**

- I spelled the names the way Claude Code needs them. The event is UserPromptSubmit and the field is prompt. I also named the file solution/hooks/prompt_nudge.py instead of promt_nudge.py, so the English repo has no misspelling.
- The hook does a case-insensitive search for the requested phrases, matching whole words only. "don't ... until" also matches "dont" and "do not", the typographic apostrophe, and text across lines. On a match it prints a 3-line reminder with the absolute memory.py path from CLAUDE_PLUGIN_ROOT. Otherwise it prints nothing. It always exits 0.
- I registered it under UserPromptSubmit in hooks.json (no matcher) and updated the description.
- I wrote solution/tests/test_prompt_nudge.py with 12 tests. All 38 tests in the suite pass.
- I did not commit; they did not ask.

**Files changed:** solution/hooks/prompt_nudge.py (new), solution/hooks/hooks.json, solution/tests/test_prompt_nudge.py (new)

**Where it stands:** done, not committed. Waiting for them to review or test.
