#!/usr/bin/env python3
"""PreToolUse hook: blocks tool calls that break an active project rule.

Claude Code sends, on standard input, a JSON describing the tool call that
is about to happen. Two kinds of rule can block it:

  - Bash: an active rule with "enforce" (a regex) whose regex matches a
    part of the command that runs (see executed_parts): the text of quoted
    strings and heredoc bodies is left out, so a commit message that says
    "npm" is not an npm call; $(...) and `...` are still checked. Also, an active rule with "block_edits": true when a word of
    the command (a relative or absolute path inside the project, or a glob)
    names a protected path, unless the command is read-only (see
    is_read_only): sed -i, >, rm, mv and so on must not get around the
    rule that Edit and Write already follow.
  - Edit, Write, MultiEdit, NotebookEdit: an active rule with
    "block_edits": true whose "paths" globs match the file being edited
    (relative to the project folder).

Before a rule with --expires blocks or is shown, memory.expire_rules()
checks whether its condition happened (a branch merged, a date passed...);
a rule that ended neither blocks nor is shown, and Claude is told it ended.

It also shows path-scoped rules, without blocking: when a tool call
(Read, Edit, Write, MultiEdit, NotebookEdit, Glob, Grep, or a Bash command
that names a path) reaches the paths of an active rule, the rule is added
to Claude's context with hookSpecificOutput.additionalContext, in the
SessionStart format. Each rule is shown once per session: the ids shown
are kept in a temporary file per session_id (see memory.shown_state_file).
If that file cannot be read, the rule is shown again.

To block, the hook prints the reason to stderr and exits with code 2:
Claude Code cancels the call and shows Claude the message. Each block adds
1 to the rule's "violations" and records "last_violation", unless every
rule that would block has an allow-once exception the person approved
(memory.py allow-once): then the call goes through once, the exceptions
are marked used, and Claude is told so. A blocked call
gets no additionalContext: other new path-scoped rules for the same path
are added to the block message instead, and all of them count as shown.

Fail-open: if the rules file is missing, corrupt, or anything unexpected
goes wrong, the hook exits 0 and the call goes ahead. A bug in the guard
must never stop the work.

Reading, matching and saving rules is done with memory.py's functions.
"""
import glob
import json
import os
import re
import shlex
import sys

HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
# Use CLAUDE_PLUGIN_ROOT when Claude Code provides it; fall back to the
# folder this file lives in, so the script also works when run by hand.
PLUGIN_ROOT = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(HOOKS_DIR)
SCRIPTS_DIR = os.path.join(PLUGIN_ROOT, "scripts")
MEMORY_SCRIPT = os.path.abspath(os.path.join(SCRIPTS_DIR, "memory.py"))

sys.path.insert(0, SCRIPTS_DIR)
sys.path.insert(0, HOOKS_DIR)  # session_start.format_line

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")

# Bash: the only programs that count as read-only. Anything else is a write.
READ_ONLY_PROGRAMS = {
    "cat", "less", "head", "tail", "grep", "rg", "ls", "wc", "diff", "file",
    "stat", "sed", "find", "git", "echo", "printf",
}
READ_ONLY_GIT = {"log", "show", "diff", "blame", "status"}
# find actions that delete, run commands or write files.
FIND_WRITE_ACTIONS = {
    "-delete", "-exec", "-execdir", "-ok", "-okdir",
    "-fprint", "-fprint0", "-fprintf", "-fls",
}
SEPARATORS = {"|", "||", "&&", ";", "&", "|&", ";;", "\n"}
GLOB_CHARS = "*?["
MAX_GLOB_MATCHES = 5000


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


# ---------------------------------------------------------------------------
# Bash: protected paths named in a command
# ---------------------------------------------------------------------------

def split_command(command):
    """Shell words of the command, with ; | & < > ( ) as their own tokens.

    Quotes are removed ('s/1/2/' becomes s/1/2/). If the command cannot be
    parsed (an unclosed quote), it falls back to splitting on whitespace.
    """
    command = command.replace("\n", " ; ")
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        return list(lexer)
    except ValueError:
        return command.split()


