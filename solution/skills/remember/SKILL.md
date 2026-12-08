---
name: remember
description: Record a project rule so it is never said twice. Use whenever the user makes a decision in passing ("we use pnpm here"), sets a convention, explains the reason behind a habit, asks for something to be left alone until a condition ("don't touch src/legacy until the redesign merges"), corrects Claude ("no, we don't do it that way"), or complains that a rule was broken again ("I told you...", "you keep..."), which means recording it with blocking. Saves the rule, why, who and when with the plugin's memory.py, so every later session starts with it.
---

# Remember a project rule

The plugin keeps the project's agreed rules in a file, managed by `memory.py`.
The SessionStart hook shows them at the start of every session and prints the
absolute path of `memory.py`. Use exactly that path in the commands below
(written here as `<memory.py>`). If the hook's message is not in your
context, the script is `scripts/memory.py` in this plugin's folder, two levels
above this skill's folder.

## 1. When to record

Record **durable** decisions and conventions: things that should still hold
next week, in another session, for another person.

- Record: "we use pnpm, not npm", "never commit to main directly",
  "keep src/legacy untouched until the redesign merges", and a correction
  of how you work ("no, tests go next to the code, not in tests/").
- Do not record one-off requests about the current task: "rename this
  variable", "add a log here", "run the tests". They are instructions, not rules.

If you are unsure whether something is durable, ask in one short question.

## 2. What to extract

