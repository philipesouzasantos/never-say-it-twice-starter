#!/usr/bin/env python3
"""SessionStart hook: shows Claude the project's rules at the start of a session.

Claude Code runs this at startup, on resume, after /clear and after
compaction, and adds what we print to stdout to Claude's context.

Before anything else, rules whose --expires condition happened are marked
expired (memory.expire_rules), and each one gets a line saying it ended.

Output:
  - one line per rule that just ended;
  - one line per active global rule (rule, why, who, date, id);
  - one line saying how many active rules are scoped to paths (they are
    shown when work reaches those folders, not here);
  - up to 5 "Possibly stale" lines: paths and commands in CLAUDE.md,
    CLAUDE.local.md or the rules that no longer exist (scripts/staleness.py);
  - up to 3 "Possible duplicates" lines: active rules that look alike
    (scripts/tidy.py), to be merged with supersede;
  - a short instruction on how to record a new decision.
With no active rules at all, only the instruction is printed.

After /clear or compaction (source "clear" or "compact") the context is
gone, so the list of path-scoped rules already shown in this session is
cleared: the guard shows them again when work reaches their paths.

Reading the rules is done by memory.py; this file only formats them.
The hook never blocks a session: on any error it still prints the
instruction and exits 0.
"""
import json
import os
import sys

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
# Use CLAUDE_PLUGIN_ROOT when Claude Code provides it; fall back to the
# folder this file lives in, so the script also works when run by hand.
PLUGIN_ROOT = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(HOOKS_DIR)
SCRIPTS_DIR = os.path.join(PLUGIN_ROOT, "scripts")
MEMORY_SCRIPT = os.path.join(SCRIPTS_DIR, "memory.py")

sys.path.insert(0, SCRIPTS_DIR)


def sentence(text):
    """Strip the text and end it with a period unless it already ends a sentence."""
    text = (text or "").strip()
    if text and text[-1] not in ".!?":
        text += "."
    return text


def format_line(rule):
    """'- Use pnpm, not npm. Why: the lockfile is pnpm's. (Philipe, 2026-12-07) [r-1a2b3c4d]'"""
    date = (rule.get("when") or "")[:10]  # ISO timestamp -> YYYY-MM-DD
    who = rule.get("who") or "unknown"
    lesson = " (lesson)" if rule.get("kind") == "lesson" else ""
    return (
        f"- {sentence(rule.get('rule'))}{lesson} Why: {sentence(rule.get('why'))} "
        f"({who}, {date}) [{rule.get('id')}]"
    )


def instruction():
    return (
        "To record a new decision the person states, run: "
        f'python3 "{MEMORY_SCRIPT}" add --rule "<the rule>" --why "<the reason>" '
        '[--paths "<glob>,<glob>"] [--expires branch_merged:<branch>|date:YYYY-MM-DD|file_missing:<path>|file_exists:<path>|tag_exists:<tag>]'
    )


def duplicate_lines(active):
    """Up to 3 lines about active rules that look like duplicates."""
    try:
        from tidy import duplicate_line, find_duplicates

        return [duplicate_line(a, b) for a, b, _ in find_duplicates(active)]
    except Exception:
        return []


def build_output(rules, ended=(), stale=()):
    """The full text to print, given every rule from the file, the rules
    that just ended and the stale-instruction lines."""
    from memory import ended_line

    active = [r for r in rules if r.get("status") == "active"]
    global_rules = [r for r in active if not r.get("paths")]
    scoped_count = len(active) - len(global_rules)

    lines = [ended_line(r) for r in ended]
    if global_rules:
        lines.append("Project rules agreed earlier (never-say-it-twice). Follow them:")
        lines.extend(format_line(r) for r in global_rules)
    if scoped_count:
        noun = "rule applies" if scoped_count == 1 else "rules apply"
        lines.append(
            f"{scoped_count} more {noun} only to specific paths; "
            "they are shown when work reaches those folders."
        )
    if stale:
        lines.extend(stale)
    lines.extend(duplicate_lines(active))
    if lines:
        lines.append("")
    lines.append(instruction())
    return "\n".join(lines)


def forget_shown_rules(data):
    """After /clear or compaction, forget which scoped rules were shown."""
    from memory import clear_shown

    if isinstance(data, dict) and data.get("source") in ("clear", "compact"):
        clear_shown(data.get("session_id"))


def main():
    try:
        forget_shown_rules(json.load(sys.stdin))
    except Exception:
        pass  # no or bad input: nothing to clear
    try:
        from memory import expire_rules
        ended = expire_rules()
    except Exception:  # no git, a locked or corrupt file: rules stay as they are
        ended = []
    try:
        from memory import load_rules
        rules = load_rules()
    except Exception:  # unreadable or corrupt rules file: never block the session
        rules = []
    try:
        from staleness import find_stale
        stale = find_stale()
    except Exception:
        stale = []
    try:
        print(build_output(rules, ended, stale))
    except Exception:
        print(instruction())
    return 0


if __name__ == "__main__":
    sys.exit(main())