def has_substitution(command):
    """True if the command runs a command inside another: $(...) or `...`
    outside single quotes, where the shell would run it."""
    quote = None
    i = 0
    while i < len(command):
        c = command[i]
        if quote == "'":
            if c == "'":
                quote = None
        elif c == "\\":
            i += 1  # the next character is escaped
        elif c == "'" and quote is None:
            quote = "'"
        elif c == '"':
            quote = None if quote == '"' else '"'
        elif c == "`" or command.startswith("$(", i):
            return True
        i += 1
    return False


def split_parts(tokens):
    """The parts of a command, split on |, &&, || and ;.

    Each part is a list of its words and redirection operators. None if the
    command has subshells or operators the guard does not read, so that it
    is never treated as read-only or as a plugin call.
    """
    parts, current = [], []
    for token in tokens:
        if token in SEPARATORS:
            parts.append(current)
            current = []
        elif token and set(token) <= set("<>&|;()"):
            if token in ("(", ")") or "|" in token or ";" in token:
                return None
            current.append(token)  # <, >, >>, &>, >&
        else:
            current.append(token)
    parts.append(current)
    return [p for p in parts if p]


def writes_output(words):
    """True if the part redirects output to a file other than /dev/null.

    Duplicating or closing a file descriptor is not a write: >& or <&
    followed by a number or by - (2>&1, >&2, 2>&-). > f, >> f, 2> f,
    &> f and >& f (both outputs to a file) are writes.
    """
    for i, word in enumerate(words):
        if word and set(word) <= set("<>&") and ">" in word:
            target = words[i + 1] if i + 1 < len(words) else ""
            if word == ">&" and (target.isdigit() or target == "-"):
                continue  # 2>&1, >&2, 2>&-: a file descriptor, not a file
            if target != "/dev/null":
                return True
    return False


def resolve(word, cwd):
    """A word as an absolute, real path ($VARS and ~ expanded)."""
    word = os.path.expanduser(os.path.expandvars(word))
    if not os.path.isabs(word):
        word = os.path.join(cwd or os.getcwd(), word)
    return os.path.realpath(word)


def is_plugin_call(words, cwd):
    """True if the part runs this plugin's own memory.py.

    The plugin must never be blocked by its own guard: adding, superseding
    or retiring a rule names the protected paths, and the block message
    itself tells Claude to run "memory.py retire". Output redirection to a
    file still counts as a write.
    """
    if writes_output(words):
        return False
    words = list(words)
    while words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
        words.pop(0)  # VAR=value before the program
    if not words:
        return False
    script = os.path.realpath(MEMORY_SCRIPT)
    if resolve(words[0], cwd) == script:
        return True
    if not re.match(r"^python(\d+(\.\d+)*)?$", os.path.basename(words[0])):
        return False
    for word in words[1:]:
        if word in ("-c", "-m"):
            return False  # runs code or a module, not the script
        if word.startswith("-"):
            continue  # an interpreter option, such as -I
        return resolve(word, cwd) == script
    return False


def sed_edits_in_place(words):
    """True if sed is asked to change files: -i, -i.bak, -Ei, --in-place."""
    for word in words[1:]:
        if word == "--in-place" or word.startswith("--in-place="):
            return True
        if word.startswith("-") and not word.startswith("--") and "i" in word[1:]:
            return True
    return False


def is_read_only(parts):
    """True only if every part of the command is on the read-only list.

    Each part must start with cat, less, head, tail, grep, rg, ls, wc,
    diff, file, stat, echo, printf, sed (without -i), find (without -delete
    or -exec) or git log/show/diff/blame/status, with no output redirection
    to a file (> or >>) except to /dev/null; 2>&1 and the like are fine.
    Anything else counts as a write.
    """
    if parts is None:
        return False
    for words in parts:
        if writes_output(words):
            return False
        program = os.path.basename(words[0])
        if program not in READ_ONLY_PROGRAMS:
            return False
        if program == "find" and any(w in FIND_WRITE_ACTIONS for w in words[1:]):
            return False
        if program == "sed" and sed_edits_in_place(words):
            return False
        if program == "git":
            if len(words) < 2 or words[1] not in READ_ONLY_GIT:
                return False
            if any(w == "--output" or w.startswith("--output=") for w in words):
                return False  # git diff/log --output writes a file
    return True


