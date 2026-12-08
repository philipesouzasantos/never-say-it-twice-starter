# never-say-it-twice

A Claude Code plugin that gives Claude a project memory.

Demo: <https://www.youtube.com/watch?v=fXDhSsmDrHg>

## What it does

Claude learns your project as you work, notices when something stops being
true, and brings back the right rule at the moment it matters. When you
make a decision in passing ("we use pnpm here, the lockfile is pnpm's"),
Claude records it with who said it, when and why, and every later session
starts with it. A rule can end by itself when its condition happens, or
apply only to some folders. It can be blocked outright once it has been
broken. It can also be learned from a command that failed. The rules live in one small
file, which stays free of duplicates. When a written instruction in
`CLAUDE.md` contradicts a new decision, Claude replaces that line instead
of adding a second one.

| Job | How the plugin does it |
|---|---|
| Remember what was agreed, and why | The `remember` skill has Claude record each decision with `memory.py add`: rule, why, who, when and the user's own words. A `UserPromptSubmit` hook nudges Claude when a message sounds like a decision ("from now on", "we agreed", "because"...). `SessionStart` shows every active project-wide rule at the start of each session. |
| Know when a rule stops applying | `--expires branch_merged:<branch>`, `date:`, `file_missing:`, `file_exists:` or `tag_exists:` ends a rule by itself. This is checked at session start, after `git` commands and before the guard uses a rule. Claude is told when a rule ended and why. At session start, `staleness.py` also reports paths and commands in `CLAUDE.md` or in the rules that no longer exist. It asks git whether a file was renamed and suggests a similar `package.json` script or make target. |
| Apply a rule only where it belongs | A rule with `--paths "src/legacy/**"` is not shown at session start. The `PreToolUse` hook adds it to Claude's context the first time in a session that a Read, Edit, Write, Glob, Grep or Bash command reaches those paths, and nowhere else. |
| Learn from what went wrong | A `PostToolUseFailure` hook keeps failed Bash commands (redacted). When a later command works, Claude is asked whether the pair shows how the project really works, and if so it records a lesson (`--kind lesson`). When the same command fails again, the lesson is put back in front of Claude. |
| Keep the instructions clean | `memory.py add` refuses a rule that looks like an active one and points to `supersede`. After `add` and `supersede` it prints the lines of `CLAUDE.md`, `CLAUDE.local.md` and `.claude/rules/*.md` about the same subject, so Claude replaces a contradicting line in place. Inactive rules move to `archive.jsonl`, and `SessionStart` points out duplicate active rules. |
| Stop a rule being broken again | When the user complains ("I told you", "again", "you keep..."), the nudge asks Claude to record the rule with `--enforce '<regex>'` (Bash commands) or `--block-edits` (files under `--paths`). The `PreToolUse` guard then blocks the action (exit 2) and names the rule, and every block is counted. If the person approves a single action, `allow-once` lets it through once. |

## Install

From Claude Code:

```
/plugin marketplace add philipesouzasantos/never-say-it-twice-starter
/plugin install never-say-it-twice@never-say-it-twice
```

Requirements: `python3` on the `PATH` (tested with Python 3.14). The plugin uses only
the Python standard library, so there is nothing to install. `git` is used
when present: for `branch_merged` and `tag_exists` expiry and for rename
detection. Without git, those checks simply find nothing.

To try it locally on another project, with only this plugin loaded and your
own Claude setup left out:

```bash
./try-plugin ~/some-project
```

## How it works

```
 you: "we use pnpm, the lockfile is pnpm's"
        │
        ▼
 UserPromptSubmit ── prompt_nudge.py ── "this sounds like a decision: record it"
        │
        ▼
 Claude ── remember skill ── python3 memory.py add --rule ... --why ...
        │                        │
        │                        ├─ refuses a near-duplicate (use supersede)
        │                        ├─ redact() ──► .claude/never-say-it-twice/rules.jsonl
        │                        └─ prints "Check CLAUDE.md:12" for lines on the same subject
        ▼
 next session
 SessionStart ── session_start.py ── expire rules, show project-wide rules,
        │                            stale paths/commands, possible duplicates
        ▼
 Claude calls a tool
 PreToolUse ──── guard.py ──── path-scoped rule reached?  ─► show it (once per session)
        │                      --enforce / --block-edits? ─► block, exit 2, count it
        ▼
 the tool runs
 PostToolUse ─── after_git.py ── git merge/pull? ─► end rules whose condition happened
             └── learn.py ────── worked after a failure? ─► "record a lesson?"
 PostToolUseFailure ── learn.py ─ keep the failure (redacted); show a matching lesson
```

