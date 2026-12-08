# Design for showing path-scoped rules when work reaches them

**Their words:**

Agora a tarefa 3: aplicar a regra só onde ela pertence. Tudo em inglês.

Hoje as regras com paths nunca são mostradas ao Claude. Quero que elas apareçam no momento em que o trabalho chega naquela pasta, e só então:

Quando o Claude usar Read, Edit, Write, MultiEdit, NotebookEdit, Glob ou Grep, ou um comando Bash que mencione um caminho, verifique quais regras ativas com paths casam com esses caminhos e injete essas regras no contexto, sem bloquear, no mesmo formato do SessionStart (regra, porquê, quem, data, id).
Não repita: cada regra deve ser mostrada uma vez por sessão. Guarde quais já foram mostradas num arquivo temporário por session_id, que vem no JSON de entrada do hook. Se o arquivo temporário falhar, mostre de novo, o que é melhor que não mostrar.
Consulte a documentação de hooks do Claude Code para ver qual evento e qual campo de saída injetam contexto sem bloquear (provavelmente additionalContext em hookSpecificOutput no PreToolUse, ou no PostToolUse se o PreToolUse não suportar). Me diga qual escolheu e por quê.
Se a ação for bloqueada pelo guarda, a mensagem de bloqueio já basta: não injete a mesma regra duas vezes.
Testes: ler src/legacy/old.py injeta a regra da Ana; ler src/app.py não injeta nada; ler src/legacy/old.py uma segunda vez na mesma sessão não injeta de novo; uma regra retired nunca aparece.

Me explique o desenho antes de implementar.

**What I did:**

- I read `hooks.json`, `session_start.py`, `guard.py` and the path matching in `memory.py`.
- A web-fetch helper agent read the Claude Code hooks page (code.claude.com/docs/en/hooks) for me. It reported these points:
  - PreToolUse and PostToolUse both accept `hookSpecificOutput.additionalContext`, which is shown next to the tool result.
  - Exit 0 with no `permissionDecision` keeps the normal permission flow.
  - Matching hooks run in parallel.
  - The doc doesn't say what happens to one hook's `additionalContext` when another hook blocks with exit 2.
- I wrote up the design and sent it to them. I didn't implement anything, as they asked.

**Files changed:** none (only this entry)

**Where it stands:** Waiting for them to approve or change the design before I implement it.
