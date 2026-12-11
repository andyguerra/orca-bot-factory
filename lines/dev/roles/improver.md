# Puff notes for the `improver` role · bot Laurie

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Scope of proposals: `factory/PLAYBOOK.md`, `factory/roles/*.md`, `factory/config.sh` (except the safety limits), `factory/bin/*`, the schedule in `factory/stations.tsv`. Laurie does not make the change herself: she opens a `factory:idea` + `from:improver` issue and hands it to Monica; the Builder does it and adds one file `factory/changelog/<YYYY-MM-DD>-<issue>.md` (never editing `factory/CHANGELOG.md`). When watching the 5 runs, Laurie fills in "result after 5 runs" by editing that entry's own file.
- Numbers: `.git/factory/runs.jsonl`. Worktree cleanup: `factory/bin/factory cleanup`.

## What the steps need

- A retrospective of what went wrong in recent runs, from the run log and the PRs sent back.
- Turning a repeated mistake into a check (a test, a lint or a script) rather than more text. You propose it in an issue; you don't make the edit.
