#!/usr/bin/env python3
"""Stores the project's rules: what was agreed, by whom, when and why.

Active rules live in <project>/.claude/never-say-it-twice/rules.jsonl,
one rule per line, as JSON. A rule that stops being active (superseded,
retired, expired) moves to archive.jsonl in the same folder; the hooks read
only rules.jsonl. An old rules.jsonl that still holds inactive rules is
migrated by itself. Subcommands:

    add        create a new rule
    list       show active rules (--all shows every rule)
    supersede  replace a rule with a new one, without deleting the old one
    retire     retire a rule and record the reason
    allow-once let one blocked action through, approved by the person:
               the exception is valid for 30 minutes and for one tool call

add refuses a rule that looks like an active one (scripts/tidy.py): use
supersede <id> if it replaces it, or --force if they really differ. After
add and supersede, lines of CLAUDE.md, CLAUDE.local.md and
.claude/rules/*.md about the same subject are printed as "Check ...", for
Claude to fix; this script never edits them.

add and supersede take --kind decision (the default) or --kind lesson, for
the right way to do something learned from a failed command; list and the
SessionStart hook mark lessons with "(lesson)".

A rule with --expires ends by itself when its condition happens: the hooks
call expire_rules(), which marks it "expired" with a concrete reason.

Example:
    python3 memory.py add --rule "Do not touch src/legacy" \\
        --why "it will be rewritten in the redesign" --paths "src/legacy/**" \\
        --expires branch_merged:redesign --block-edits

--enforce "<regex>" blocks Bash commands that match the regex, and
--block-edits (which needs --paths) blocks edits to files under the rule's
paths; hooks/guard.py does the blocking and counts each one in "violations".

All text goes through redact() before it reaches the disk, so a secret
is never stored.
"""
import argparse
import contextlib
import datetime
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile

from redact import redact

try:
    import fcntl
except ImportError:  # Windows: no file locks, writes are not serialised
    fcntl = None

# Types accepted by --expires (type:value). expire_rules() checks them.
EXPIRY_TYPES = ("branch_merged", "date", "file_missing", "file_exists", "tag_exists")

# Kinds of rule (--kind): a decision people made, or a lesson learned from a
# failed command (hooks/learn.py suggests recording those).
RULE_KINDS = ("decision", "lesson")

# How long an allow-once exception can be used after it was given.
EXCEPTION_MINUTES = 30


class UsageError(Exception):
    """Error caused by what the person typed: shown as a message, not a traceback."""


# ---------------------------------------------------------------------------
# Where the file lives
# ---------------------------------------------------------------------------

def project_dir():
    """Project folder: $CLAUDE_PROJECT_DIR, else the git root, else the current folder."""
    folder = os.environ.get("CLAUDE_PROJECT_DIR")
    if folder:
        return folder
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, check=True,
        )
        return result.stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        # Not a git repository (or git is not even installed).
        return os.getcwd()


def rules_file():
    """Full path of rules.jsonl: the active rules only."""
    return os.path.join(project_dir(), ".claude", "never-say-it-twice", "rules.jsonl")


def archive_file():
    """Full path of archive.jsonl: rules that are no longer active
    (superseded, retired, expired), kept as history. Hooks never read it."""
    return os.path.join(os.path.dirname(rules_file()), "archive.jsonl")


# ---------------------------------------------------------------------------
# Rules already shown in a session (for path-scoped rules)
# ---------------------------------------------------------------------------

def shown_state_file(session_id):
    """Temporary file listing the rule ids already shown in a session.

    None without a usable session id. Only letters, digits, - and _ of the
    id are kept, so it can never point outside the temporary folder.
    """
    safe = re.sub(r"[^A-Za-z0-9_-]", "", str(session_id or ""))
    if not safe:
        return None
    return os.path.join(tempfile.gettempdir(), "never-say-it-twice", safe + ".json")


def load_shown(session_id):
    """Ids already shown in this session. Any failure = none shown, so a
    rule is shown again rather than never."""
    path = shown_state_file(session_id)
    if not path:
        return set()
    try:
        with open(path, encoding="utf-8") as f:
            ids = json.load(f)
        return {i for i in ids if isinstance(i, str)} if isinstance(ids, list) else set()
    except Exception:
        return set()


def save_shown(session_id, ids):
    """Record the ids shown in this session. Failures are ignored."""
    path = shown_state_file(session_id)
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(sorted(ids), f)
        os.replace(tmp, path)
    except Exception:
        pass


