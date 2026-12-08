#!/usr/bin/env python3
"""UserPromptSubmit hook: nudges Claude to record decisions the user states.

Claude Code sends, on standard input, a JSON with the user's message in the
"prompt" field. We look for two groups of phrases (case-insensitive):

  - a repeated or broken rule ("I told you", "again", "you keep"...): the
    reminder asks Claude to record the rule WITH blocking (--enforce or
    --block-edits), so the guard hook stops the action next time;
  - a decision or convention ("from now on", "we agreed", "don't ... until"...):
    the reminder asks Claude to record it with the remember skill.

Quoted text does not count: words between double quotes ("..." or the
typographic kind), inside backticks or code fences, or on lines that start
with > are the user citing something, not saying it.

The first group wins when both appear. The reminder is at most 3 lines;
Claude Code adds it to Claude's context. With no match we print nothing.

The check is deliberately broad: the reminder itself tells Claude to ignore
it when it does not apply. The hook never blocks the message: it always
exits 0.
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

# Phrases that say a rule is being repeated because it was broken.
_REPEAT_PHRASES = [
    r"again",
    r"I told you",
    r"I already said",
    r"I said not to",
    r"how many times",
    r"you keep",
    r"stop doing",
    r"still doing",
]

REPEAT_PATTERNS = [re.compile(rf"\b{p}\b", re.IGNORECASE) for p in _REPEAT_PHRASES]

DECISION_PATTERNS = [re.compile(rf"\b{p}\b", re.IGNORECASE) for p in _PHRASES] + [
    # "don't ... until" / "do not ... until", in the same message.
    re.compile(rf"\b(?:don{_APOS}t|do not)\b.*?\buntil\b", re.IGNORECASE | re.DOTALL),
]


# Quoted text, removed before matching. Fences come before single backticks.
QUOTED_PATTERNS = [
    re.compile(r"```.*?```", re.DOTALL),
    re.compile(r"`[^`]*`"),
    re.compile(r'"[^"]*"'),
    re.compile(r"“[^”]*”"),
]
QUOTE_LINE = re.compile(r"^[ \t]*>.*$", re.MULTILINE)


def strip_quoted(prompt):
    """The prompt without quoted text: lines starting with >, code fences,
    `...` and "..." (also “...”). An unclosed quote is left as it is."""
    text = QUOTE_LINE.sub(" ", prompt)
    for pattern in QUOTED_PATTERNS:
        text = pattern.sub(" ", text)
    return text


def _first_match(patterns, prompt):
    if not isinstance(prompt, str):
        return None
    prompt = strip_quoted(prompt)
    for pattern in patterns:
        match = pattern.search(prompt)
        if match:
            return match.group(0)
    return None


def find_repeat_phrase(prompt):
    """Return the first "rule repeated / broken again" phrase found, or None."""
    return _first_match(REPEAT_PATTERNS, prompt)


def find_decision_phrase(prompt):
    """Return the first decision phrase found in the prompt, or None."""
    return _first_match(DECISION_PATTERNS, prompt)


def _short(phrase):
    if len(phrase) > 40:  # a long "don't ... until" match: show only the ends
        phrase = phrase[:15] + " ... " + phrase[-10:]
    return phrase


def repeat_reminder(phrase):
    """Reminder for a rule repeated because it was broken: at most 3 lines."""
    return "\n".join([
        f'The user seems to be repeating a rule that was broken (it says "{_short(phrase)}").',
        f'Record it WITH blocking using the remember skill: run python3 "{MEMORY_SCRIPT}" list, '
        "then supersede <id> if the rule is already there, or add with --source quoting the line "
        "if it is only in CLAUDE.md; use --enforce '<regex>' for a command, or --block-edits "
        "with --paths for files.",
        "Then confirm to the user that next time the action will be blocked. "
        "If the user is not repeating a rule, ignore this.",
    ])


def reminder(phrase):
    """Reminder for a decision or convention: at most 3 lines."""
    phrase = _short(phrase)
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
    prompt = data.get("prompt")
    phrase = find_repeat_phrase(prompt)
    if phrase:
        print(repeat_reminder(phrase))
        return 0
    phrase = find_decision_phrase(prompt)
    if phrase:
        print(reminder(phrase))
    return 0


if __name__ == "__main__":
    sys.exit(main())
