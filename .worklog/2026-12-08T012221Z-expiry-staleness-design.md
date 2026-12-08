# Design for rule expiry and stale instructions

**Their words:**

Agora a tarefa 2: saber quando uma regra deixa de valer. Tudo em inglês.

Parte A: validade.

Em memory.py, aceite dois tipos novos em --expires: file_exists:<path> e tag_exists:<tag>.
Crie uma função expire_rules(), compartilhada pelos hooks, que confere cada regra ativa com expires: branch_merged (a branch foi mergeada no branch principal, ou seja, é ancestral de main/master ou de origin/HEAD; se a branch não existe mais localmente, procure um commit de merge com o nome dela no branch principal); date (o dia já passou: "until Friday" vale durante a sexta); file_missing; file_exists; tag_exists. Quando a condição acontece, aposente a regra com status: expired e um expired_reason concreto (por exemplo, "branch redesign was merged into master in commit abc1234"). Se não der para verificar, como git ausente ou erro, a regra continua ativa.
Chame expire_rules(): no SessionStart, listando no contexto as regras que acabaram ("Rule r-… ended: <reason>. It no longer applies; tell the user if it comes up."); num hook PostToolUse para Bash, quando o comando executado começa com git, para pegar um merge no meio da sessão; e no guard.py, antes de bloquear ou injetar uma regra que tenha expires.

Parte B: instruções velhas.
4. Crie solution/scripts/staleness.py, chamado pelo SessionStart, que lê o CLAUDE.md da raiz do projeto (e CLAUDE.local.md, se existir) e as regras ativas do caderno, e encontra:

caminhos de arquivo citados entre crases ou em paths que não existem mais. Para cada um, pergunte ao git se ele foi renomeado (git log --diff-filter=R --name-status) e para onde;
comandos citados entre crases do tipo npm/pnpm/yarn run <script>, npm test e make <target> cujo script não existe mais no package.json ou cujo alvo não existe no Makefile. Se existir um script parecido, sugira.
O SessionStart lista o que encontrar, no máximo 5 itens, com arquivo e linha: "Possibly stale: CLAUDE.md:3 mentions src/config.py, which was renamed to src/settings.py. Fix the line in place (replace it, don't add a new one) and tell the user." Para regras do caderno: "use memory.py supersede keeping who/source/expires". Ignore URLs, blocos de código longos e caminhos que claramente são exemplos genéricos.
Tudo rápido e fail-open: um erro nunca impede a sessão de começar.

Testes: branch mergeada expira a regra e não mergeada não expira; data passada expira e data de hoje não; tag_exists e file_exists; o guarda não bloqueia com uma regra vencida; um CLAUDE.md citando um arquivo renomeado com git mv aponta o nome novo; um script removido do package.json é apontado; um caminho que existe não é apontado.

Me explique o desenho em poucas linhas antes de implementar.

**What I did:**

- I read how `memory.py` parses `--expires` today and checked where expiry is mentioned in the hooks. Nothing evaluates expiry yet.
- I wrote a short design and sent it to them, with two points for them to decide: a just-created branch counting as merged, and which git commands trigger the PostToolUse check.
- I didn't implement anything, as they asked.

**Files changed:** none (only this entry)

**Where it stands:** Waiting for them to approve the design and decide the two points.
