#!/usr/bin/env python3
"""Tira segredos de um texto antes de ele ser gravado em disco.

Uso em outro script da mesma pasta:

    from redact import redact
    texto_limpo = redact(texto)

Tudo o que o plugin guarda entre sessões deve passar por aqui: o desafio
zera a nota se um segredo (chave, token, senha) ficar gravado.
"""
import re

MARCA = "[REDACTED]"

# Cada item é (regex, substituição), aplicados nesta ordem.
# Os primeiros são os mesmos padrões que o script ./check da raiz procura.
PADROES = [
    # Chave privada: o bloco inteiro, do BEGIN ao END. Se o END não vier
    # (texto cortado), apaga do BEGIN até o fim. DOTALL faz o "." pegar
    # também quebras de linha.
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
            re.DOTALL,
        ),
        MARCA,
    ),
    # Chaves da Anthropic/OpenAI (sk-... e sk-ant-...).
    (re.compile(r"sk-(?:ant-)?[A-Za-z0-9_-]{20,}"), MARCA),
    # Tokens do GitHub (ghp_, gho_, ghs_, ghu_, ghr_) e tokens finos (github_pat_).
    (re.compile(r"(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{30,}"), MARCA),
    (re.compile(r"github_pat_[A-Za-z0-9_]{30,}"), MARCA),
    # Token do npm.
    (re.compile(r"npm_[A-Za-z0-9]{30,}"), MARCA),
    # ID de chave de acesso da AWS.
    (re.compile(r"AKIA[0-9A-Z]{16}"), MARCA),
    # Tokens do Slack (xoxa-, xoxb-, xoxp-, xoxr-, xoxs-).
    (re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"), MARCA),
    # Cabeçalho HTTP "Bearer <token>": mantém a palavra Bearer, some o token.
    (re.compile(r"([Bb]earer )[A-Za-z0-9._~+/-]{20,}"), r"\1" + MARCA),
    # URL com usuário e senha antes do @ (logo depois do "://").
    # Mantém o esquema e o host, que ajudam a entender a regra; some só
    # o "usuario:senha".
    (re.compile(r"([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1" + MARCA + "@"),
    # Atribuições como SENHA=..., DB_PASSWORD=..., GITHUB_TOKEN: ...,
    # "api_key": "...". O nome fica (ajuda a entender), o valor some.
    # O valor pode vir entre aspas duplas, simples, ou ir até o próximo espaço.
    (
        re.compile(
            r"""(\b[A-Za-z0-9_]*(?:SENHA|PASSWORD|PASSWD|TOKEN|API_KEY|APIKEY|SECRET)[A-Za-z0-9_]*["']?\s*[=:]\s*)"""
            r"""(?:"[^"]*"|'[^']*'|[^\s"',;]+)""",
            re.IGNORECASE,
        ),
        r"\1" + MARCA,
    ),
]


def redact(texto):
    """Devolve o texto com os segredos trocados por [REDACTED].

    Aceita None e devolve None, para poder ser usada direto em campos
    opcionais sem precisar de um "if" antes.
    """
    if texto is None:
        return None
    for regex, substituicao in PADROES:
        texto = regex.sub(substituicao, texto)
    return texto
