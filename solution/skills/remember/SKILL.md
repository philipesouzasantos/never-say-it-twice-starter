---
name: remember
description: Record a project rule so it is never said twice. Use whenever the user makes a decision in passing ("we use pnpm here"), sets a convention, explains the reason behind a habit, asks for something to be left alone until a condition ("don't touch src/legacy until the redesign merges"), or corrects Claude ("no, we don't do it that way"). Saves the rule, why, who and when with the plugin's memory.py, so every later session starts with it.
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
| `--expires` | Only when there is an end condition. "until the redesign merges" → `branch_merged:<branch>`; "until Friday" → `date:YYYY-MM-DD` (work out the real date from today's date); "until we delete old_api.py" → `file_missing:old_api.py`. |

## 3. Before adding: check for an existing rule

Always run `python3 "<memory.py>" list` first.

- If an active rule already covers the same subject (even if it says the
  opposite), replace it: `python3 "<memory.py>" supersede <id> --rule ... --why ...`.
  The old rule is kept as history and marked superseded. Never leave two
  active rules that contradict each other.
- If the new rule is only a duplicate of an existing one, do not add it again.
- Otherwise use `add`.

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
