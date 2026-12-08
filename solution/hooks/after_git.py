#!/usr/bin/env python3
"""PostToolUse hook for Bash: ends rules whose --expires condition happened
during the session, such as a branch merged with git merge or git pull.

It runs memory.expire_rules() only when some part of the command that ran
starts with git (git merge, cd web && git pull...). Each rule that ends is
added to Claude's context with hookSpecificOutput.additionalContext. On
any error it prints nothing; it always exits 0.
"""
import json
import os
import re
import sys

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
# Use CLAUDE_PLUGIN_ROOT when Claude Code provides it; fall back to the
# folder this file lives in, so the script also works when run by hand.
PLUGIN_ROOT = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(HOOKS_DIR)
sys.path.insert(0, os.path.join(PLUGIN_ROOT, "scripts"))
sys.path.insert(0, HOOKS_DIR)


def runs_git(command):
    """True if a part of the command starts with git (after VAR=value)."""
    from guard import executed_parts

    for part in executed_parts(command):
        words = part.split()
        while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
            words.pop(0)
        if words and os.path.basename(words[0]) == "git":
            return True
    return False


def main():
    try:
        data = json.load(sys.stdin)
        command = (data.get("tool_input") or {}).get("command")
        if not isinstance(command, str) or not runs_git(command):
            return 0
        from memory import ended_line, expire_rules

        ended = expire_rules()
        if ended:
            print(json.dumps({
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": "\n".join(ended_line(r) for r in ended),
                }
            }))
    except Exception:
        pass  # never get in the way of the work
    return 0


if __name__ == "__main__":
    sys.exit(main())
