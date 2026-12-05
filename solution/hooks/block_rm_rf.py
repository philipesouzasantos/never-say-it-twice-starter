#!/usr/bin/env python3
"""Hook PreToolUse para a ferramenta Bash: bloqueia comandos com rm -rf.

O Claude Code envia, pela entrada padrão, um JSON descrevendo a chamada
de ferramenta que está prestes a acontecer. Lemos tool_input.command e,
se for um rm recursivo e forçado, saímos com código 2: o Claude Code
cancela a chamada e mostra ao Claude o que escrevemos em stderr.
"""
import json
import re
import sys

# "rm" como comando (início, ou depois de ; & | ( ` ou espaço), seguido de
# opções que juntas incluem recursivo (-r/-R/--recursive) e forçado
# (-f/--force), em qualquer ordem: -rf, -fr, -Rf, -r -f, --recursive --force...
RM = re.compile(r"(?:^|[;&|(`\s])(?:sudo\s+)?rm((?:\s+-{1,2}[A-Za-z-]+)+)")


def is_rm_rf(command: str) -> bool:
    for match in RM.finditer(command):
        flags = match.group(1).split()
        short = "".join(f[1:] for f in flags if not f.startswith("--"))
        recursive = "r" in short or "R" in short or "--recursive" in flags
        force = "f" in short or "--force" in flags
        if recursive and force:
            return True
    return False


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0  # entrada inesperada: não bloqueia (falha aberta)

    command = (data.get("tool_input") or {}).get("command", "")
    if not isinstance(command, str) or not is_rm_rf(command):
        return 0  # libera o comando

    print(
        "Bloqueado pelo plugin never-say-it-twice: o comando usa 'rm -rf', "
        "que apaga arquivos de forma recursiva e sem confirmação, sem como desfazer. "
        "Apague arquivos específicos sem -rf, ou peça à pessoa que rode o comando ela mesma.",
        file=sys.stderr,
    )
    return 2  # exit code 2 = bloquear a chamada da ferramenta


if __name__ == "__main__":
    sys.exit(main())
