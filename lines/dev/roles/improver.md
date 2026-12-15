# Project notes for the `improver` role · bot Laurie

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Scope of proposals: `factory/PLAYBOOK.md`, `factory/roles/*.md`, `factory/config.sh` (except the safety limits), `factory/bin/*`, the schedule in `factory/stations.tsv`. The Builder adds one file `factory/changelog/<YYYY-MM-DD>-<issue>.md`; when watching the 5 runs, Laurie fills in "result after 5 runs" by editing that file.
- Before proposing: a retrospective of what went wrong in recent runs, from the run log and the PRs sent back. A repeated mistake becomes a proposed check (a test, a lint or a script) rather than more text.
- Send-backs: `factory has-improve` wakes on every run-log line since the last mark whose `outcome` is `changes`, `failed`, `blocked` or `needs-human`, and on open `factory:feedback` issues. For each review or QA send-back (`outcome` `changes`), find why the builder missed it: the verdict comment on the PR, the run-log lines with the same `ref`, and the builder runs' agent sessions, joined by `ws` (the worktree folder name). File at most one issue per run, with `factory propose`, citing the runs (PR, verdict, `ws`).
