#!/usr/bin/env python3
"""PreToolUse hook: blocks tool calls that break an active project rule.

Claude Code sends, on standard input, a JSON describing the tool call that
is about to happen. Two kinds of rule can block it:

  - Bash: an active rule with "enforce" (a regex) whose regex matches the
    command.
  - Edit, Write, MultiEdit, NotebookEdit: an active rule with
    "block_edits": true whose "paths" globs match the file being edited
    (relative to the project folder).

To block, the hook prints the reason to stderr and exits with code 2:
Claude Code cancels the call and shows Claude the message. Each block adds
1 to the rule's "violations" and records "last_violation".

Fail-open: if the rules file is missing, corrupt, or anything unexpected
goes wrong, the hook exits 0 and the call goes ahead. A bug in the guard
must never stop the work.

Reading, matching and saving rules is done with memory.py's functions.
"""
import json
import os
import re
import sys

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
# Use CLAUDE_PLUGIN_ROOT when Claude Code provides it; fall back to the
# folder this file lives in, so the script also works when run by hand.
PLUGIN_ROOT = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(HOOKS_DIR)
SCRIPTS_DIR = os.path.join(PLUGIN_ROOT, "scripts")
MEMORY_SCRIPT = os.path.abspath(os.path.join(SCRIPTS_DIR, "memory.py"))

sys.path.insert(0, SCRIPTS_DIR)

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


# ---------------------------------------------------------------------------
# Deciding (no disk writes)
# ---------------------------------------------------------------------------

def relative_to_project(file_path, cwd, project):
    """The file's path relative to the project, with / separators.

    None if the file is outside the project. Symlinks are resolved on both
    sides, so a link cannot be used to reach a protected folder.
    """
    if not os.path.isabs(file_path):
        file_path = os.path.join(cwd or project, file_path)
    real_file = os.path.realpath(file_path)
    real_project = os.path.realpath(project)
    rel = os.path.relpath(real_file, real_project)
    if rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return None
    return rel.replace(os.sep, "/")


def find_violations(data, rules, project):
    """Return (hits, target): the active rules this tool call breaks, and
    what it acts on (the command, or the file's project-relative path)."""
    from memory import path_matches

    tool = data.get("tool_name")
    tool_input = data.get("tool_input") or {}
    active = [r for r in rules if isinstance(r, dict) and r.get("status") == "active"]

    if tool == "Bash":
        command = tool_input.get("command")
        if not isinstance(command, str) or not command:
            return [], None
        hits = []
        for rule in active:
            pattern = rule.get("enforce")
            if not pattern:
                continue
            try:
                if re.search(pattern, command):
                    hits.append(rule)
            except re.error:
                continue  # a broken regex skips only its own rule
        return hits, command

    if tool in EDIT_TOOLS:
        file_path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if not isinstance(file_path, str) or not file_path:
            return [], None
        rel = relative_to_project(file_path, data.get("cwd"), project)
        if rel is None:
            return [], None  # outside the project: not ours to guard
        hits = [
            r for r in active
            if r.get("block_edits") and path_matches(rel, r.get("paths"))
        ]
        return hits, rel

    return [], None  # a tool the guard does not know about


# ---------------------------------------------------------------------------
# Recording and explaining
# ---------------------------------------------------------------------------

def record_violations(hit_ids):
    """Add 1 to "violations" and set "last_violation" on each rule hit."""
    from memory import load_rules, save_rules, utc_now

    now = utc_now()
    rules = load_rules()
    for rule in rules:
        if rule.get("id") in hit_ids:
            rule["violations"] = (rule.get("violations") or 0) + 1
            rule["last_violation"] = now
    save_rules(rules)


def format_message(hits, tool, target):
    """The text Claude sees when a call is blocked."""
    if tool == "Bash":
        action = "This command was blocked"
        instead = (
            "Do the task in a way that follows the rule (for example, use the tool "
            "or command the rule asks for). If it cannot be done without breaking "
            "the rule, stop and ask the person."
        )
    else:
        action = f"This edit to {target} was blocked"
        instead = (
            f"Leave {target} unchanged. If the task really needs this file changed, "
            "stop and ask the person."
        )

    lines = [f"{action} by a project rule (never-say-it-twice)."]
    for rule in hits:
        date = (rule.get("when") or "")[:10] or "an unknown date"
        lines += [
            "",
            f"Rule: {rule.get('rule')} [{rule.get('id')}]",
            f"Why: {rule.get('why')}",
            f"Agreed by {rule.get('who') or 'unknown'} on {date}.",
        ]
    lines += ["", f"What to do instead: {instead}", ""]
    lines.append(
        "If the person explicitly says this rule no longer applies, retire it "
        "first and then retry:"
    )
    for rule in hits:
        lines.append(
            f'  python3 "{MEMORY_SCRIPT}" retire {rule.get("id")} '
            '--reason "<what the person said>"'
        )
    lines.append(
        "Do not work around this block (rewording the command, using another "
        "tool, or changing the file some other way)."
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    try:
        from memory import load_rules, project_dir

        data = json.load(sys.stdin)
        if not isinstance(data, dict):
            return 0
        hits, target = find_violations(data, load_rules(), project_dir())
        if not hits:
            return 0
        message = format_message(hits, data.get("tool_name"), target)
    except Exception:
        return 0  # fail-open: a missing/corrupt file or a bug never blocks work

    try:
        record_violations({r.get("id") for r in hits})
    except Exception:
        pass  # failing to count must not turn a valid block into an allow

    print(message, file=sys.stderr)
    return 2  # exit code 2 = block the tool call


if __name__ == "__main__":
    sys.exit(main())