def glob_prefix(pattern):
    """The literal folder part of a glob, before its first wildcard."""
    pattern = pattern.strip().replace("\\", "/")
    while pattern.startswith("./"):
        pattern = pattern[2:]
    cut = min([pattern.find(c) for c in GLOB_CHARS if c in pattern] or [len(pattern)])
    head = pattern[:cut]
    return head if cut == len(pattern) else head.rsplit("/", 1)[0] if "/" in head else ""


def candidate_paths(word):
    """The parts of a word that could be a path: the word itself, what
    follows "=" in --option=path or VAR=path, and the pieces of a longer
    word, such as the path in "$(rm dir/file)" or python -c 'open("dir/file")'."""
    paths = [word]
    if "=" in word:
        paths.append(word.split("=", 1)[1])
    pieces = [p for p in re.split(r"[\s'\"(),;`$={}\[\]]+", word) if p]
    if len(pieces) > 1:
        paths += pieces
    return [os.path.expanduser(p) for p in dict.fromkeys(paths) if p]


def protected_target(rel, globs):
    """True if a project-relative path is protected by these globs: it
    matches one, is inside a protected folder, or is a folder that holds
    protected files (rm -rf src would remove src/legacy)."""
    from memory import path_matches

    if rel in ("", "."):
        return False  # the project itself: too broad to mean "these files"
    if path_matches(rel, globs):
        return True
    for g in globs or []:
        prefix = glob_prefix(g)
        if prefix and (prefix + "/").startswith(rel + "/"):
            return True
    return False


def protected_paths_in_command(tokens, rules, cwd, project):
    """Rules whose protected paths a command names, and the first path named.

    A word counts if it is a path inside the project (relative to cwd, or
    absolute) that is protected, or a glob that matches a protected file on
    disk, as the shell would expand it.
    """
    hits, first = [], None
    base = cwd or project
    for token in tokens:
        if not token or set(token) <= set("<>&|;()"):
            continue
        for word in candidate_paths(token):
            rels = []
            if any(c in word for c in GLOB_CHARS):
                pattern = word if os.path.isabs(word) else os.path.join(base, word)
                for i, match in enumerate(glob.iglob(pattern, recursive=True)):
                    if i >= MAX_GLOB_MATCHES:
                        break
                    rels.append(relative_to_project(match, base, project))
            rels.append(relative_to_project(word, base, project))
            for rel in rels:
                if rel is None:
                    continue
                for rule in rules:
                    if protected_target(rel, rule.get("paths")):
                        if rule not in hits:
                            hits.append(rule)
                        first = first or rel
    return hits, first


# ---------------------------------------------------------------------------
# Bash: the text that runs (for "enforce" regexes)
# ---------------------------------------------------------------------------

# Programs that run their quoted argument as a command (bash -c '...').
SHELL_PROGRAMS = {"sh", "bash", "zsh", "dash", "ksh", "eval"}
# Programs that run the program named after them (sudo bash -c '...').
PREFIX_PROGRAMS = {"sudo", "env", "command", "exec", "nohup", "time", "nice"}
WORD_ENDS = " \t\n;|&<>()"


class Unparsable(Exception):
    """The command has an unclosed quote, substitution or heredoc word."""


def _runs_shell(executed):
    """True if a part hands its quoted argument to a shell (bash -c, eval)."""
    words = executed.split()
    while words and (
        re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0])
        or os.path.basename(words[0]) in PREFIX_PROGRAMS
        or words[0].startswith("-")
    ):
        words.pop(0)
    return bool(words) and os.path.basename(words[0]) in SHELL_PROGRAMS


def _double_quoted(text, i, out):
    """Read a "..." string whose content starts at i. Commands in $(...) or
    `...` inside it go to out. Returns (index after the closing ", content)."""
    chars = []
    while i < len(text):
        c = text[i]
        if c == "\\":
            chars.append(text[i:i + 2])
            i += 2
        elif c == '"':
            return i + 1, "".join(chars)
        elif text.startswith("$(", i):
            i = _scan(text, i + 2, ")", out)
            chars.append("$()")
        elif c == "`":
            i = _scan(text, i + 1, "`", out)
            chars.append("``")
        else:
            chars.append(c)
            i += 1
    raise Unparsable()


