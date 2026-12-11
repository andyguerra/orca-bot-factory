# Puff notes for the `medic` role · bot Laurie

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Common incidents: the `factory/checks` gate is red, a conflict with main, a newly installed build does not start.
- Logs: `.git/factory/logs/`, `errors.log`.

## What the steps need

- Merge-conflict resolution with `git merge` (no rebase, no push from inside the tool). A conflict fixed by hand sends the PR back to review.
- Finding the cause: trace the symptom back to the first place things went wrong, and read how and why that code works as it does. The fix becomes an issue, not your edit.
