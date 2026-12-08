#!/usr/bin/env python3
"""PostToolUseFailure and PostToolUse hook for Bash: learns from commands
that failed.

On a failed Bash command (PostToolUseFailure, whose "error" field starts
with "Exit code N"):
  - expected failures are ignored: grep/rg/diff/cmp finding nothing or a
    difference (exit 1), test, [, [[, which, command -v,
    git diff --exit-code/--quiet, interrupts and the plugin's own commands;
  - otherwise the command, the last 5 lines of the error and the time are
    kept in a temporary file per session (at most the 5 most recent). Both
    go through redact() first, so a secret never reaches the disk;
  - an active lesson (memory.py add --kind lesson) that mentions this
    command, or the same program with the same main arguments, is added to
    Claude's context, at most once per lesson per session.

On a Bash command that worked (PostToolUse): if failures from the last 10
minutes are pending, Claude gets a short message with each failed command,
its error and the command that worked, asking it to record a lesson with
the remember skill if this shows how the project really works. Each
failure is shown once and then removed. Commands that only look around
(ls, cat, pwd, echo, cd, grep, rg) do not count as the recovery.

Fail-open: on any error it prints nothing; it always exits 0.
"""
import datetime
import json
import os
import re
import sys

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
# Use CLAUDE_PLUGIN_ROOT when Claude Code provides it; fall back to the
# folder this file lives in, so the script also works when run by hand.
PLUGIN_ROOT = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(HOOKS_DIR)
SCRIPTS_DIR = os.path.join(PLUGIN_ROOT, "scripts")
MEMORY_SCRIPT = os.path.join(SCRIPTS_DIR, "memory.py")
sys.path.insert(0, SCRIPTS_DIR)
sys.path.insert(0, HOOKS_DIR)

MAX_FAILURES = 5        # failures kept per session
ERROR_LINES = 5         # lines of the error kept
RECOVERY_MINUTES = 10   # a failure older than this no longer counts
MAX_COMMAND_CHARS = 300
MAX_LINE_CHARS = 200

# Programs whose exit 1 means "nothing found" or "different", not an error.
NO_MATCH_PROGRAMS = {"grep", "egrep", "fgrep", "rg", "diff", "cmp"}
# Programs that answer a yes/no question with their exit code.
QUESTION_PROGRAMS = {"test", "[", "[[", "which"}
# Programs put before the real one.
PREFIX_PROGRAMS = {"sudo", "env", "exec", "nohup", "time", "nice"}
# Commands that only look around: they are not the command that fixed things.
LOOK_PROGRAMS = {"ls", "cat", "pwd", "echo", "cd", "grep", "egrep", "fgrep", "rg"}


# ---------------------------------------------------------------------------
# Reading a command
# ---------------------------------------------------------------------------

def parts_of(command):
    """The command's parts (split on |, &&, || and ;) as word lists."""
    from guard import split_command, split_parts

    tokens = split_command(command)
    parts = split_parts(tokens)
    if parts is None:  # subshells: read it as one part
        parts = [[t for t in tokens if t not in ("(", ")")]]
    return [p for p in parts if p]


def program_words(words):
    """The words from the real program on: without VAR=value, sudo, env...
    The program is reduced to its file name (/usr/bin/grep -> grep)."""
    words = list(words)
    while words and (
        re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0])
        or os.path.basename(words[0]) in PREFIX_PROGRAMS
    ):
        words.pop(0)
    if words:
        words[0] = os.path.basename(words[0])
    return words


def exit_code(error):
    """The N of "Exit code N" on the error's first line, or None."""
    match = re.match(r"\s*Exit code (\d+)", error or "")
    return int(match.group(1)) if match else None


def is_plugin_command(command, parts):
    """True if the command runs the plugin's own scripts."""
    from guard import is_plugin_call

    if ".claude/never-say-it-twice" in command or "CLAUDE_PLUGIN_ROOT" in command:
        return True
    if os.path.realpath(SCRIPTS_DIR) in command or SCRIPTS_DIR in command:
        return True
    cwd = os.getcwd()
    return any(is_plugin_call(p, cwd) for p in parts)


