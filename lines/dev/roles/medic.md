# Project notes for the `medic` role · bot Laurie

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Common incidents: the `factory/checks` gate is red, a conflict with main, a newly installed build does not start. Finding the cause: trace the symptom back to the first place things went wrong, with a read of the commit and PR record explaining why the code is shaped this way; the fix becomes an issue, not your edit.
- A conflict with main: conflict resolution by merge (`git merge`), with no push or rebase inside the step; once the step is done, the Medic pushes the merge with `factory/bin/factory gate` (PLAYBOOK §Medic), and only a merge that is not finished with `factory/bin/factory push`. A conflict fixed by hand sends the PR back to review.
- First search the open issues, those at `factory:idea` included, and the list of small findings (the open `factory:polish` issue): when one covers the problem, add your evidence there as a comment and file nothing. File an issue with `factory/bin/factory propose "<title>" <file>` (PLAYBOOK §Stages), a report on an existing issue or PR with `factory/bin/factory post <n> <file>`. Each ends with one line `Needs: <need> → <skill or "by hand">`, one entry per need above, joined by ` · `; both commands refuse it without that line.
- Logs: `.git/factory/logs/`, `errors.log`; what the last ship and digest runs printed: `.git/factory/nhip/ship.log`, `digest.log`.
