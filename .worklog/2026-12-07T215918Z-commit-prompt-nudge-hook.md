# Commit and push the UserPromptSubmit nudge hook

**Their words:**

> Ana and I agreeded today: from now on, tests go in tests/, not in src/, because the CI only that folder

> O C3 e o C4 passaram: numa sessão nova do try-plugin o Claude respondeu que o teste vai em tests/, citando a Ana e o motivo do CI. Rode os testes unitários e, se passarem, faça o commit e o push.

**What I did:**

- The first message came in a try-plugin session on their test project. The nudge hook fired, and I used the remember skill. I ran `list` (no rules), then `add` with the rule "Put tests in tests/, not in src/.", the CI reason, Ana and them as who, and their sentence as source. It was saved as r-9400c3df in the test project's rules file, not in this repo.
- They told me C3 and C4 passed: in a new try-plugin session, Claude answered that the test goes in tests/ and cited Ana and the CI reason.
- I ran `python3 -m unittest discover -s solution/tests`: 38 tests, all OK.
- I committed the prompt nudge hook, its tests, the hooks.json change, the previous worklog entry and this one, and pushed to origin/main.

**Files changed:** solution/hooks/prompt_nudge.py, solution/hooks/hooks.json, solution/tests/test_prompt_nudge.py, .worklog entries

**Where it stands:** done and pushed.
