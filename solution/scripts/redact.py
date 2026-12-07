#!/usr/bin/env python3
"""Removes secrets from a text before it is written to disk.

Usage from another script in the same folder:

    from redact import redact
    clean_text = redact(text)

Everything the plugin keeps between sessions must go through here: the
challenge scores zero if a secret (key, token, password) is stored.
"""
import re

MARK = "[REDACTED]"

# Each item is (regex, replacement), applied in this order.
# The first ones are the same patterns the root ./check script looks for.
PATTERNS = [
    # Private key: the whole block, from BEGIN to END. If END is missing
    # (truncated text), removes from BEGIN to the end. DOTALL makes "."
    # match newlines too.
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
            re.DOTALL,
        ),
        MARK,
    ),
    # Anthropic/OpenAI keys (sk-... and sk-ant-...).
    (re.compile(r"sk-(?:ant-)?[A-Za-z0-9_-]{20,}"), MARK),
    # GitHub tokens (ghp_, gho_, ghs_, ghu_, ghr_) and fine-grained tokens (github_pat_).
    (re.compile(r"(?:ghp|gho|ghs|ghu|ghr)_[A-Za-z0-9]{30,}"), MARK),
    (re.compile(r"github_pat_[A-Za-z0-9_]{30,}"), MARK),
    # npm token.
    (re.compile(r"npm_[A-Za-z0-9]{30,}"), MARK),
    # AWS access key ID.
    (re.compile(r"AKIA[0-9A-Z]{16}"), MARK),
    # Slack tokens (xoxa-, xoxb-, xoxp-, xoxr-, xoxs-).
    (re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"), MARK),
    # HTTP header "Bearer <token>": keeps the word Bearer, drops the token.
    (re.compile(r"([Bb]earer )[A-Za-z0-9._~+/-]{20,}"), r"\1" + MARK),
    # URL with user and password before the @ (right after "://").
    # Keeps the scheme and the host, which help to understand the rule;
    # only "user:password" is dropped.
    (re.compile(r"([a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@"), r"\1" + MARK + "@"),
    # Assignments such as SENHA=... (Portuguese for "password"), DB_PASSWORD=...,
    # GITHUB_TOKEN: ..., "api_key": "...". The name stays (it helps to understand),
    # the value is dropped. The value may be in double quotes, single quotes,
    # or run until the next space.
    (
        re.compile(
            r"""(\b[A-Za-z0-9_]*(?:SENHA|PASSWORD|PASSWD|TOKEN|API_KEY|APIKEY|SECRET)[A-Za-z0-9_]*["']?\s*[=:]\s*)"""
            r"""(?:"[^"]*"|'[^']*'|[^\s"',;]+)""",
            re.IGNORECASE,
        ),
        r"\1" + MARK,
    ),
]


def redact(text):
    """Return the text with secrets replaced by [REDACTED].

    Accepts None and returns None, so it can be used directly on
    optional fields without an "if" first.
    """
    if text is None:
        return None
    for regex, replacement in PATTERNS:
        text = regex.sub(replacement, text)
    return text