def clear_shown(session_id):
    """Forget what was shown in this session (after /clear or compaction)."""
    path = shown_state_file(session_id)
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Reading and writing
# ---------------------------------------------------------------------------

def read_jsonl(path):
    """Every JSON line of a file. Missing file = empty list."""
    if not os.path.exists(path):
        return []
    items = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:  # skip blank lines
                items.append(json.loads(line))
    return items


def write_jsonl(path, items):
    """Rewrite a whole file atomically: a temporary file, then os.replace,
    so a program that dies halfway leaves the old file intact."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        for item in items:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    os.replace(tmp_path, path)


def load_rules():
    """The rules in rules.jsonl: the active ones (an old file not migrated
    yet may still hold others; callers check the status)."""
    return read_jsonl(rules_file())


def load_archive():
    """The rules in archive.jsonl, oldest first."""
    return read_jsonl(archive_file())


def load_all_rules():
    """Active and archived rules, each once (a rule in both files after a
    crash between the two writes counts once, as archived)."""
    archived = load_archive()
    seen = {r.get("id") for r in archived if isinstance(r, dict)}
    active = [r for r in load_rules() if not (isinstance(r, dict) and r.get("id") in seen)]
    return archived + active


def append_rule(rule):
    """Append a rule to the end of the file (used by add)."""
    path = rules_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        # ensure_ascii=False keeps accented characters readable in the file.
        f.write(json.dumps(rule, ensure_ascii=False) + "\n")


@contextlib.contextmanager
def rules_lock():
    """Hold an exclusive lock on the rules file while reading and saving it,
    so two hooks or commands cannot both use one exception or lose each
    other's changes. The lock file lives in the temporary folder, not in
    the project. Raises OSError if the lock cannot be taken."""
    if fcntl is None:
        yield
        return
    key = hashlib.sha256(os.path.realpath(rules_file()).encode()).hexdigest()[:16]
    folder = os.path.join(tempfile.gettempdir(), "never-say-it-twice")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    with open(os.path.join(folder, f"rules-{key}.lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def is_active(rule):
    return not isinstance(rule, dict) or rule.get("status") == "active"


def save_rules(rules):
    """Save the rules: the active ones to rules.jsonl, the others moved to
    the end of archive.jsonl. Call it under rules_lock().

    The archive is written first, then rules.jsonl, both atomically: if the
    program dies in between, a rule is in both files rather than in none,
    and load_all_rules() counts it once.
    """
    active = [r for r in rules if is_active(r)]
    leaving = [r for r in rules if not is_active(r)]
    if leaving:
        archived = load_archive()
        ids = {r.get("id") for r in leaving}
        archived = [r for r in archived if r.get("id") not in ids] + leaving
        write_jsonl(archive_file(), archived)
    write_jsonl(rules_file(), active)


def migrate_rules():
    """Move inactive rules left in an old rules.jsonl to archive.jsonl.
    Call it under rules_lock(). Does nothing when there are none."""
    rules = load_rules()
    if any(not is_active(r) for r in rules):
        save_rules(rules)


# ---------------------------------------------------------------------------
# Building a rule from the arguments
# ---------------------------------------------------------------------------

def utc_now():
    """Current date and time in UTC, ISO format (e.g. 2026-12-05T14:00:00+00:00)."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def git_user_name():
    """The project's git config user.name, or "unknown" if there is none."""
    try:
        result = subprocess.run(
            ["git", "-C", project_dir(), "config", "user.name"],
            capture_output=True, text=True, check=True,
        )
        return result.stdout.strip() or "unknown"
    except (subprocess.CalledProcessError, FileNotFoundError):
        return "unknown"


def parse_paths(text):
    """'src/**, docs/*.md' -> ['src/**', 'docs/*.md']. Empty -> [] (global rule)."""
    if not text:
        return []
    return [redact(p.strip()) for p in text.split(",") if p.strip()]


def parse_expires(text):
    """'date:2026-12-20' -> {'type': 'date', 'value': '2026-12-20'}. Empty -> None."""
    if not text:
        return None
    kind, separator, value = text.partition(":")
    kind, value = kind.strip(), value.strip()
    if not separator or not value:
        raise UsageError(f"--expires must be type:value, got {text!r}")
    if kind not in EXPIRY_TYPES:
        raise UsageError(
            f"--expires: unknown type {kind!r}; use one of: "
            + ", ".join(EXPIRY_TYPES)
        )
    if kind == "date":
        try:
            datetime.date.fromisoformat(value)
        except ValueError:
            raise UsageError(f"--expires date: {value!r} is not a YYYY-MM-DD date")
    return {"type": kind, "value": redact(value)}


