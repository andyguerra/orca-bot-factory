# Project notes for the `improver` role · bot Laurie

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Scope of proposals: `factory/PLAYBOOK.md`, `factory/roles/*.md`, `factory/config.sh` (except the safety limits), `factory/bin/*`, the schedule in `factory/stations.tsv`. The Builder adds one file `factory/changelog/<YYYY-MM-DD>-<issue>.md`; when watching the 5 runs, Laurie fills in "result after 5 runs" by editing that file.
- Before proposing: a retrospective of what went wrong in recent runs, from the run log and the PRs sent back. A repeated mistake becomes a proposed check (a test, a lint or a script) rather than more text.
- Send-backs: `factory has-improve` wakes on every run-log line since the last mark whose `outcome` is `changes`, `failed`, `blocked` or `needs-human`, and on open `factory:feedback` issues. For each review or QA send-back (`outcome` `changes`), find why the builder missed it: the verdict comment on the PR, the run-log lines with the same `ref`, and the builder runs' agent sessions, joined by `ws` (the worktree folder name). File at most one issue per run, citing the runs (PR, verdict, `ws`).
- Weekly watch (the Friday `improve-week` run, PLAYBOOK §Improver): Orca release notes and upstream commits; at most 2 Orca issues and 1 "Merge upstream H" issue a week, the Orca ones deletions only, never a layer on top of Orca. Orca gaps we work around, each to check in the release notes; when one is fixed, file the deletion or follow-up it allows (owner, 2026-12-14, #46):
  - A one-off bot run (`--runs-in new`) is marked finished when its background work clears, which stops a chat Claude Code just woke for that result. Workaround: #71; relax its rule once fixed.
  - A bot-created workspace keeps no link to the chat that created it. Workaround: #68 puts the session id in the workspace comment; drop that part once Orca links them.
  - A bot's own run cannot start inside a workspace (no `--runs-in` for a workspace). When it ships, the owner wants bot runs shown as workspaces with their chat inside and a board status; #68 is on hold until then.
  - The bot avatar spinner does not refresh until the owner clicks the bot's chat. Nothing to delete; note when it's fixed.
