# Project notes for the `medic` role · bot Laurie

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Common incidents: the `factory/checks` gate is red, a conflict with main, a newly installed build does not start. Finding the cause: trace the symptom back to the first place things went wrong, and read how and why that code works as it does; the fix becomes an issue filed with `factory propose`, not your edit.
- A conflict with main: resolve it with `git merge` (no rebase, no push from inside a tool). A conflict fixed by hand sends the PR back to review.
- Logs: `.git/factory/logs/`, `errors.log`.