def _heredoc_word(text, i):
    """Read the word after << (and an optional -). Returns
    (index after it, (delimiter, quoted, strip_tabs))."""
    strip = text.startswith("-", i)
    if strip:
        i += 1
    while i < len(text) and text[i] in " \t":
        i += 1
    start = i
    quote = None
    while i < len(text):
        c = text[i]
        if quote:
            if c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c == "\\":
            i += 1
        elif c in WORD_ENDS:
            break
        i += 1
    if quote:
        raise Unparsable()
    word = text[start:i]
    delimiter = re.sub(r"[\\'\"]", "", word)
    if not delimiter:
        raise Unparsable()
    return i, (delimiter, word != delimiter, strip)


def _skip_heredoc(text, i, heredoc, out):
    """Skip a heredoc body starting at i, up to its delimiter line. In an
    unquoted body (<<EOF) the shell still runs $(...) and `...`: those go
    to out. Returns the index after the delimiter line."""
    delimiter, quoted, strip = heredoc
    while i < len(text):
        end = text.find("\n", i)
        end = len(text) if end < 0 else end
        line = text[i:end]
        if (line.lstrip("\t") if strip else line) == delimiter:
            return end + 1
        if not quoted:
            _substitutions_in(line, out)
        i = end + 1
    return len(text)


def _substitutions_in(line, out):
    """Send the commands in $(...) and `...` of a line of plain text to out."""
    i = 0
    while i < len(line):
        if line[i] == "\\":
            i += 2
        elif line.startswith("$(", i):
            i = _scan(line, i + 2, ")", out)
        elif line[i] == "`":
            i = _scan(line, i + 1, "`", out)
        else:
            i += 1


def _scan(text, i, stop, out, arithmetic=False):
    """Read commands from i up to stop (")" or "`"), or to the end if stop
    is None. In arithmetic ($((...)) or ((...))), << is a shift, not a
    heredoc. Each part (split on |, &&, ||, ;, & and new lines) goes to out
    as the text that runs: quoted strings become "" or '', heredoc bodies
    and comments are left out, and commands in $(...) and `...` become parts
    of their own. Returns the index after stop."""
    current, quoted, heredocs = [], [], []
    depth = 0

    def end_part():
        executed = "".join(current).strip()
        if executed:
            out.append(executed)
            if _runs_shell(executed):
                for string in quoted:
                    _scan(string, 0, None, out)
        current.clear()
        quoted.clear()

    while i < len(text):
        c = text[i]
        if stop == "`" and c == "`":
            end_part()
            return i + 1
        if stop == ")" and c == ")" and depth == 0:
            end_part()
            return i + 1
        if c == "\\":
            current.append(text[i:i + 2])
            i += 2
        elif c == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise Unparsable()
            quoted.append(text[i + 1:end])
            current.append("''")
            i = end + 1
        elif c == '"':
            i, string = _double_quoted(text, i + 1, out)
            quoted.append(string)
            current.append('""')
        elif text.startswith("$((", i) or (
            text.startswith("((", i) and (not current or current[-1][-1:] in WORD_ENDS)
        ):
            start = i + 3 if c == "$" else i + 2
            i = _scan(text, start, ")", out, arithmetic=True)
            if not text.startswith(")", i):
                raise Unparsable()
            i += 1
            current.append("$(())")
        elif text.startswith("$(", i):
            i = _scan(text, i + 2, ")", out)
            current.append("$()")
        elif c == "`":
            i = _scan(text, i + 1, "`", out)
            current.append("``")
        elif c == "#" and (not current or current[-1][-1:] in WORD_ENDS):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end  # a comment: nothing runs
        elif text.startswith("<<<", i):
            current.append("<<<")
            i += 3
        elif text.startswith("<<", i) and not arithmetic:
            i, heredoc = _heredoc_word(text, i + 2)
            heredocs.append(heredoc)
            current.append("<<" + heredoc[0])
        elif c == "\n":
            end_part()
            i += 1
            for heredoc in heredocs:
                i = _skip_heredoc(text, i, heredoc, out)
            heredocs.clear()
        elif text.startswith(("&&", "||", "|&"), i):
            end_part()
            i += 2
        elif c in "|;" or (
            c == "&" and (not current or current[-1][-1:] not in "<>")
            and not text.startswith(">", i + 1)
        ):
            end_part()
            i += 1
        else:
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            current.append(c)
            i += 1
    if stop:
        raise Unparsable()
    end_part()
    return i