- **Hooks** (`solution/hooks/`): plain Python scripts registered in
  `hooks/hooks.json`. They read the event's JSON on stdin and answer with
  `additionalContext` or, for a block, exit code 2 and a message. All are
  fail-open: if anything goes wrong they print nothing, exit 0 and the work
  goes on.
- **Skill** (`solution/skills/remember/SKILL.md`): tells Claude when a
  decision is worth recording, what goes in each field, when to block, what
  to do when blocked, how to record a lesson, and how to keep `CLAUDE.md`
  clean.
- **`memory.py`** (`solution/scripts/`): the only code that writes rules.
  Helper modules: `redact.py` (secrets), `staleness.py` (stale
  instructions) and `tidy.py` (duplicates and lines on the same subject).

## What it writes, and where

| File | What | Who writes it |
|---|---|---|
| `<project>/.claude/never-say-it-twice/rules.jsonl` | Active rules, one JSON object per line. Hooks read only this file. | `memory.py`. The guard also updates violation counts and exceptions in it. |
| `<project>/.claude/never-say-it-twice/archive.jsonl` | Rules that stopped being active (superseded, retired, expired), kept as history. `list --all` shows them. | `memory.py`, which moves rules there atomically, under a lock |
| `<tmp>/never-say-it-twice/<session>.json` | Ids of path-scoped rules already shown in this session | `guard.py` |
| `<tmp>/never-say-it-twice/<session>.failures.json` | Up to 5 recent failed Bash commands of this session: command, last 5 error lines, time (all redacted) | `learn.py` |
| `<tmp>/never-say-it-twice/<session>.lessons.json` | Ids of lessons already shown in this session | `learn.py` |
| `<tmp>/never-say-it-twice/rules-<hash>.lock` | Lock file, so two hooks never write the rules at the same time | `memory.py` |
| `CLAUDE.md`, `CLAUDE.local.md`, `.claude/rules/*.md` | Never written by the plugin's code. Claude, following the skill, only replaces a line that contradicts or repeats a new rule (or removes it). It never adds lines. | Claude |

`<tmp>` is the system temporary folder (`$TMPDIR`, usually `/tmp`). The
folder is created with mode 0700, and session files are written atomically.

The rules file is plain text with no secrets, so you can commit it to share
the rules with your team.

A real rule, as stored in `rules.jsonl` (shown pretty-printed; on disk it is
one line):

```json
{
  "id": "r-0fdc2124",
  "rule": "Do not change files in src/legacy.",
  "why": "It is being rewritten in the redesign branch.",
  "who": "Ana",
  "source": "Ana asked that nobody touch src/legacy until the redesign branch is merged.",
  "paths": ["src/legacy/**"],
  "expires": {"type": "branch_merged", "value": "redesign"},
  "enforce": null,
  "block_edits": true,
  "when": "2026-12-08T13:52:23+00:00",
  "status": "active",
  "violations": 0,
  "kind": "decision"
}
```

| Field | Meaning |
|---|---|
| `id` | Short random id, used by `supersede`, `retire` and `allow-once` |
| `rule` | The rule, as one imperative sentence |
| `why` | The reason given, or `reason not given`. The skill tells Claude never to invent one. |
| `who` | Who asked for it (default: git `user.name`) |
| `source` | The user's original words, or where a lesson came from |
| `paths` | Globs the rule applies to. Empty means project-wide. |
| `expires` | End condition: `branch_merged`, `date`, `file_missing`, `file_exists` or `tag_exists`, plus a value |
| `enforce` | Regex of Bash commands to block, or `null` |
| `block_edits` | `true` blocks edits to files under `paths` |
| `when` | When it was recorded (UTC) |
| `status` | `active` here. In the archive: `superseded`, `retired` or `expired`, with `superseded_by`, `retired_reason` or `expired_reason` and a timestamp. |
| `violations` | How many times the guard blocked it (plus `last_violation`) |
| `kind` | `decision`, or `lesson` for one learned from a failed command |

A rule may also carry `exceptions`: one-time approvals from `allow-once`,
each with the person's words, the time, and when it was used.

## Secrets

Every text field goes through `redact()` (`solution/scripts/redact.py`)
before it reaches the disk: the rule fields, `--enforce`, exception
reasons, and the commands and error lines kept by `learn.py`. Redaction runs
before any text is shortened, so a cut can never leave half a secret that
the patterns would miss. Each match becomes `[REDACTED]`:

- private key blocks (`-----BEGIN ... PRIVATE KEY-----` to `END`, or to the end of the text);
- Anthropic and OpenAI keys (`sk-...`, `sk-ant-...`);
- GitHub tokens (`ghp_`, `gho_`, `ghs_`, `ghu_`, `ghr_`, `github_pat_`);
- npm tokens (`npm_...`);
- AWS access key ids (`AKIA...`);
- Slack tokens (`xoxa-`, `xoxb-`, `xoxp-`, `xoxr-`, `xoxs-`);
- `Bearer <token>` (the word `Bearer` is kept);
- a user name and password written into a URL before the host (the scheme and host are kept);
- assignments whose name contains `PASSWORD`, `PASSWD`, `TOKEN`, `API_KEY`,
  `APIKEY`, `SECRET` or `SENHA`, as in `DB_PASSWORD=...`,
  `GITHUB_TOKEN: ...` or `"api_key": "..."` (the name is kept).

The skill also tells Claude never to put a secret in a rule and to describe
it instead ("read the key from the API_KEY env var").

## Network and model calls

None. The plugin makes no network requests and no model calls. The only
program it runs is `git`, locally and read-only (`git log`,
`git rev-list`, `git rev-parse`, `git merge-base`, `git config user.name`),
with a short timeout.
Understanding language is done by the Claude of your own session, through
the `remember` skill: the hooks only match plain patterns and add short
notes to Claude's context.

## Commands

The hooks print the absolute path of `memory.py`. Below it is written
`memory.py`.

```bash
# Record a rule (refused if a similar active rule exists; --force if they really differ)
python3 memory.py add --rule "Use pnpm, not npm." --why "The lockfile is pnpm's." \
  --source "we use pnpm here, the lockfile is pnpm's" --enforce '\bnpm\b'

# Show active rules; --all also shows the archive
python3 memory.py list
python3 memory.py list --all

# Replace a rule (the old one is archived, not deleted)
python3 memory.py supersede r-1a2b3c4d --rule "Use bun, not pnpm." \
  --why "CI is faster with bun." --source "we switched to bun because CI is faster"

# Retire a rule that no longer applies
python3 memory.py retire r-1a2b3c4d --reason "the redesign shipped"

# Let one blocked action through, approved by the person (one tool call, within 30 minutes)
python3 memory.py allow-once r-0fdc2124 --reason "I know about the rule, just fix the typo"
```

Other flags of `add` and `supersede`: `--who`, `--paths "<glob>,<glob>"`,
`--expires type:value`, `--block-edits` (needs `--paths`) and
`--kind decision|lesson`.

## Tests

```bash
python3 -m unittest discover -s solution/tests
```

184 tests, using the standard library only. They run each hook as Claude Code
would, with JSON on stdin, against temporary projects and git repositories.

## Limits

- **The guard reads the command text; it does not run it.** Paths or
  command names built at run time get through. Examples:
  `find . -name old.py | xargs sed -i ...`, `sed -i ... $(git ls-files legacy)`,
  `P=src/leg; sed -i ... ${P}acy/old.py`, `x=n; ${x}pm install`. So does a
  script that edits the files itself (`./scripts/fix.sh`). `--enforce` only
  blocks what its regex names: `\bnpm\b` does not stop `yarn add`.
- **An exception lets a whole tool call through.** `allow-once` approves the
  next call that the rule would block, not one file or one change. A Bash
  command that edits five protected files goes through as one call.
- **Detection is pattern-based.** The decision nudge looks for English phrases
  and can miss a decision worded differently, or fire on a sentence that is
  not a decision (the note tells Claude to ignore it then).
- **Duplicates are found by shared words.** Synonyms and paraphrases are not
  caught. Contradictions are, on purpose: "use npm" and "do not use npm"
  count as the same subject.
- **The "Check" lines use a fixed list of terms.** Backtick spans, paths,
  options and a list of about 80 common tool names. A line about the same
  subject in other words is not found.
- **Stale-instruction checks only cover some things.** Paths in backticks or in rule `--paths`,
  `npm`/`pnpm`/`yarn` scripts and make targets.
- **Lessons depend on timing.** The failure and the command that worked must be in
  the same session, less than 10 minutes apart. A lesson is matched to a
  new failure by the program and its first two arguments.
- **`branch_merged` uses local refs.** It sees a merge only after it is in
  your local `main`/`master` or fetched `origin` refs.
- **Windows** has no file locking (`fcntl`), so writes are not serialised
  there. The plugin is built and tested on Linux and macOS.

## Repository layout

```
solution/                       the plugin
  .claude-plugin/plugin.json    plugin manifest
  hooks/                        hooks.json and the hook scripts
  scripts/                      memory.py, redact.py, staleness.py, tidy.py
  skills/remember/SKILL.md      the remember skill
  tests/                        unit tests
.claude-plugin/marketplace.json lets anyone install the plugin from this repo
.worklog/                       work log kept by Claude while building (one entry per reply)
try-plugin                      runs Claude on another project with only this plugin
check                           checks the repo before hand-in
CLAUDE.md                       Claude Code instructions used to build it (the work log rules)
.claude/settings.json           Claude Code settings used to build it (permissions for the work log)
```
