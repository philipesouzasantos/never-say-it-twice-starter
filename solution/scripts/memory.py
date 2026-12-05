#!/usr/bin/env python3
"""Guarda as regras do projeto: o que foi combinado, por quem, quando e por quê.

As regras ficam em <projeto>/.claude/never-say-it-twice/rules.jsonl,
uma regra por linha, em JSON. Subcomandos:

    add        cria uma regra nova
    list       mostra as regras ativas (--all mostra todas)
    supersede  troca uma regra por outra nova, sem apagar a antiga
    retire     aposenta uma regra e guarda o motivo

Exemplo:
    python3 memory.py add --rule "Não mexer em src/legacy" \\
        --why "vai ser reescrito no redesign" --paths "src/legacy/**" \\
        --expires branch_merged:redesign

Todo texto passa por redact() antes de ir para o disco, para nunca
guardar um segredo.
"""
import argparse
import datetime
import json
import os
import re
import secrets
import subprocess
import sys

from redact import redact

# Tipos aceitos em --expires (tipo:valor). Aqui só guardamos; quem decide
# se a regra expirou é outro script do plugin.
TIPOS_DE_EXPIRACAO = ("branch_merged", "date", "file_missing")


class ErroDeUso(Exception):
    """Erro causado pelo que a pessoa digitou: vira mensagem, não traceback."""


# ---------------------------------------------------------------------------
# Onde fica o arquivo
# ---------------------------------------------------------------------------

def project_dir():
    """Pasta do projeto: $CLAUDE_PROJECT_DIR, senão a raiz do git, senão a pasta atual."""
    pasta = os.environ.get("CLAUDE_PROJECT_DIR")
    if pasta:
        return pasta
    try:
        resultado = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        )
        return resultado.stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        # Não é um repositório git (ou o git nem está instalado).
        return os.getcwd()


def rules_file():
    """Caminho completo do rules.jsonl."""
    return os.path.join(project_dir(), ".claude", "never-say-it-twice", "rules.jsonl")


# ---------------------------------------------------------------------------
# Ler e gravar
# ---------------------------------------------------------------------------

def load_rules():
    """Lê todas as regras do arquivo. Arquivo inexistente = lista vazia."""
    caminho = rules_file()
    if not os.path.exists(caminho):
        return []
    regras = []
    with open(caminho, encoding="utf-8") as arquivo:
        for linha in arquivo:
            linha = linha.strip()
            if linha:  # pula linhas em branco
                regras.append(json.loads(linha))
    return regras


def append_rule(regra):
    """Acrescenta uma regra no fim do arquivo (usado pelo add)."""
    caminho = rules_file()
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "a", encoding="utf-8") as arquivo:
        # ensure_ascii=False mantém acentos legíveis no arquivo.
        arquivo.write(json.dumps(regra, ensure_ascii=False) + "\n")


def save_rules(regras):
    """Reescreve o arquivo inteiro (usado por supersede e retire).

    Grava primeiro num arquivo temporário e depois troca de nome com
    os.replace, que é atômico: se o programa cair no meio, o arquivo
    antigo continua inteiro.
    """
    caminho = rules_file()
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    temporario = caminho + ".tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        for regra in regras:
            arquivo.write(json.dumps(regra, ensure_ascii=False) + "\n")
    os.replace(temporario, caminho)


# ---------------------------------------------------------------------------
# Montar uma regra a partir dos argumentos
# ---------------------------------------------------------------------------