def executed_parts(command):
    """The parts of a command that the shell runs, as text to match an
    "enforce" regex against.

    git commit -m "remove npm" gives git commit -m "", and a heredoc body
    is left out, so words that are only written down do not count. A
    command inside $(...) or `...` (also inside "...") is a part of its
    own, and so is the quoted argument of bash -c, sh -c or eval. If the
    command cannot be read (an unclosed quote), the whole command is the
    only part, so nothing slips through.
    """
    out = []
    try:
        _scan(command, 0, None, out)
    except (Unparsable, IndexError):
        return [command]
    return out


def command_words(command, cwd):
    """(command, tokens, parts) of a Bash command, without the plugin's own
    memory.py calls: they are never blocked, and naming a rule's paths in
    them is not work reaching those paths. parts is None when the command
    has substitutions or operators the guard does not read."""
    tokens = split_command(command)
    parts = None if has_substitution(command) else split_parts(tokens)
    if parts is not None:
        others = [p for p in parts if not is_plugin_call(p, cwd)]
        if len(others) < len(parts):
            parts = others
            tokens = [w for p in others for w in p]
            command = " ; ".join(shlex.join(p) for p in others)
    return command, tokens, parts


def find_violations(data, rules, project):
    """Return (hits, target, kind): the active rules this tool call breaks,
    what it acts on (the command, or a project-relative path), and the kind
    of block: "command" (an enforce regex) or "file" (a protected path)."""
    from memory import path_matches

    tool = data.get("tool_name")
    tool_input = data.get("tool_input") or {}
    active = [r for r in rules if isinstance(r, dict) and r.get("status") == "active"]

    if tool == "Bash":
        command = tool_input.get("command")
        if not isinstance(command, str) or not command:
            return [], None, None
        cwd = data.get("cwd") or project
        command, tokens, parts = command_words(command, cwd)
        hits = []
        executed = executed_parts(command) if command else []
        for rule in active:
            pattern = rule.get("enforce")
            if not pattern:
                continue
            try:
                if any(re.search(pattern, part) for part in executed):
                    hits.append(rule)
            except re.error:
                continue  # a broken regex skips only its own rule

        guarded = [r for r in active if r.get("block_edits") and r.get("paths")]
        if guarded and tokens:
            path_hits, path = protected_paths_in_command(tokens, guarded, cwd, project)
            if path_hits and not is_read_only(parts):
                hits += [r for r in path_hits if r not in hits]
                return hits, path, "file"
        return hits, tool_input.get("command"), "command"

    if tool in EDIT_TOOLS:
        file_path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if not isinstance(file_path, str) or not file_path:
            return [], None, None
        rel = relative_to_project(file_path, data.get("cwd"), project)
        if rel is None:
            return [], None, None  # outside the project: not ours to guard
        hits = [
            r for r in active
            if r.get("block_edits") and path_matches(rel, r.get("paths"))
        ]
        return hits, rel, "file"

    return [], None, None  # a tool the guard does not know about


# ---------------------------------------------------------------------------
# Path-scoped rules: shown (not blocked) when work reaches their paths
# ---------------------------------------------------------------------------

SCOPED_TOOLS = EDIT_TOOLS + ("Read", "Glob", "Grep")


def tool_paths(data, project):
    """Project-relative paths a tool call works on. The project folder
    itself is left out: it would match every rule."""
    tool = data.get("tool_name")
    tool_input = data.get("tool_input") or {}
    cwd = data.get("cwd") or project
    candidates = []
    if tool in EDIT_TOOLS or tool == "Read":
        candidates.append(tool_input.get("file_path") or tool_input.get("notebook_path"))
    elif tool in ("Glob", "Grep"):
        base = tool_input.get("path")
        base = base if isinstance(base, str) and base else cwd
        candidates.append(base)
        pattern = tool_input.get("pattern" if tool == "Glob" else "glob")
        if isinstance(pattern, str) and glob_prefix(pattern):
            candidates.append(os.path.join(base, glob_prefix(pattern)))
    paths = []
    for path in candidates:
        if not isinstance(path, str) or not path:
            continue
        rel = relative_to_project(os.path.expanduser(path), cwd, project)
        if rel not in (None, "", ".") and rel not in paths:
            paths.append(rel)
    return paths


