#!/usr/bin/env python3
"""UserPromptSubmit hook: nudges Claude to record decisions the user states.

Claude Code sends, on standard input, a JSON with the user's message in the
"prompt" field. If the message contains a phrase that typically states a
decision or convention ("from now on", "we agreed", "don't ... until"...),
we print a reminder of at most 3 lines; Claude Code adds it to Claude's
context. Otherwise we print nothing.

The check is case-insensitive and deliberately broad: the reminder itself
tells Claude to ignore it when the message is only a one-off task.
The hook never blocks the message: it always exits 0.
"""
import json
import os
import re
import sys

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
# Use CLAUDE_PLUGIN_ROOT when Claude Code provides it; fall back to the
# folder this file lives in, so the script also works when run by hand.
PLUGIN_ROOT = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(HOOKS_DIR)
MEMORY_SCRIPT = os.path.join(PLUGIN_ROOT, "scripts", "memory.py")

# Apostrophe: straight (') or typographic (’), and sometimes left out ("dont").
_APOS = "['’]?"

# Whole words/phrases (\b on both sides), so "never" does not match "nevertheless".
_PHRASES = [
    r"from now on",
    r"going forward",
    r"always",
    r"never",
    r"we decided",
    r"we agreed",
    rf"let{_APOS}s not",
    r"stop using",
    r"instead of",
    r"because",
    r"the reason is",
    r"remember that",
    r"make sure to",
    rf"that{_APOS}s wrong",
    r"actually",
]

DECISION_PATTERNS = [re.compile(rf"\b{p}\b", re.IGNORECASE) for p in _PHRASES] + [
    # "don't ... until" / "do not ... until", in the same message.
    re.compile(rf"\b(?:don{_APOS}t|do not)\b.*?\buntil\b", re.IGNORECASE | re.DOTALL),
]


def find_decision_phrase(prompt):
    """Return the first decision phrase found in the prompt, or None."""
    if not isinstance(prompt, str):
        return None
    for pattern in DECISION_PATTERNS:
        match = pattern.search(prompt)
        if match:
            return match.group(0)
    return None


def reminder(phrase):
    """The reminder text: at most 3 lines."""
    if len(phrase) > 40:  # a long "don't ... until" match: show only the ends
        phrase = phrase[:15] + " ... " + phrase[-10:]
    return "\n".join([
        f'This message may state a project decision or convention (it says "{phrase}").',
        f'If so, record it with the remember skill: python3 "{MEMORY_SCRIPT}" add '
        "(or supersede <id>), with --why, --who, --source, and --paths/--expires when they apply.",
        "If it is only a one-off request for the current task, ignore this.",
    ])


def main():
    try:
        data = json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return 0  # unexpected input: say nothing, never block the message
    if not isinstance(data, dict):
        return 0
    phrase = find_decision_phrase(data.get("prompt"))
    if phrase:
        print(reminder(phrase))
    return 0


if __name__ == "__main__":
    sys.exit(main())
