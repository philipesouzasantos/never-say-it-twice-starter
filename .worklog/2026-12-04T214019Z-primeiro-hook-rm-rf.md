**Their words:**

> Quero criar meu primeiro hook neste plugin (em solution/), em Python 3 só com a biblioteca padrão: um hook PreToolUse para a ferramenta Bash que bloqueia qualquer comando contendo rm -rf, com uma mensagem explicando o motivo. Crie solution/hooks/hooks.json e o script, e me explique cada parte: o formato do hooks.json, o JSON que o hook recebe pela entrada padrão, o que significa o exit code 2 e o papel do ${CLAUDE_PLUGIN_ROOT}. Não faça commit ainda.

**What I did:**

- I created `solution/hooks/hooks.json` with a PreToolUse hook (matcher `Bash`) that runs `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/block_rm_rf.py"`.
- I wrote `solution/hooks/block_rm_rf.py` (standard library only): it reads the JSON on stdin, takes `tool_input.command`, and when it finds an `rm` that is both recursive and forced (`-rf`, `-fr`, `-Rf`, `-r -f`, `--recursive --force`, with `sudo` too) it writes the reason to stderr and exits with code 2. Otherwise it exits 0.
- I ran it by hand on 9 sample commands: the 5 rm -rf forms and `git rm -rf` were blocked; `rm -r x`, `rm file.txt` and `echo firm -rf` were let through.
- `claude plugin validate solution` passed and listed the hook. It warned about no author in plugin.json and no LICENSE (plugin-directory check); I did not change either.
- I explained each part in Portuguese. No commit, as asked.

**Files changed:** solution/hooks/hooks.json, solution/hooks/block_rm_rf.py

**Where it stands:** Done, not committed (as asked). Not yet tried live in a Claude session via ./try-plugin.