def scoped_rules(data, rules, project):
    """(rules, path): the active rules with paths that this tool call
    reaches, and the first project-relative path that reached one."""
    active = [
        r for r in rules
        if isinstance(r, dict) and r.get("status") == "active" and r.get("paths")
    ]
    if not active:
        return [], None
    tool = data.get("tool_name")
    if tool == "Bash":
        command = (data.get("tool_input") or {}).get("command")
        if not isinstance(command, str) or not command:
            return [], None
        cwd = data.get("cwd") or project
        _, tokens, _ = command_words(command, cwd)
        return protected_paths_in_command(tokens, active, cwd, project)
    if tool not in SCOPED_TOOLS:
        return [], None
    hits, first = [], None
    for rel in tool_paths(data, project):
        for rule in active:
            if rule not in hits and protected_target(rel, rule.get("paths")):
                hits.append(rule)
                first = first or rel
    return hits, first


def format_scoped(rules, path):
    """The context Claude gets for these rules, as the SessionStart lines."""
    from session_start import format_line

    lines = [f"Project rules for {path} (never-say-it-twice). Follow them:"]
    lines += [format_line(r) for r in rules]
    return "\n".join(lines)


def context_output(text):
    """JSON that adds text to Claude's context and decides nothing: without
    permissionDecision the normal permission flow still applies."""
    return json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": text,
        }
    })


# ---------------------------------------------------------------------------
# Recording and explaining
# ---------------------------------------------------------------------------

def record_violations(hit_ids):
    """Add 1 to "violations" and set "last_violation" on each rule hit."""
    from memory import load_rules, rules_lock, save_rules, utc_now

    now = utc_now()
    # Under the lock: without it, two blocks at once could lose a count, or
    # save an old copy over an exception just marked used.
    with rules_lock():
        rules = load_rules()
        for rule in rules:
            if rule.get("id") in hit_ids:
                rule["violations"] = (rule.get("violations") or 0) + 1
                rule["last_violation"] = now
        save_rules(rules)


def use_exceptions(hits, target):
    """Use one allow-once exception for each rule that blocks this call.

    Returns [(rule, exception)] when every rule has a valid exception
    (unused, less than 30 minutes old): they are marked used, with the
    time and what they let through, and saved. Returns None when some rule
    has none: nothing is used up, so a blocked call wastes no exception.
    The rules are read and saved under a lock, so two calls at the same
    time cannot both use the same exception. Errors are raised: if the
    exception cannot be marked used, the call must stay blocked.
    """
    from memory import load_rules, rules_lock, save_rules, utc_now, valid_exception
    from redact import redact

    with rules_lock():
        rules = load_rules()
        by_id = {r.get("id"): r for r in rules if isinstance(r, dict)}
        chosen = []
        for hit in hits:
            rule = by_id.get(hit.get("id"))
            if not rule or rule.get("status") != "active":
                return None
            exception = valid_exception(rule)
            if exception is None:
                return None
            chosen.append((rule, exception))
        now = utc_now()
        for _, exception in chosen:
            exception["used"] = True
            exception["used_at"] = now
            exception["used_on"] = redact(str(target))
        save_rules(rules)
    return chosen


def format_allowed(chosen):
    """The context line for a call let through by exceptions."""
    return "\n".join(
        f"Allowed once by an exception to rule {rule.get('id')}, approved by "
        f"{exception.get('who') or 'unknown'}: '{exception.get('reason')}'. "
        "The exception is now used up and the rule still applies."
        for rule, exception in chosen
    )


