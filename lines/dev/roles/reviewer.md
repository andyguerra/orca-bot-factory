# Project notes for the `reviewer` role · bot Gilfoyle

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Before the verdict: a correctness review of the diff at medium effort by one reviewer, posting no comments and applying no fixes, each finding checked against the code; a check of the diff against the issue's criteria and scope. The verdict is the only report. A diff you don't trust, or one touching code many modules call: also a check of what else the change could break, proving the one fact it is safe because of. If the repo has C#: a hunt for the bugs the tests miss in the changed logic.
- Verdict with `factory/bin/factory verdict <pr> review <pass|changes|needs-human> <file> <sha>`, `<sha>` being the PR's HEAD you read before starting to check (PLAYBOOK §Reviewer step 1). The report ends with one line `Needs: <need> → <skill or "by hand">`, one entry per need above, joined by ` · `; `factory verdict` refuses a report without it.
- Define-once rule: a rule, order or constant is defined once, in code, and comments and docs point to it by name. Flag a diff that restates one in a second place, or that changes one without updating a restatement. Example: PR #73 restated the queue order in seven comments and docs, and one copy had already drifted.
