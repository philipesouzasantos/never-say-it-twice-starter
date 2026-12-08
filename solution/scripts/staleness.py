#!/usr/bin/env python3
"""Finds instructions that went stale: paths and commands that no longer exist.

Called by the SessionStart hook. It reads CLAUDE.md and CLAUDE.local.md at
the project root, and the active rules in the rules file, and looks for:

  - file paths quoted in backticks, or in a rule's paths, that no longer
    exist. git is asked whether each was renamed, and to what
    (git log --diff-filter=R --name-status);
  - commands quoted in backticks, npm/pnpm/yarn run <script>, npm test and
    make <target>, whose script is not in package.json or whose target is
    not in the Makefile, with a similar script suggested when there is one.

URLs, long code blocks and generic example paths (path/to, foo, <name>...)
are ignored. Everything is fail-open: find_stale() never raises, and a
missing git, package.json or Makefile only means fewer findings.

Run by hand to see the findings: python3 staleness.py
"""
import difflib
import json
import os
import re
import subprocess
import sys

MAX_ITEMS = 5
LONG_BLOCK_LINES = 3  # fenced code blocks longer than this are skipped
GIT_TIMEOUT = 3
RENAME_HISTORY = 2000  # commits of history searched for renames

URL = re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://\S+")
BACKTICK = re.compile(r"`([^`\n]+)`")
FENCE = re.compile(r"^\s*(```|~~~)")
EXTENSION = re.compile(r"\.[A-Za-z][A-Za-z0-9]{0,7}$")
# Placeholder characters and generic names that mark an example, not a real path.
PLACEHOLDER_CHARS = set("<>{}$*?[]|")
GENERIC_NAMES = {
    "foo", "bar", "baz", "qux", "example", "examples", "xxx", "file", "files",
    "dir", "folder", "something", "name", "your", "my",
}

SCRIPT_RUN = re.compile(r"\b(npm|pnpm|yarn)\s+run\s+([\w:.-]+)")
SCRIPT_TEST = re.compile(r"\b(npm|pnpm|yarn)\s+(test)\b")
MAKE = re.compile(r"(?:^|&&|;|\|\|)\s*make\s+(?:-\S+\s+)*([A-Za-z0-9_][\w.-]*)")
MAKE_TARGET = re.compile(r"^([^\s:=#][^:=#]*?)\s*::?(?!=)", re.MULTILINE)


# ---------------------------------------------------------------------------
# Reading the sources
# ---------------------------------------------------------------------------

def spans_of_markdown(text):
    """(line number, quoted text) for every backtick span in a markdown
    file, and every line of a short fenced block. URLs are removed first;
    long fenced blocks are skipped."""
    lines = text.splitlines()
    spans, i = [], 0
    while i < len(lines):
        if FENCE.match(lines[i]):
            end = i + 1
            while end < len(lines) and not FENCE.match(lines[end]):
                end += 1
            body = lines[i + 1:end]
            if len(body) <= LONG_BLOCK_LINES:
                spans += [(i + 2 + k, URL.sub(" ", line).strip()) for k, line in enumerate(body)]
            i = end + 1
            continue
        line = URL.sub(" ", lines[i])
        spans += [(i + 1, m.group(1).strip()) for m in BACKTICK.finditer(line)]
        i += 1
    return [(n, s) for n, s in spans if s]


def rule_sources(rules_path):
    """(line number, rule, [quoted text], [paths]) for each active rule."""
    out = []
    try:
        with open(rules_path, encoding="utf-8") as f:
            numbered = list(enumerate(f, start=1))
    except OSError:
        return out
    for number, line in numbered:
        try:
            rule = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rule, dict) or rule.get("status") != "active":
            continue
        texts = []
        for field in ("rule", "why", "source"):
            value = URL.sub(" ", str(rule.get(field) or ""))
            texts += [m.group(1).strip() for m in BACKTICK.finditer(value)]
        out.append((number, rule, texts, [p for p in rule.get("paths") or [] if p]))
    return out


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def looks_like_path(text):
    """True for a quoted text that names a file or folder: one word with a /
    or a file extension, and not a placeholder or a generic example."""
    if not text or any(c.isspace() for c in text) or text.startswith(("-", "~", "@")):
        return False
    if any(c in PLACEHOLDER_CHARS for c in text) or "..." in text or "://" in text:
        return False
    if "/" not in text and not EXTENSION.search(text):
        return False
    if "path/to" in text.lower():
        return False
    for part in text.strip("/").split("/"):
        stem = part.split(".", 1)[0].lower()
        if stem in GENERIC_NAMES:
            return False
    return True