def glob_to_regex(glob):
    """Compile a path glob: ** crosses folders, * and ? do not.

    A glob without wildcards also covers everything under it, as a folder
    ("src/legacy" matches "src/legacy/old.py"), and "src/legacy/**" also
    matches the folder "src/legacy" itself.
    """
    glob = glob.strip().replace("\\", "/").rstrip("/")
    while glob.startswith("./"):
        glob = glob[2:]
    has_wildcard = any(c in glob for c in "*?")  # "[" is matched literally below
    out, i = [], 0
    while i < len(glob):
        if glob.startswith("/**", i) and i + 3 == len(glob):
            out.append("(?:/.*)?")  # "dir/**": the folder and everything under it
            i += 3
        elif glob.startswith("**/", i):
            out.append("(?:.*/)?")  # "**/x": x at any depth, including the top
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif glob[i] == "*":
            out.append("[^/]*")
            i += 1
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(glob[i]))
            i += 1
    if not has_wildcard:
        out.append("(?:/.*)?")
    return re.compile("".join(out) + r"\Z", re.DOTALL)


def path_matches(rel_path, globs):
    """True if a project-relative path (with / separators) matches any glob."""
    rel_path = rel_path.replace("\\", "/")
    for glob in globs or []:
        if glob and glob.strip() and glob_to_regex(glob).match(rel_path):
            return True
    return False


def parse_enforce(text):
    """Check that --enforce is a valid regex. Empty -> None."""
    if not text:
        return None
    try:
        re.compile(text)
    except re.error as err:
        raise UsageError(f"--enforce is not a valid regex: {err}")
    return redact(text)


def make_rule(args):
    """Build the rule dictionary. All text goes through redact()."""
    paths = parse_paths(args.paths)
    if args.block_edits and not paths:
        raise UsageError("--block-edits needs --paths: it blocks edits to those paths")
    return {
        "id": "r-" + secrets.token_hex(4),  # e.g. r-1a2b3c4d
        "rule": redact(args.rule),
        "why": redact(args.why),
        "who": redact(args.who or git_user_name()),
        "source": redact(args.source or ""),
        "paths": paths,
        "expires": parse_expires(args.expires),
        "enforce": parse_enforce(args.enforce),
        "block_edits": bool(args.block_edits),
        "when": utc_now(),
        "status": "active",
        "violations": 0,
        "kind": getattr(args, "kind", None) or "decision",
    }


def find_rule(rules, rule_id):
    """Find the rule by id, or raise an error (saying so if it is archived)."""
    for rule in rules:
        if rule["id"] == rule_id:
            return rule
    for rule in load_archive():
        if rule.get("id") == rule_id:
            raise UsageError(
                f"rule {rule_id} is not active (status: {rule.get('status')}); "
                "it is kept in archive.jsonl"
            )
    raise UsageError(f"rule {rule_id} not found")


# ---------------------------------------------------------------------------
# Expiry: rules that end by themselves (--expires)
# ---------------------------------------------------------------------------

GIT_TIMEOUT = 3  # seconds per git call: hooks must stay fast
# Refs that count as the main branch, if they exist.
MAIN_REFS = ("main", "master", "origin/HEAD", "origin/main", "origin/master")


