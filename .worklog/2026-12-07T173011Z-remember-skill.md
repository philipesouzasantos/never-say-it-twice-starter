# remember skill

**Their words:**

> Crie a skill solution/skills/remember/SKILL.md, em inglês. A description deve fazer o Claude usá-la sempre que o usuário tomar uma decisão de passagem, estabelecer uma convenção, explicar o motivo de um hábito, pedir para não mexer em algo até uma condição, ou corrigir o Claude. O corpo deve ensinar: 1. Quando registrar: decisões e convenções duráveis, não pedidos de uma única tarefa ("rename this variable" não é regra). 2. O que extrair: a regra numa frase imperativa; o porquê (se não foi dito, pergunte ou escreva "reason not given", nunca invente); quem (o nome dito na conversa, como "Ana", ou vazio para usar o git user.name; se duas pessoas combinarem, os dois nomes); a frase original como --source; --paths quando a regra é sobre pastas ou arquivos; --expires quando há uma condição de fim ("until the redesign merges" vira branch_merged: <branch>, "until Friday" vira date:...). 3. Antes de adicionar: rodar list e, se já existir uma regra sobre o mesmo assunto, usar supersede <id> em vez de add, para nunca deixar duas regras se contradizendo. 4. Nunca colocar valores secretos nos campos. 5. Depois de registrar, dizer ao usuário numa linha o que foi guardado. Inclua 3 exemplos curtos: uma frase do usuário e o comando correspondente. Para o caminho do memory.py, diga para usar o caminho que o hook SessionStart informou.

**What I did:**

- I wrote solution/skills/remember/SKILL.md in English. The frontmatter has the trigger description they asked for. The body covers the five points, with three examples: an add with a reason; a rule from Ana with paths and branch_merged; and a correction that supersedes an existing rule, with "reason not given".
- The skill says to use the memory.py path from the SessionStart hook. I added a fallback for when that message is not in context: scripts/memory.py in the plugin folder.
- I ran the three example commands on a temporary project: all succeeded and list showed the expected rules.
- I did not commit; they did not ask.

**Files changed:** solution/skills/remember/SKILL.md (new)

**Where it stands:** done, not committed. Waiting for them to review or test. The two earlier uncommitted log entries are still pending too.