def format_message(hits, tool, target, kind="file"):
    """The text Claude sees when a call is blocked."""
    if kind == "command":
        action = "This command was blocked"
        instead = (
            "Do the task in a way that follows the rule (for example, use the tool "
            "or command the rule asks for). If it cannot be done without breaking "
            "the rule, stop and ask the person."
        )
    else:
        if tool == "Bash":
            action = f"This command changes {target} and was blocked"
        else:
            action = f"This edit to {target} was blocked"
        instead = (
            f"Leave {target} unchanged. Changing these files by any route breaks "
            "the rule: the Edit or Write tools, or Bash (sed -i, > or >>, rm, mv, "
            "cp, scripts...). Reading them is fine (cat, grep, git log...). "
            "If the task really needs this file changed, stop and ask the person."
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
        "Only the person can decide otherwise, in this conversation (a rule being "
        "in the way is not their approval):"
    )
    lines.append(
        "- They approve this one action: record their approval, then retry once "
        "(it lets one call through, within 30 minutes):"
    )
    for rule in hits:
        lines.append(
            f'  python3 "{MEMORY_SCRIPT}" allow-once {rule.get("id")} '
            '--reason "<the person\'s words>"'
        )
    lines.append(
        "- The rule no longer applies (its condition happened, for example the "
        "branch was merged): mark it so, then retry:"
    )
    for rule in hits:
        lines.append(
            f'  python3 "{MEMORY_SCRIPT}" retire {rule.get("id")} '
            '--reason "<what the person said>"'
        )
    lines.append(
        "- The rule needs to change: supersede it, keeping who, source, paths, "
        "expires and the type of block unless the person asks to change them."
    )
    lines.append(
        "Never retire a rule and record it again to get past a block. Do not work "
        "around this block (rewording the command, using another tool, or "
        "changing the file some other way)."
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def evaluate(data, rules, project, shown):
    """(hits, target, kind, new, path): the rules that block the call, and
    the path-scoped rules it reaches that this session has not seen yet.
    Errors in the scoped part only mean nothing extra is shown."""
    hits, target, kind = find_violations(data, rules, project)
    try:
        scoped, path = scoped_rules(data, rules, project)
        new = [r for r in scoped if r.get("id") not in shown]
    except Exception:
        new, path = [], None
    return hits, target, kind, new, path


def main():
    try:
        from memory import load_rules, project_dir

        data = json.load(sys.stdin)
        if not isinstance(data, dict):
            return 0
        rules, project = load_rules(), project_dir()
    except Exception:
        return 0  # fail-open: a missing/corrupt file or a bug never blocks work

    session = data.get("session_id")
    try:
        from memory import load_shown

        shown = load_shown(session)
    except Exception:
        shown = set()
    try:
        hits, target, kind, new, path = evaluate(data, rules, project, shown)
    except Exception:
        return 0

    # A rule about to block or be shown that has --expires may have ended:
    # check first (git runs only then), and decide again without it.
    ended = []
    if any(r.get("expires") for r in hits + new):
        try:
            from memory import expire_rules

            ended = expire_rules()
            if ended:
                rules = load_rules()
                hits, target, kind, new, path = evaluate(data, rules, project, shown)
        except Exception:
            pass  # cannot check: the rules stay as they were

    # Rules that would block, all with a valid allow-once exception: the
    # call goes through and uses them up. If marking them used fails, the
    # call stays blocked, or the exception could be used again.
    allowed = []
    if hits:
        try:
            allowed = use_exceptions(hits, target) or []
        except Exception:
            allowed = []

    if not hits or allowed:
        context = []
        if ended:
            from memory import ended_line

            context.append("\n".join(ended_line(r) for r in ended))
        if allowed:
            context.append(format_allowed(allowed))
        if new:
            context.append(format_scoped(new, path))
        if context:
            try:
                from memory import save_shown

                print(context_output("\n\n".join(context)))
                save_shown(session, shown | {r.get("id") for r in new})
            except Exception:
                pass
        return 0

    # Blocked: the block message is all Claude sees. It already names the
    # rules that block; other new rules for the same path are added to it,
    # so none of them is shown twice.
    try:
        message = format_message(hits, data.get("tool_name"), target, kind)
        hit_ids = {r.get("id") for r in hits}
        others = [r for r in new if r.get("id") not in hit_ids]
        if others:
            from session_start import format_line

            message += f"\n\nOther project rules for {path}. Follow them:\n"
            message += "\n".join(format_line(r) for r in others)
        if ended:
            from memory import ended_line

            message += "\n\n" + "\n".join(ended_line(r) for r in ended)
    except Exception:
        return 0

    try:
        record_violations(hit_ids)
    except Exception:
        pass  # failing to count must not turn a valid block into an allow
    try:
        from memory import save_shown

        save_shown(session, shown | hit_ids | {r.get("id") for r in others})
    except Exception:
        pass

    print(message, file=sys.stderr)
    return 2  # exit code 2 = block the tool call


if __name__ == "__main__":
    sys.exit(main())