def git_run(*args):
    """(exit code, stdout) of a git command in the project; None if git is
    missing, times out or cannot run."""
    try:
        result = subprocess.run(
            ["git", "-C", project_dir(), *args],
            capture_output=True, text=True, timeout=GIT_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.returncode, result.stdout.strip()


def git_out(*args):
    """stdout of a git command that succeeded, else None."""
    result = git_run(*args)
    return result[1] if result and result[0] == 0 else None


def is_ancestor(commit, ref):
    """True / False, or None if git could not tell."""
    result = git_run("merge-base", "--is-ancestor", commit, ref)
    if result is None or result[0] not in (0, 1):
        return None
    return result[0] == 0


def main_refs():
    """[(name, ref)] of the main branches that exist. origin/HEAD is named
    after the branch it points to."""
    found, seen = [], set()
    for ref in MAIN_REFS:
        sha = git_out("rev-parse", "--verify", "-q", ref + "^{commit}")
        if not sha:
            continue
        name = ref
        if ref == "origin/HEAD":
            name = git_out("rev-parse", "--abbrev-ref", ref) or ref
        if name not in seen:
            seen.add(name)
            found.append((name, ref))
    return found


def merge_commit(tip, ref):
    """The commit on ref that brought tip in: a merge with tip as a parent,
    or tip itself (fast-forward)."""
    out = git_out("rev-list", "--ancestry-path", "--merges", "--parents", f"{tip}..{ref}")
    for line in (out or "").splitlines():
        sha, *parents = line.split()
        if tip in parents[1:]:
            return sha
    return tip


def branch_merged_reason(branch, when):
    """Why a branch counts as merged into the main branch, or None.

    An existing branch is merged if its tip is an ancestor of a main
    branch, and was not one already when the rule was recorded (a branch
    just created from main has no work of its own yet). A branch that no
    longer exists is merged if a merge commit on a main branch, made after
    the rule, names it.
    """
    mains = main_refs()
    tip = (
        git_out("rev-parse", "--verify", "-q", f"refs/heads/{branch}^{{commit}}")
        or git_out("rev-parse", "--verify", "-q", f"refs/remotes/origin/{branch}^{{commit}}")
    )
    if tip:
        for name, ref in mains:
            if not is_ancestor(tip, ref):
                continue
            before = git_out("rev-list", "-1", f"--before={when}", ref)
            if before is None:
                continue  # git failed: cannot tell, keep the rule
            if before and is_ancestor(tip, before) is not False:
                continue  # already on the main branch when the rule was made
            short = git_out("rev-parse", "--short", merge_commit(tip, ref))
            return f"branch {branch} was merged into {name} in commit {short}"
        return None
    named = re.compile(rf"(?:^|[\s'\"/]){re.escape(branch)}(?=$|[\s'\"])")
    for name, ref in mains:
        out = git_out("log", ref, "--merges", f"--since={when}", "--format=%h %s")
        for line in (out or "").splitlines():
            short, _, subject = line.partition(" ")
            if named.search(subject):
                return (
                    f"branch {branch} was merged into {name} in commit {short} "
                    f"(\"{subject}\")"
                )
    return None


def expiry_reason(rule, today=None):
    """Why the rule's expires condition has happened, or None if it has
    not, or cannot be checked."""
    expires = rule.get("expires") or {}
    kind, value = expires.get("type"), expires.get("value")
    if not kind or not value:
        return None
    if kind == "date":
        end = datetime.date.fromisoformat(value)
        if (today or datetime.date.today()) > end:  # "until Friday" holds on Friday
            return f"its end date {value} has passed"
        return None
    if kind in ("file_missing", "file_exists"):
        exists = os.path.exists(os.path.join(project_dir(), value))
        if kind == "file_missing" and not exists:
            return f"{value} no longer exists"
        if kind == "file_exists" and exists:
            return f"{value} now exists"
        return None
    if kind == "tag_exists":
        sha = git_out("rev-parse", "--verify", "-q", f"refs/tags/{value}^{{commit}}")
        return f"tag {value} now exists (commit {sha[:7]})" if sha else None
    if kind == "branch_merged":
        return branch_merged_reason(value, rule.get("when") or "")
    return None


def expire_rules():
    """Mark every active rule whose expires condition happened as expired,
    with expired_reason and expired_at. Returns the rules that ended now.

    A rule whose condition cannot be checked (no git, an error) stays
    active. Callers in hooks must catch errors: this never decides
    whether a session starts or a call goes through.
    """
    with rules_lock():
        rules = load_rules()
        migrate = any(not is_active(r) for r in rules)
        ended = []
        for rule in rules:
            if not isinstance(rule, dict) or rule.get("status") != "active":
                continue
            if not rule.get("expires"):
                continue
            try:
                reason = expiry_reason(rule)
            except Exception:
                reason = None
            if reason:
                rule["status"] = "expired"
                rule["expired_reason"] = redact(reason)
                rule["expired_at"] = utc_now()
                ended.append(rule)
        if ended or migrate:
            save_rules(rules)
    return ended


def ended_line(rule):
    """The line Claude gets about a rule that just ended."""
    return (
        f"Rule {rule.get('id')} ended: {rule.get('expired_reason')}. "
        "It no longer applies; tell the user if it comes up."
    )


# ---------------------------------------------------------------------------
# One-time exceptions (allow-once)
# ---------------------------------------------------------------------------

def parse_time(text):
    """An ISO timestamp as an aware datetime, or None."""
    try:
        value = datetime.datetime.fromisoformat(str(text))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value


def exception_deadline(exception):
    """When an exception stops being usable, or None if its time is unreadable."""
    when = parse_time(exception.get("when"))
    return when + datetime.timedelta(minutes=EXCEPTION_MINUTES) if when else None


def valid_exception(rule, now=None):
    """The first exception of the rule that is unused and less than
    EXCEPTION_MINUTES old, or None."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    for exception in rule.get("exceptions") or []:
        if not isinstance(exception, dict) or exception.get("used"):
            continue
        when, deadline = parse_time(exception.get("when")), exception_deadline(exception)
        if when and deadline and when <= now < deadline:
            return exception
    return None


def exception_status(exception, now=None):
    """'pending until HH:MM UTC', 'used at T on <target>' or 'expired, not used'."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if exception.get("used"):
        return f"used at {exception.get('used_at')} on {exception.get('used_on')}"
    deadline = exception_deadline(exception)
    if deadline and now < deadline:
        return f"pending until {deadline.strftime('%H:%M')} UTC"
    return "expired, not used"


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

def duplicate_message(rule, other, reason):
    return (
        f"a similar active rule exists ({reason}):\n"
        f"    [{other['id']}] {other.get('rule')}\n"
        f"  If the new rule replaces it: python3 \"{os.path.abspath(__file__)}\" "
        f"supersede {other['id']} --rule ... --why ...\n"
        "  If it says the same thing: do not record it.\n"
        "  Only if they are really about different things: run add again with --force."
    )


def print_instruction_checks(rule):
    """Point out lines of CLAUDE.md and friends about the rule's subject.
    Never fails the command: the rule is already saved."""
    try:
        from tidy import check_lines, instruction_lines

        text = check_lines(instruction_lines(rule, project_dir()))
        if text:
            print(text)
    except Exception:
        pass


def cmd_add(args):
    rule = make_rule(args)
    if not args.force:
        from tidy import first_similar

        hit = first_similar(rule, load_rules())
        if hit:
            raise UsageError(duplicate_message(rule, *hit))
    append_rule(rule)
    print(rule["id"])
    print_instruction_checks(rule)


def cmd_list(args):
    rules = load_all_rules() if args.all else load_rules()
    if not args.all:
        rules = [r for r in rules if r["status"] == "active"]
    if not rules:
        print("No rules." if args.all else "No active rules.")
        return
    for rule in rules:
        print(format_rule(rule))
        print()


def is_lesson(rule):
    """True for a rule recorded with --kind lesson."""
    return rule.get("kind") == "lesson"


def format_rule(rule):
    """Readable text for one rule, several lines."""
    lines = [f"[{rule['id']}] {rule['rule']}"]
    if is_lesson(rule):
        lines[0] += "  (lesson)"
    if rule.get("status") != "active":
        lines[0] += f"  ({rule['status']})"
    lines.append(f"    why:     {rule['why']}")
    lines.append(f"    who:     {rule['who']}, at {rule['when']}")
    where = ", ".join(rule["paths"]) if rule.get("paths") else "global"
    lines.append(f"    where:   {where}")
    if rule.get("expires"):
        lines.append(f"    expires: {rule['expires']['type']}:{rule['expires']['value']}")
    if rule.get("enforce"):
        lines.append(f"    blocks commands matching: {rule['enforce']}")
    if rule.get("block_edits"):
        lines.append("    blocks edits to its paths")
    if (rule.get("violations") or 0) > 0:
        last = rule.get("last_violation")
        lines.append(
            f"    violations: {rule['violations']}" + (f" (last: {last})" if last else "")
        )
    if rule.get("source"):
        lines.append(f"    source:  {rule['source']}")
    if rule.get("superseded_by"):
        lines.append(f"    superseded by: {rule['superseded_by']}")
    if rule.get("retired_reason"):
        lines.append(f"    retired: {rule['retired_reason']}")
    if rule.get("expired_reason"):
        lines.append(f"    expired: {rule['expired_reason']} (at {rule.get('expired_at')})")
    for exception in rule.get("exceptions") or []:
        lines.append(
            f"    exception approved by {exception.get('who')}: "
            f"'{exception.get('reason')}' ({exception_status(exception)})"
        )
    return "\n".join(lines)


def cmd_supersede(args):
    rules = load_rules()
    old = find_rule(rules, args.id)
    if old["status"] != "active":
        raise UsageError(f"rule {args.id} is not active (status: {old['status']})")
    new = make_rule(args)
    new["supersedes"] = old["id"]
    # The old rule is not deleted: only its status changes and it points to the new one.
    old["status"] = "superseded"
    old["superseded_by"] = new["id"]
    old["superseded_at"] = new["when"]
    rules.append(new)
    save_rules(rules)  # the old rule moves to archive.jsonl
    print(new["id"])
    print_instruction_checks(new)


def cmd_retire(args):
    rules = load_rules()
    rule = find_rule(rules, args.id)
    if rule["status"] != "active":
        raise UsageError(f"rule {args.id} is not active (status: {rule['status']})")
    rule["status"] = "retired"
    rule["retired_reason"] = redact(args.reason)
    rule["retired_at"] = utc_now()
    save_rules(rules)
    print(f"{rule['id']} retired")


def cmd_allow_once(args):
    rules = load_rules()
    rule = find_rule(rules, args.id)
    if rule["status"] != "active":
        raise UsageError(f"rule {args.id} is not active (status: {rule['status']})")
    if not (rule.get("block_edits") or rule.get("enforce")):
        raise UsageError(f"rule {args.id} blocks nothing, so it needs no exception")
    exception = {
        "reason": redact(args.reason),
        "who": redact(git_user_name()),
        "when": utc_now(),
        "used": False,
    }
    rule.setdefault("exceptions", []).append(exception)
    save_rules(rules)
    print(
        f"{rule['id']}: one action allowed, {exception_status(exception)}. "
        "Retry it once; the rule still applies after that."
    )


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def add_rule_arguments(parser):
    """The fields of a rule, shared by add and supersede."""
    parser.add_argument("--rule", required=True, help="the rule, in one sentence")
    parser.add_argument("--why", required=True, help="the reason")
    parser.add_argument("--who", default="", help="who asked for it (default: git user.name)")
    parser.add_argument("--source", default="", help="the original sentence or context")
    parser.add_argument("--paths", default="", help="comma-separated globs; empty = global")
    parser.add_argument("--expires", default="", help="type:value, e.g. date:2026-12-20")
    parser.add_argument("--enforce", default="", help="regex of commands to block")
    parser.add_argument(
        "--block-edits", action="store_true",
        help="block edits to files under --paths (needs --paths)",
    )
    parser.add_argument(
        "--kind", choices=RULE_KINDS, default="decision",
        help="decision (default) or lesson: learned from a failed command",
    )


def build_parser():
    parser = argparse.ArgumentParser(description="Project rules (never-say-it-twice).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="create a rule")
    add_rule_arguments(p_add)
    p_add.add_argument(
        "--force", action="store_true",
        help="record it even if a similar active rule exists",
    )
    p_add.set_defaults(func=cmd_add)

    p_list = sub.add_parser("list", help="show active rules")
    p_list.add_argument("--all", action="store_true", help="include inactive rules")
    p_list.set_defaults(func=cmd_list)

    p_sup = sub.add_parser("supersede", help="replace a rule with a new one")
    p_sup.add_argument("id")
    add_rule_arguments(p_sup)
    p_sup.set_defaults(func=cmd_supersede)

    p_ret = sub.add_parser("retire", help="retire a rule")
    p_ret.add_argument("id")
    p_ret.add_argument("--reason", required=True, help="why it no longer applies")
    p_ret.set_defaults(func=cmd_retire)

    p_once = sub.add_parser(
        "allow-once", help="let one blocked action through, approved by the person"
    )
    p_once.add_argument("id")
    p_once.add_argument(
        "--reason", required=True, help="the person's words approving this action"
    )
    p_once.set_defaults(func=cmd_allow_once)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        try:
            with rules_lock():
                migrate_rules()  # an old rules.jsonl with inactive rules
        except (OSError, ValueError):
            pass  # list still works; commands that save will report errors
        if args.command == "list":
            args.func(args)
        else:
            with rules_lock():  # commands that change the file
                args.func(args)
    except UsageError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    except OSError as err:  # the rules file or its lock cannot be used
        print(f"error: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