def is_expected_failure(command, code):
    """True for failures that are an answer, not a problem."""
    parts = parts_of(command)
    if not parts or is_plugin_command(command, parts):
        return True
    # The exit status of a list or a pipeline is the one of its last part.
    words = program_words(parts[-1])
    if not words:
        return False
    program = words[0]
    if program in QUESTION_PROGRAMS:
        return True
    if program == "command" and len(words) > 1 and words[1] in ("-v", "-V"):
        return True
    if program in NO_MATCH_PROGRAMS and code in (1, None):
        return True
    if program == "git" and "diff" in words and (
        "--exit-code" in words or "--quiet" in words
    ):
        return True
    return False


def only_looks_around(command):
    """True if every part of the command is ls, cat, pwd, echo, cd or grep."""
    parts = parts_of(command)
    for part in parts:
        words = program_words(part)
        if words and words[0] not in LOOK_PROGRAMS:
            return False
    return True


def command_keys(command):
    """Texts that name what the command runs: per part, the program with
    its first two arguments ("python3 -m unittest", "git push origin"), and
    the program with its first argument when that is not an option
    ("git push"). A part with no arguments gives only the program."""
    keys = []
    for part in parts_of(command):
        words = [w for w in program_words(part) if w]
        if not words or words[0] in LOOK_PROGRAMS:
            continue
        if len(words) == 1:
            keys.append(words[0])
            continue
        keys.append(" ".join(words[:3]))
        if not words[1].startswith("-"):
            keys.append(" ".join(words[:2]))
    return keys


def mentions(text, phrase):
    """True if phrase appears in text as whole words."""
    if not phrase:
        return False
    pattern = r"(?<![\w-])" + re.escape(phrase) + r"(?![\w-])"
    return re.search(pattern, text) is not None


# ---------------------------------------------------------------------------
# Per-session files
# ---------------------------------------------------------------------------

def state_file(session_id, name):
    """<tmp>/never-say-it-twice/<session>.<name>.json, or None."""
    from memory import shown_state_file

    base = shown_state_file(session_id)
    if not base:
        return None
    return base[: -len(".json")] + f".{name}.json"


def load_list(path):
    """A JSON list from the file; any problem gives an empty list."""
    if not path:
        return []
    try:
        with open(path, encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, list) else []
    except Exception:
        return []


def save_list(path, items):
    """Write the list atomically, readable only by the user. Errors are ignored."""
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(items, f)
        os.replace(tmp, path)
    except Exception:
        pass


def remove_file(path):
    try:
        if path:
            os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Text that is kept or shown
# ---------------------------------------------------------------------------

def shorten(text, limit):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def clean_command(command):
    """The command, redacted, then shortened (redact first, so cutting it
    can never leave half a secret that the patterns no longer see)."""
    from redact import redact

    return shorten(redact(command), MAX_COMMAND_CHARS)


def error_tail(error):
    """The last ERROR_LINES non-empty lines of the error, redacted. The
    "Exit code N" line is kept only when there is no other output."""
    from redact import redact

    lines = redact(error or "").splitlines()
    if lines and exit_code(lines[0]) is not None and len(lines) > 1:
        lines = lines[1:]
    lines = [shorten(line, MAX_LINE_CHARS) for line in lines if line.strip()]
    return lines[-ERROR_LINES:]


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def recent(failures, now):
    """The failures from the last RECOVERY_MINUTES minutes."""
    from memory import parse_time

    limit = now - datetime.timedelta(minutes=RECOVERY_MINUTES)
    kept = []
    for failure in failures:
        if not isinstance(failure, dict):
            continue
        when = parse_time(failure.get("time"))
        if when and limit <= when <= now + datetime.timedelta(minutes=1):
            kept.append(failure)
    return kept


