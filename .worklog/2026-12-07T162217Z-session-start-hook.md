# SessionStart hook

**Their words:**

> Crie o hook SessionStart em solution/hooks/session_start.py, reaproveitando as funções de solution/scripts/memory.py (não duplique a leitura do arquivo). Ele deve: 1. Imprimir as regras ativas e globais num bloco compacto, uma linha por regra, com a regra, o porquê e a data. Formato sugerido: - Use pnpm, not npm. Why: the lockfile is pnpm's. (Philipe, 2026-12-07) [r-1a2b3c4d] 2. Se houver regras com paths, imprimir só uma linha dizendo quantas existem e que elas aparecem quando o trabalho chega nessas pastas. 3. Terminar com uma instrução curta dizendo como registrar uma decisão nova, com o caminho absoluto do memory.py (use a variável de ambiente CLAUDE_PLUGIN_ROOT, que o Claude Code fornece aos hooks). 4. Se não houver nenhuma regra, imprimir só a instrução do item 3. Registre o hook no hooks.json sem matcher, para rodar no início, na retomada e após compactação. Mantenha o hook de rm -rf. Me mostre o hooks.json final e explique cada parte.

**What I did:**

- I wrote solution/hooks/session_start.py. It reads the rules with memory.load_rules(), prints one line per active global rule in the suggested format, prints one line with the count of path-scoped rules, and ends with the add command using the absolute path of memory.py built from CLAUDE_PLUGIN_ROOT. If the rules file can't be read, it prints only the instruction and exits 0.
- I registered it under SessionStart in hooks.json with no matcher, kept the PreToolUse rm -rf hook, and updated the description.
- I added solution/tests/test_session_start.py (5 tests that run the hook as a subprocess). All 26 tests pass, and hooks.json is valid JSON. I also ran the hook by hand on a temporary project to check the output.
- I did not commit or push; they did not ask this time.

**Files changed:** solution/hooks/session_start.py (new), solution/hooks/hooks.json, solution/tests/test_session_start.py (new)

**Where it stands:** done, not committed. Waiting for them to review and to say whether to commit.