| Flag | What goes in it |
|---|---|
| `--rule` | The rule as one imperative sentence: "Use pnpm, not npm." |
| `--why` | The reason the user gave. If they gave none, either ask, or write `reason not given` (for example when asking would interrupt them, or they don't answer). **Never invent a reason.** |
| `--who` | The name said in the conversation ("Ana"). Leave it out to use git `user.name`. If two people agreed, give both: `"Ana, Bruno"`. |
| `--source` | The user's original sentence, word for word. |
| `--paths` | Comma-separated globs, only when the rule is about specific folders or files: `"src/legacy/**"`. Leave it out for a project-wide rule. |
| `--expires` | Only when there is an end condition. "until the redesign merges" → `branch_merged:<branch>`; "until Friday" → `date:YYYY-MM-DD` (work out the real date from today's date); "until we delete old_api.py" → `file_missing:old_api.py`; "until the new API exists" → `file_exists:src/new_api.py`; "until we tag v2.0" → `tag_exists:v2.0`. The rule then ends by itself: the hooks mark it expired and tell you when. |
| `--enforce` | Only when the rule must be blocked (see "When to block"): a regex of Bash commands to block, e.g. `'\bnpm\b'`. |
| `--block-edits` | Only when the rule must be blocked and is about files: blocks edits to the rule's `--paths` (it needs `--paths`). |
| `--kind` | `decision` (the default) for what people agreed; `lesson` for the right way to do something, learned from a failed command (see "Lessons from failures"). |

## 3. Before adding: check for an existing rule

Always run `python3 "<memory.py>" list` first.

- If an active rule already covers the same subject (even if it says the
  opposite), replace it: `python3 "<memory.py>" supersede <id> --rule ... --why ...`.
  The old rule is kept as history and marked superseded. Never leave two
  active rules that contradict each other.
- If the new rule is only a duplicate of an existing one, do not add it again.
- Otherwise use `add`.

`supersede` creates a fresh rule, so repeat every field you want to keep
from the old one (`--why`, `--who`, `--paths`, `--expires`): copy them from
`list`.

`add` itself refuses a rule that looks like an active one and names it; see
"Keep instructions clean" for what to do then.

## When to block

The plugin's guard hook can stop an action before it happens. Only rules
recorded with `--enforce` or `--block-edits` are blocked; the others are
just shown to Claude: project-wide rules at session start, rules with
`--paths` once per session, the first time work reaches those paths.

- **A rule said for the first time:** record it without blocking.
- **The user complains that a rule was broken** ("I told you", "again",
  "you keep...", "how many times"), **or says something must never happen:**
  record it with blocking.
  - If it is already in the rules (check with `list`), `supersede` it with
    the same fields plus the blocking flag.
  - If it is written only in CLAUDE.md, `add` it with the blocking flag and
    `--source` quoting that CLAUDE.md line.
- **A command** (npm, `git push --force`, a deploy script): use
  `--enforce '<regex>'`. The regex is searched in each part of the Bash
  command (split on `|`, `&&`, `||`, `;`) as it runs: quoted strings and
  heredoc bodies are left out, so `git commit -m "remove npm"` is not an npm
  call, while commands in `$(...)`, backticks, `bash -c '...'` and `eval`
  are still checked.
- **Files or folders:** use `--block-edits` with `--paths`.

Writing the `--enforce` regex:

- Put `\b` (word boundary) around the command name, so it matches only the
  whole word: `\bnpm\b` blocks `npm install` and `cd web && npm test`, but
  not `pnpm install`, because in `pnpm` there is no word boundary before `npm`.
- Keep it narrow: block the exact thing the user objected to, not a whole
  family of commands. `\bgit\s+push\s+(-f|--force)\b` blocks force pushes,
  not every push.
- Match the command words, not quoted arguments: the text inside quotes is
  not searched, so a regex that needs `"main"` in `git push origin "main"`
  will not match.
- Wrap it in single quotes in the shell, so `\b` reaches `memory.py` unchanged.

After recording it, confirm to the user that next time the action will be
blocked.

## When an action is blocked

The block message names the rule. Do not work around it. What happens next
is the person's decision, made in this conversation: a rule being in your
way is never their approval.

- **They approve this one action** ("I know about the rule, just do it"):
  `python3 "<memory.py>" allow-once <id> --reason "<their words>"`, then
  retry the action once. The exception lets one tool call through, within
  30 minutes; after that the rule applies again. Use it for the action they
  approved, nothing more.
- **The rule no longer applies** (its condition happened, for example the
  branch was merged): `retire <id> --reason "<what they said>"`.
- **The rule needs to change:** `supersede <id>`, keeping `--who`,
  `--source`, `--paths`, `--expires` and the type of block (`--enforce` or
  `--block-edits`) unless the person asks to change them.
- **Never** retire a rule and record it again to get past a block: a weaker
  copy silently removes the protection.

`list` shows each exception under its rule: pending until HH:MM UTC, used
(when and on what), or expired, not used.

## Lessons from failures

The plugin watches Bash commands. When one fails and a later one works, it
adds a short note to your context with the failed command, its error and
the command that worked. Record a lesson only if the pair shows how the
project really works: the right command, a needed setup step, the right
folder. Add `--kind lesson`:

- `--rule`: the right way, as an imperative sentence:
  "Run tests with ./run-tests.sh, not python3 -m unittest."
- `--why`: the real error, summarised:
  "plain unittest fails with ImportError because modules live in src/".
- `--source`: where it came from:
  "learned from a failed command on <date>: <the failed command>".
- Check `list` first: if a lesson about the same subject exists, use
  `supersede` (with `--kind lesson`), not `add`.
- Do not record one-off failures: a typo, the network down, a service that
  was not started yet, a flaky test. If the two commands are unrelated,
  ignore the note.

When a command fails again and a lesson mentions it (or the same program
with the same main arguments), the plugin shows you that lesson: follow it.

```bash
python3 "<memory.py>" add --kind lesson \
  --rule "Run tests with ./run-tests.sh, not python3 -m unittest." \
  --why "plain unittest fails with ImportError because modules live in src/" \
  --source "learned from a failed command on 2026-12-08: python3 -m unittest"
```

## Keep instructions clean

- **The rules file is the source of truth.** Each rule keeps its why, who
  and source, which a line in CLAUDE.md does not. Rules that stop being
  active move to `archive.jsonl` by themselves; `list --all` still shows them.
- **The plugin never adds lines to CLAUDE.md**, and neither should you when
  recording a rule: a rule lives in the rules file only.
- **After `add` or `supersede`,** `memory.py` may print
  `Check <file>:<line>: "<line>"` for lines of CLAUDE.md, CLAUDE.local.md or
  `.claude/rules/*.md` about the same subject. Read each one:
  - it contradicts the new decision: replace that line in place with one
    short line giving the new instruction;
  - it repeats the new rule: leave it, or remove it if the person prefers
    the rules file alone;
  - it is about something else: leave it.
  Never leave two instructions that contradict each other.
- **If `add` refuses because of a similar rule:** read the rule it names.
  - The new rule replaces it (even if it says the opposite): `supersede <id>`.
  - It says the same thing: do not record it.
  - Use `--force` **only** when the two rules are really about different
    things. If the refusal names a rule about the same subject, the way is
    `supersede` or not recording it, **never** `--force`.
- **At session start** a "Possible duplicates" line names two active rules
  that look alike: merge them with `supersede` (keep the clearer wording,
  then retire the other, or ask the person if they disagree).

Full example. CLAUDE.md line 4 says `- Use pnpm for installs.`, and the rules
file has `[r-1a2b3c4d] Use pnpm, not npm.`

> User: "We switched to bun because CI is faster."

```bash
python3 "<memory.py>" supersede r-1a2b3c4d --rule "Use bun, not pnpm." \
  --why "CI is faster with bun." \
  --source "We switched to bun because CI is faster."
```

Output:

```
r-9f8e7d6c
Check CLAUDE.md:4: "- Use pnpm for installs."
If it contradicts or repeats the new rule, replace that line in place (or remove it); never leave two instructions that contradict each other.
```

The line contradicts the new rule, so edit CLAUDE.md line 4 in place to
`- Use bun for installs.` (no new line anywhere else). Then tell the user
both changes: `Saved r-9f8e7d6c: Use bun, not pnpm (why: CI is faster with
bun); it replaces r-1a2b3c4d. Updated CLAUDE.md line 4 to "Use bun for installs."`

## 4. Never store secrets

Never put a secret value (password, token, API key, private key, connection
string with a password) in any field, not even in `--source`. Describe it
instead: "Read the API key from the API_KEY env var", not the key itself.
`memory.py` redacts known secret patterns as a safety net, but do not rely on it.

## 5. Tell the user

After the command succeeds, tell the user in one line what was saved, with its
id. For example: `Saved r-1a2b3c4d: Use pnpm, not npm (why: the lockfile is pnpm's).`

## Examples

**A decision in passing, reason given:**

> User: "Use pnpm here, not npm. The lockfile is pnpm's."

```bash
python3 "<memory.py>" add --rule "Use pnpm, not npm." \
  --why "The lockfile is pnpm's." \
  --source "Use pnpm here, not npm. The lockfile is pnpm's."
```

**Leave something alone until a condition, said by someone else:**

> User: "Ana asked that nobody touch src/legacy until the redesign branch is merged, since it's being rewritten there."

```bash
python3 "<memory.py>" add --rule "Do not change files in src/legacy." \
  --why "It is being rewritten in the redesign branch." \
  --who "Ana" --paths "src/legacy/**" --expires branch_merged:redesign \
  --source "Ana asked that nobody touch src/legacy until the redesign branch is merged, since it's being rewritten there."
```

**A correction that replaces an existing rule, no reason given:**

> User: "No, indent with 2 spaces, not 4."

`list` shows `[r-5e6f7a8b] Indent with 4 spaces.`, so supersede it:

```bash
python3 "<memory.py>" supersede r-5e6f7a8b --rule "Indent with 2 spaces." \
  --why "reason not given" \
  --source "No, indent with 2 spaces, not 4."
```

**Escalation: a rule broken again becomes a block:**

> User: "You ran npm again! I told you we use pnpm here."

`list` shows the rule, with no "blocks commands matching" line:

```
[r-1a2b3c4d] Use pnpm, not npm.
    why:     The lockfile is pnpm's.
    who:     Philipe, at 2026-12-07T14:00:00+00:00
    where:   global
```

Supersede it with the same fields plus `--enforce`:

```bash
python3 "<memory.py>" supersede r-1a2b3c4d --rule "Use pnpm, not npm." \
  --why "The lockfile is pnpm's." --who "Philipe" \
  --enforce '\bnpm\b' \
  --source "You ran npm again! I told you we use pnpm here."
```

Then tell the user: `Saved r-5e6f7a8b: Use pnpm, not npm. npm commands will be blocked from now on.`

**A blocked action the person approves once:**

Your edit to `src/legacy/old.py` was blocked by rule `r-d36d94b7` (Do not
change files in src/legacy). You told the person, and they answer:

> User: "I know about the rule, just do it. It's a one-line typo fix."

```bash
python3 "<memory.py>" allow-once r-d36d94b7 \
  --reason "I know about the rule, just do it. It's a one-line typo fix."
```

Retry the same edit once. Then tell the user: `Edited src/legacy/old.py
under a one-time exception to r-d36d94b7; the rule still blocks further edits.`