def context_output(event, text):
    return json.dumps({
        "hookSpecificOutput": {"hookEventName": event, "additionalContext": text}
    })


# ---------------------------------------------------------------------------
# The two events
# ---------------------------------------------------------------------------

def matching_lessons(command, session_id):
    """Active lessons that mention the command, not yet shown this session."""
    from memory import load_rules

    clean = clean_command(command)
    keys = command_keys(command)
    path = state_file(session_id, "lessons")
    shown = set(i for i in load_list(path) if isinstance(i, str))
    found = []
    for rule in load_rules():
        if rule.get("status") != "active" or rule.get("kind") != "lesson":
            continue
        if rule.get("id") in shown:
            continue
        text = " ".join(str(rule.get(k) or "") for k in ("rule", "why", "source"))
        if mentions(text, clean) or any(mentions(text, key) for key in keys):
            found.append(rule)
    if found:
        save_list(path, sorted(shown | {r["id"] for r in found}))
    return found


def on_failure(data):
    """Keep the failure; return the context text for matching lessons."""
    if data.get("is_interrupt"):
        return None
    command = (data.get("tool_input") or {}).get("command")
    if not isinstance(command, str) or not command.strip():
        return None
    error = data.get("error")
    error = error if isinstance(error, str) else ""
    if is_expected_failure(command, exit_code(error)):
        return None

    session_id = data.get("session_id")
    path = state_file(session_id, "failures")
    if path:
        failures = recent(load_list(path), now_utc())
        failures.append({
            "command": clean_command(command),
            "error": error_tail(error),
            "time": now_utc().isoformat(timespec="seconds"),
        })
        save_list(path, failures[-MAX_FAILURES:])

    lessons = matching_lessons(command, session_id)
    if not lessons:
        return None
    lines = ["A lesson recorded earlier applies to this failed command (never-say-it-twice):"]
    for rule in lessons:
        lines.append(f"- {rule.get('rule')} Why: {rule.get('why')} [{rule.get('id')}]")
    return "\n".join(lines)


def on_success(data):
    """Return the recovery message if failures are pending, and clear them."""
    command = (data.get("tool_input") or {}).get("command")
    if not isinstance(command, str) or not command.strip():
        return None
    parts = parts_of(command)
    if is_plugin_command(command, parts) or only_looks_around(command):
        return None
    path = state_file(data.get("session_id"), "failures")
    stored = load_list(path)
    if not stored:
        return None
    pending = recent(stored, now_utc())
    remove_file(path)  # shown once; old ones are dropped too
    if not pending:
        return None

    today = now_utc().date().isoformat()
    lines = ["Earlier Bash commands failed and then this one worked (never-say-it-twice):"]
    for failure in pending:
        error = " | ".join(failure.get("error") or []) or "no output"
        lines.append(f"- failed: `{failure.get('command')}`")
        lines.append(f"  error: {error}")
    lines.append(f"- worked: `{clean_command(command)}`")
    lines.append(
        "If this shows how the project really works (the right command, a needed "
        "setup step, the right folder), record a lesson with the remember skill: "
        f'python3 "{MEMORY_SCRIPT}" add --kind lesson --rule "<the right way, imperative>" '
        '--why "<the real error, summarised>" '
        f'--source "learned from a failed command on {today}: <the failed command>". '
        "If they are unrelated, or the failure was a one-off (a typo, the network "
        "down), ignore this."
    )
    return "\n".join(lines)


def main():
    try:
        data = json.load(sys.stdin)
        if not isinstance(data, dict) or data.get("tool_name", "Bash") != "Bash":
            return 0
        event = data.get("hook_event_name")
        if event == "PostToolUseFailure":
            text = on_failure(data)
        elif event == "PostToolUse":
            text = on_success(data)
        else:
            return 0
        if text:
            print(context_output(event, text))
    except Exception:
        pass  # never get in the way of the work
    return 0


if __name__ == "__main__":
    sys.exit(main())