def agora_utc():
    """Data e hora atual em UTC, formato ISO (ex.: 2026-12-05T14:00:00+00:00)."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def git_user_name():
    """O git config user.name do projeto, ou "unknown" se não houver."""
    try:
        resultado = subprocess.run(
            ["git", "-C", project_dir(), "config", "user.name"],
            capture_output=True, text=True, check=True,
        )
        return resultado.stdout.strip() or "unknown"
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def parse_paths(texto):
    """'src/**, docs/*.md' -> ['src/**', 'docs/*.md']. Vazio -> [] (regra global)."""
    if not texto:
        return []
    return [redact(p.strip()) for p in texto.split(",") if p.strip()]


def parse_expires(texto):
    """'date:2026-12-20' -> {'type': 'date', 'value': '2026-12-20'}. Vazio -> None."""
    if not texto:
        return None
    tipo, separador, valor = texto.partition(":")
    tipo, valor = tipo.strip(), valor.strip()
    if not separador or not valor:
        raise ErroDeUso(f"--expires precisa ser tipo:valor, recebi {texto!r}")
    if tipo not in TIPOS_DE_EXPIRACAO:
        raise ErroDeUso(
            f"--expires: tipo {tipo!r} desconhecido; use um destes: "
            + ", ".join(TIPOS_DE_EXPIRACAO)
        )
    if tipo == "date":
        try:
            datetime.date.fromisoformat(valor)
        except ValueError:
            raise ErroDeUso(f"--expires date: {valor!r} não é uma data AAAA-MM-DD")
    return {"type": tipo, "value": redact(valor)}


def parse_enforce(texto):
    """Confere que --enforce é uma regex válida. Vazio -> None."""
    if not texto:
        return None
    try:
        re.compile(texto)
    except re.error as erro:
        raise ErroDeUso(f"--enforce não é uma regex válida: {erro}")
    return redact(texto)


def make_rule(args):
    """Monta o dicionário da regra. Todo texto passa por redact()."""
    return {
        "id": "r-" + secrets.token_hex(4),  # ex.: r-1a2b3c4d
        "rule": redact(args.rule),
        "why": redact(args.why),
        "who": redact(args.who or git_user_name()),
        "source": redact(args.source or ""),
        "paths": parse_paths(args.paths),
        "expires": parse_expires(args.expires),
        "enforce": parse_enforce(args.enforce),
        "when": agora_utc(),
        "status": "active",
        "violations": 0,
    }


def find_rule(regras, rule_id):
    """Acha a regra pelo id, ou dá erro."""
    for regra in regras:
        if regra["id"] == rule_id:
            return regra
    raise ErroDeUso(f"não achei a regra {rule_id}")


# ---------------------------------------------------------------------------
# Subcomandos
# ---------------------------------------------------------------------------

def cmd_add(args):
    regra = make_rule(args)
    append_rule(regra)
    print(regra["id"])


def cmd_list(args):
    regras = load_rules()
    if not args.all:
        regras = [r for r in regras if r["status"] == "active"]
    if not regras:
        print("Nenhuma regra." if args.all else "Nenhuma regra ativa.")
        return
    for regra in regras:
        print(format_rule(regra))
        print()


def format_rule(regra):
    """Texto legível de uma regra, várias linhas."""
    linhas = [f"[{regra['id']}] {regra['rule']}"]
    if regra.get("status") != "active":
        linhas[0] += f"  ({regra['status']})"
    linhas.append(f"    por quê: {regra['why']}")
    linhas.append(f"    quem:    {regra['who']}, em {regra['when']}")
    onde = ", ".join(regra["paths"]) if regra.get("paths") else "global"
    linhas.append(f"    onde:    {onde}")
    if regra.get("expires"):
        linhas.append(f"    expira:  {regra['expires']['type']}:{regra['expires']['value']}")
    if regra.get("enforce"):
        linhas.append(f"    bloqueia comandos que casam com: {regra['enforce']}")
    if regra.get("source"):
        linhas.append(f"    origem:  {regra['source']}")
    if regra.get("superseded_by"):
        linhas.append(f"    trocada por: {regra['superseded_by']}")
    if regra.get("retired_reason"):
        linhas.append(f"    aposentada: {regra['retired_reason']}")
    return "\n".join(linhas)


def cmd_supersede(args):
    regras = load_rules()
    antiga = find_rule(regras, args.id)
    if antiga["status"] != "active":
        raise ErroDeUso(f"a regra {args.id} não está ativa (status: {antiga['status']})")
    nova = make_rule(args)
    nova["supersedes"] = antiga["id"]
    # A antiga não é apagada: só muda de status e aponta para a nova.
    antiga["status"] = "superseded"
    antiga["superseded_by"] = nova["id"]
    antiga["superseded_at"] = nova["when"]
    regras.append(nova)
    save_rules(regras)
    print(nova["id"])


def cmd_retire(args):
    regras = load_rules()
    regra = find_rule(regras, args.id)
    if regra["status"] != "active":
        raise ErroDeUso(f"a regra {args.id} não está ativa (status: {regra['status']})")
    regra["status"] = "retired"
    regra["retired_reason"] = redact(args.reason)
    regra["retired_at"] = agora_utc()
    save_rules(regras)
    print(f"{regra['id']} aposentada")


# ---------------------------------------------------------------------------
# Linha de comando
# ---------------------------------------------------------------------------

def add_rule_arguments(parser):
    """Os campos de uma regra, comuns ao add e ao supersede."""
    parser.add_argument("--rule", required=True, help="a regra, numa frase")
    parser.add_argument("--why", required=True, help="o motivo")
    parser.add_argument("--who", default="", help="quem pediu (padrão: git user.name)")
    parser.add_argument("--source", default="", help="a frase original ou o contexto")
    parser.add_argument("--paths", default="", help="globs separados por vírgula; vazio = global")
    parser.add_argument("--expires", default="", help="tipo:valor, ex. date:2026-12-20")
    parser.add_argument("--enforce", default="", help="regex de comando a bloquear")


def build_parser():
    parser = argparse.ArgumentParser(description="Regras do projeto (never-say-it-twice).")
    sub = parser.add_subparsers(dest="comando", required=True)

    p_add = sub.add_parser("add", help="cria uma regra")
    add_rule_arguments(p_add)
    p_add.set_defaults(func=cmd_add)

    p_list = sub.add_parser("list", help="mostra as regras ativas")
    p_list.add_argument("--all", action="store_true", help="inclui as inativas")
    p_list.set_defaults(func=cmd_list)

    p_sup = sub.add_parser("supersede", help="troca uma regra por uma nova")
    p_sup.add_argument("id")
    add_rule_arguments(p_sup)
    p_sup.set_defaults(func=cmd_supersede)

    p_ret = sub.add_parser("retire", help="aposenta uma regra")
    p_ret.add_argument("id")
    p_ret.add_argument("--reason", required=True, help="por que deixou de valer")
    p_ret.set_defaults(func=cmd_retire)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except ErroDeUso as erro:
        print(f"erro: {erro}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
