#!/usr/bin/env python3
"""Keeps the instructions clean: finds rules that look like duplicates and
lines of CLAUDE.md that are about the same subject as a rule.

    from tidy import similar, find_duplicates, instruction_lines

similar(new, old) says why two rules look like the same rule (or None).
Texts are compared after normalising them: lower case, no punctuation, no
filler words and no one-letter words. Negations (not, never, instead...) are filler too, so "Use
npm" and "Do not use npm" count as the same subject: one must replace the
other with supersede. Two rules are similar when:
  - they share at least 60% of their words (Jaccard), or
  - at least 80% of the shorter one's words (3 or more) are in the other, or
  - they have the same --enforce regex, or
  - they have the same --paths and share at least 40% of their words,
    leaving out the words of the paths themselves.

instruction_lines(rule) finds lines of CLAUDE.md, CLAUDE.local.md and
.claude/rules/*.md that share an important term with the rule: a word in
backticks, a tool or command name, a path or an option. It only reads
those files: Claude edits them.
"""
import glob
import os
import re

SAME_WORDS = 0.6
CONTAINED = 0.8
CONTAINED_MIN_WORDS = 3
SAME_PATHS_WORDS = 0.4
MAX_DUPLICATES = 3
MAX_LINES = 3
MAX_LINE_CHARS = 200

FILLER = set("""
a an the and or but to of in on at by for from with as into than then so
is are be been being it its this that these those there here we our us you
your i me my they their them he she his her
use using used always please should must do does did can could would will
shall may might just also only all any every each when where while
not no never dont don t instead rather avoid stop
""".split())

# Tool and command names that make a line of CLAUDE.md about the same subject.
TOOLS = set("""
npm pnpm yarn bun npx bunx node deno tsc eslint prettier biome vite webpack
jest vitest mocha playwright cypress
pip pip3 pipx uv poetry pipenv conda python python3 pytest tox ruff black
flake8 mypy isort
cargo rustc rustup go gofmt maven mvn gradle java dotnet nuget
gem bundle bundler rake rails ruby rspec php composer
make cmake ninja bazel
docker podman compose kubectl helm terraform ansible
git gh svn
brew apt apt-get dnf yum
sqlite psql mysql redis postgres
""".split())


# ---------------------------------------------------------------------------
# Similar rules
# ---------------------------------------------------------------------------

def words(text):
    """The meaningful words of a text, lower case, without punctuation."""
    return {
        w for w in re.findall(r"[a-z0-9_]+", (text or "").lower())
        if len(w) > 1 and w not in FILLER
    }


def similar(new, old):
    """A short reason why rule new looks like rule old, or None."""
    if new.get("enforce") and new.get("enforce") == old.get("enforce"):
        return "same --enforce"
    a, b = words(new.get("rule")), words(old.get("rule"))
    if not a or not b:
        return None
    common = len(a & b)
    jaccard = common / len(a | b)
    if jaccard >= SAME_WORDS:
        return "same words"
    shorter = min(len(a), len(b))
    if shorter >= CONTAINED_MIN_WORDS and common / shorter >= CONTAINED:
        return "same words"
    paths_a, paths_b = sorted(new.get("paths") or []), sorted(old.get("paths") or [])
    if paths_a and paths_a == paths_b:
        # The words of the paths themselves say nothing about the subject.
        in_paths = words(" ".join(paths_a))
        a, b = a - in_paths, b - in_paths
        if a and b and len(a & b) / len(a | b) >= SAME_PATHS_WORDS:
            return "same paths, similar text"
    return None


def first_similar(rule, rules):
    """(other rule, reason) for the first active rule similar to rule, or None."""
    for other in rules:
        if not isinstance(other, dict) or other.get("status") != "active":
            continue
        if other.get("id") == rule.get("id"):
            continue
        reason = similar(rule, other)
        if reason:
            return other, reason
    return None


def find_duplicates(rules, limit=MAX_DUPLICATES):
    """Up to limit (rule, rule, reason) pairs of active rules that look alike."""
    active = [r for r in rules if isinstance(r, dict) and r.get("status") == "active"]
    pairs = []
    for i, first in enumerate(active):
        for second in active[i + 1:]:
            reason = similar(second, first)
            if reason:
                pairs.append((first, second, reason))
                if len(pairs) >= limit:
                    return pairs
    return pairs


def duplicate_line(first, second):
    return (
        f'Possible duplicates: [{first.get("id")}] "{first.get("rule")}" and '
        f'[{second.get("id")}] "{second.get("rule")}". '
        "Merge them into one with memory.py supersede."
    )


# ---------------------------------------------------------------------------
# Lines of CLAUDE.md about the same subject
# ---------------------------------------------------------------------------

def strip_word(word):
    return word.strip(".,;:!?()[]{}\"'")


def important_terms(rule):
    """Terms that name what the rule is about, lower case."""
    text = rule.get("rule") or ""
    terms = {span.strip().lower() for span in re.findall(r"`([^`]+)`", text) if span.strip()}
    for raw in text.replace("`", " ").split():
        word = strip_word(raw)
        lower = word.lower()
        if not word:
            continue
        if lower in TOOLS:
            terms.add(lower)
        elif word.startswith("-") and len(word.lstrip("-")) >= 2:
            terms.add(lower)
        elif "/" in word and "://" not in word:
            terms.add(lower.rstrip("/*").rstrip("/") or lower)
        elif re.match(r"^[\w.-]*[A-Za-z_]\w*\.[A-Za-z]{1,5}$", word):
            terms.add(lower)  # file.ext
    enforce = re.sub(r"\\[A-Za-z]", " ", rule.get("enforce") or "")
    for word in re.findall(r"[A-Za-z][A-Za-z0-9_-]+", enforce):
        if len(word) >= 3:
            terms.add(word.lower())
    return {t for t in terms if t}


def mentions(line, term):
    pattern = r"(?<![\w-])" + re.escape(term) + r"(?![\w-])"
    return re.search(pattern, line, re.IGNORECASE) is not None


def instruction_files(project):
    """CLAUDE.md, CLAUDE.local.md and .claude/rules/*.md that exist."""
    files = [os.path.join(project, n) for n in ("CLAUDE.md", "CLAUDE.local.md")]
    files += sorted(glob.glob(os.path.join(project, ".claude", "rules", "*.md")))
    return [f for f in files if os.path.isfile(f)]


def instruction_lines(rule, project, limit=MAX_LINES):
    """Up to limit (relative file, line number, line) about the rule's subject.
    Lines inside ``` code blocks are skipped."""
    terms = important_terms(rule)
    if not terms:
        return []
    found = []
    for path in instruction_files(project):
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        in_code = False
        for number, line in enumerate(lines, 1):
            if line.lstrip().startswith("```"):
                in_code = not in_code
                continue
            if in_code or not line.strip():
                continue
            if any(mentions(line, term) for term in terms):
                found.append((os.path.relpath(path, project), number, line.strip()))
                if len(found) >= limit:
                    return found
    return found


def check_lines(found):
    """The text printed after add or supersede, or "" when nothing was found."""
    if not found:
        return ""
    lines = []
    for rel, number, line in found:
        if len(line) > MAX_LINE_CHARS:
            line = line[: MAX_LINE_CHARS - 3] + "..."
        lines.append(f'Check {rel}:{number}: "{line}"')
    lines.append(
        "If it contradicts or repeats the new rule, replace that line in place "
        "(or remove it); never leave two instructions that contradict each other."
    )
    return "\n".join(lines)
