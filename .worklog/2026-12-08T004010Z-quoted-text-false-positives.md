# Quoted text false positives in guard and nudge

**Their words:**

Dois falsos positivos apareceram no plugin, quero corrigir. Tudo em inglês.

guard.py, regex enforce: hoje ela é comparada com o comando inteiro, então git commit -m "remove npm references" ou um heredoc que cita "no npm" são bloqueados sem nenhum npm ter rodado. Mude para comparar só com o que é executado: para cada parte do comando (separada por |, &&, ||, ;), compare a regex com a parte sem o conteúdo de strings entre aspas e sem o corpo de heredocs. Comandos dentro de $(...) e crases continuam sendo verificados.
prompt_nudge.py: ignore as frases-gatilho quando elas aparecem dentro de texto citado (entre aspas duplas, crases ou em linhas que começam com >). Exemplo: Commit this. It was tested: when I said "I told you again", it worked. não deve disparar o lembrete de escalada.

Testes: npm install continua bloqueado; git commit -m "remove npm references" e um heredoc com "no npm" passam; echo $(npm -v) é bloqueado; o lembrete não dispara para o exemplo acima, mas continua disparando para I told you again, no npm!. Rode todos os testes e, se passarem, faça o commit e o push.

**What I did:**

- I added `executed_parts()` to `guard.py`: a small shell scanner that splits the command on `|`, `&&`, `||`, `;`, `&` and new lines and drops quoted string content, heredoc bodies and comments. Commands in `$(...)` and backticks (also inside double quotes and unquoted heredocs) become parts of their own. The quoted argument of `bash -c`/`sh -c`/`eval` is checked too, so quote stripping can't be used to get around a rule. `<<` inside arithmetic is a shift, not a heredoc. If the command can't be parsed, the whole command is matched, as before. Enforce regexes now run against these parts.
- I made `prompt_nudge.py` remove quoted text before matching: `"..."`, `“...”`, backticks, code fences and lines starting with `>`. This applies to both repeat and decision phrases.
- I added tests for every case they listed, plus more. The full suite passed (88 tests). I updated the remember skill's `--enforce` guidance to match.
- I ran `./check`. The only FAIL was the README still being the challenge brief, which was already failing and isn't part of this change. I committed (32f47dc) and pushed to origin/main.

**Files changed:** solution/hooks/guard.py, solution/hooks/prompt_nudge.py, solution/skills/remember/SKILL.md, solution/tests/test_guard.py, solution/tests/test_prompt_nudge.py

**Where it stands:** Done and pushed. The README FAIL in `./check` is still open from before.
