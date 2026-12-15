# Project notes for the `medic` role · bot Laurie

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Common incidents: the `factory/checks` gate is red, a conflict with main, a newly installed build does not start. Finding the cause: trace the symptom back to the first place things went wrong, with a read of the commit and PR record explaining why the code is shaped this way; the fix becomes an issue, not your edit.
- A conflict with main: conflict resolution by merge (`git merge`), with no push or rebase inside the step; the Medic pushes the merge itself once the step is done. A conflict fixed by hand sends the PR back to review.
- File an issue or a report with `factory/bin/factory post new <file> "<title>" factory:idea` (a report on an existing issue or PR: `factory post <n> <file>`). It ends with one line `Needs: <need> → <skill or "by hand">`, one entry per need above, joined by ` · `; `factory post` refuses it without that line.
- Logs: `.git/factory/logs/`, `errors.log`.
