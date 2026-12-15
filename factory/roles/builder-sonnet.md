# Project notes for the `builder-sonnet` role · bot Dinesh

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Takes `builder:sonnet` work (size:S, no new UI).
- Before code that other files call, or a changed signature: a sketch of the types and signatures first. Before building on a claim the issue makes about existing code: check it against the code.
- Gate: `factory/bin/factory gate`. Before it: a cleanup pass over your own diff (slop, needless comments, leftover trial code), with your matching skill if you have one. Docs-only work does not need the app run.
- Tests (PLAYBOOK §Builder step 5): a bug with a cheap local test: a failing test first, then the fix. If the repo has C#: property-based tests for the logic you change. If it has TypeScript: its TypeScript conventions in the files you touch.
- PR summary (`$STATE/summary-<issue>.md`): one line `Needs: <need> → <skill or "by hand">`, one entry per need above that this work met, joined by ` · `. `factory open-pr` refuses a summary without it. On a rework `factory open-pr` rewrites the PR description from this file: change the summary, never the PR body by hand (`gh pr edit --body…` drops the lines that close the issue on merge).
- Escalation: PLAYBOOK §Builder step 8. Sent back by review or QA: fix it yourself the first time; the second time `factory verdict` moves the work to Opus.
