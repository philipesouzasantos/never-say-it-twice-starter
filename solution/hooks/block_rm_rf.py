#!/usr/bin/env python3
"""PreToolUse hook for the Bash tool: blocks commands with rm -rf.

Claude Code sends, on standard input, a JSON describing the tool call
that is about to happen. We read tool_input.command and, if it is a
recursive and forced rm, exit with code 2: Claude Code cancels the call
and shows Claude what we wrote to stderr.
"""
import json
import re
import sys

# "rm" as a command (at the start, or after ; & | ( ` or whitespace), followed
# by options that together include recursive (-r/-R/--recursive) and forced
# (-f/--force), in any order: -rf, -fr, -Rf, -r -f, --recursive --force...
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
        return 0  # unexpected input: do not block (fail open)

    command = (data.get("tool_input") or {}).get("command", "")
    if not isinstance(command, str) or not is_rm_rf(command):
        return 0  # allow the command

    print(
        "Blocked by the never-say-it-twice plugin: the command uses 'rm -rf', "
        "which deletes files recursively and without confirmation, with no way to undo it. "
        "Delete specific files without -rf, or ask the person to run the command themselves.",
        file=sys.stderr,
    )
    return 2  # exit code 2 = block the tool call


if __name__ == "__main__":
    sys.exit(main())