def normalize(path, project):
    """A path relative to the project, or None if it points outside it."""
    path = path.rstrip("/")
    while path.startswith("./"):
        path = path[2:]
    if os.path.isabs(path):
        rel = os.path.relpath(path, project)
        if rel == os.pardir or rel.startswith(os.pardir + os.sep):
            return None
        path = rel
    return path.replace(os.sep, "/") or None


def glob_prefix(pattern):
    """The literal folder part of a glob: src/legacy/** -> src/legacy."""
    cut = min([pattern.find(c) for c in "*?[" if c in pattern] or [len(pattern)])
    head = pattern[:cut]
    if cut < len(pattern):
        head = head.rsplit("/", 1)[0] if "/" in head else ""
    return head.rstrip("/")


def git_history(project):
    """(renames, deleted): old path -> new path for every rename in recent
    history (newest first wins), and the set of deleted paths."""
    try:
        result = subprocess.run(
            ["git", "-C", project, "log", f"-n{RENAME_HISTORY}", "-M",
             "--diff-filter=DR", "--name-status", "--format="],
            capture_output=True, text=True, timeout=GIT_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return {}, set()
    if result.returncode != 0:
        return {}, set()
    renames, deleted = {}, set()
    for line in result.stdout.splitlines():
        fields = line.split("\t")
        if fields[0].startswith("R") and len(fields) == 3:
            renames.setdefault(fields[1], fields[2])
        elif fields[0] == "D" and len(fields) == 2:
            deleted.add(fields[1])
    return renames, deleted


def renamed_to(path, renames, project):
    """Where a missing path went: the end of its rename chain that exists,
    for a file or for a folder whose files were renamed. None if unknown."""
    seen, current = set(), path
    while current in renames and current not in seen:
        seen.add(current)
        current = renames[current]
        if os.path.exists(os.path.join(project, current)):
            return current
    prefix = path + "/"
    for old, new in renames.items():
        if old.startswith(prefix):
            rest = old[len(prefix):]
            if new.endswith("/" + rest):
                folder = new[: -len(rest) - 1]
                if os.path.isdir(os.path.join(project, folder)):
                    return folder
    return None


def path_finding(path, project, history, bare_ok=False):
    """Text about a missing path ("which was renamed to ..."), or None if
    the path exists or is not worth reporting. A bare name (no /) quoted
    in prose is only reported if git saw it renamed or deleted here; with
    bare_ok (a rule's paths) it is always a project path."""
    rel = normalize(path, project)
    if not rel or os.path.exists(os.path.join(project, rel)):
        return None
    renames, deleted = history
    new = renamed_to(rel, renames, project)
    if new:
        return f"{path}, which was renamed to {new}"
    if "/" not in rel and rel not in deleted and not bare_ok:
        return None  # a bare name with no history here: may live elsewhere
    return f"{path}, which no longer exists"


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def package_scripts(project):
    """The scripts in package.json, or None if there is none to check."""
    try:
        with open(os.path.join(project, "package.json"), encoding="utf-8") as f:
            scripts = json.load(f).get("scripts")
    except (OSError, ValueError, AttributeError):
        return None
    return set(scripts) if isinstance(scripts, dict) else set()


def make_targets(project):
    """The Makefile's targets, or None if it cannot be checked (no Makefile,
    pattern rules or includes that may define more)."""
    for name in ("GNUmakefile", "makefile", "Makefile"):
        try:
            with open(os.path.join(project, name), encoding="utf-8") as f:
                text = f.read()
            break
        except OSError:
            continue
    else:
        return None
    if re.search(r"^\s*-?include\b", text, re.MULTILINE) or re.search(r"^[^\t#\n]*%[^\n]*:", text, re.MULTILINE):
        return None
    targets = set()
    for match in MAKE_TARGET.finditer(text):
        targets.update(match.group(1).split())
    return targets


def suggestion(name, choices):
    """' (did you mean "x"?)' for a similar name (lint -> lint:fix,
    docs -> build-docs), or "" if there is none."""
    close = difflib.get_close_matches(name, sorted(choices), n=1, cutoff=0.6)
    if not close:
        close = sorted((c for c in choices if name in c), key=len)[:1]
    return f' (did you mean "{close[0]}"?)' if close else ""


def command_findings(text, scripts, targets):
    """Texts about the scripts and make targets a quoted command names that
    do not exist."""
    if re.search(r"\bcd\s", text):
        return []  # runs in another folder, with its own package.json
    found = []
    if scripts is not None:
        for match in list(SCRIPT_RUN.finditer(text)) + list(SCRIPT_TEST.finditer(text)):
            tool, script = match.group(1), match.group(2)
            if script not in scripts:
                found.append(
                    f"`{match.group(0)}`, but package.json has no \"{script}\" script"
                    + suggestion(script, scripts)
                )
    if targets is not None:
        for match in MAKE.finditer(text):
            target = match.group(1)
            if target not in targets:
                found.append(
                    f"`make {target}`, but the Makefile has no \"{target}\" target"
                    + suggestion(target, targets)
                )
    return found


# ---------------------------------------------------------------------------
# Putting it together
# ---------------------------------------------------------------------------

FIX_FILE = "Fix the line in place (replace it, don't add a new one) and tell the user."


def fix_rule(rule_id):
    return (
        f"Update it with memory.py supersede {rule_id}, keeping who/source/expires, "
        "and tell the user."
    )


def findings(project, rules_path):
    """Every finding, as a full line, in file order."""
    history = None
    scripts, targets = package_scripts(project), make_targets(project)
    out = []

    def missing(path, bare_ok=False):
        nonlocal history
        rel = normalize(path, project)
        if not rel or os.path.exists(os.path.join(project, rel)):
            return None  # cheap check first: git only runs if a path is missing
        if history is None:
            history = git_history(project)
        return path_finding(path, project, history, bare_ok)

    for name in ("CLAUDE.md", "CLAUDE.local.md"):
        try:
            with open(os.path.join(project, name), encoding="utf-8") as f:
                text = f.read()
        except OSError:
            continue
        for number, span in spans_of_markdown(text):
            what = []
            if looks_like_path(span):
                what.append(missing(span))
            else:
                what += command_findings(span, scripts, targets)
            for item in filter(None, what):
                out.append(f"Possibly stale: {name}:{number} mentions {item}. {FIX_FILE}")

    rel_rules = os.path.relpath(rules_path, project).replace(os.sep, "/")
    for number, rule, texts, paths in rule_sources(rules_path):
        what = []
        for text in texts:
            if looks_like_path(text):
                what.append(missing(text))
            else:
                what += command_findings(text, scripts, targets)
        for glob in paths:
            prefix = glob_prefix(glob.strip())
            if prefix:
                what.append(missing(prefix, bare_ok=True))
        for item in dict.fromkeys(filter(None, what)):
            out.append(
                f"Possibly stale: rule {rule.get('id')} ({rel_rules}:{number}) mentions "
                f"{item}. {fix_rule(rule.get('id'))}"
            )
    return list(dict.fromkeys(out))


def find_stale(project=None, rules_path=None, limit=MAX_ITEMS):
    """At most limit finding lines, plus a count of the rest. Never raises."""
    try:
        if project is None or rules_path is None:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from memory import project_dir, rules_file

            project = project or project_dir()
            rules_path = rules_path or rules_file()
        found = findings(os.path.realpath(project), rules_path)
    except Exception:
        return []
    lines = found[:limit]
    if len(found) > limit:
        lines.append(f"({len(found) - limit} more not shown.)")
    return lines


if __name__ == "__main__":
    print("\n".join(find_stale()) or "Nothing stale found.")
