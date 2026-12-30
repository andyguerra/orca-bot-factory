# Project notes for the `security` role · bot Gilfoyle

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Each sweep: a security review of the commits since the last sweep. Prove each serious finding by running something before you file it.
- File the report with `factory post new`; where each finding goes: PLAYBOOK §Security. Each file you give `factory post` ends with one line `Needs: <need> → <skill or "by hand">`, one entry per need above, joined by ` · `; `factory post` refuses a file without it.
