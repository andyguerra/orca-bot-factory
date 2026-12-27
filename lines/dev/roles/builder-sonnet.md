# Project notes for the `builder-sonnet` role · bot Dinesh

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Takes `builder:sonnet` work (size:S, no new UI).
- Before code that other files call, or a changed signature: a sketch of the types and signatures first. Before building on a claim the issue makes about existing code: check it against the code.
- Gate: `factory/bin/factory gate`. Before it: a slop and style cleanup of your own diff, behaviour unchanged, no refactor outside the issue, with your matching skill if you have one. Docs-only work does not need the app run.
- Before the gate, after the cleanup (PLAYBOOK §Builder step 7a): a fresh helper that only reads checks the diff against the issue, and you fix what it is right about.
- Tests (PLAYBOOK §Builder step 5): a bug with a cheap local test: a failing test first, then the fix; no test when the test path is unclear or expensive. If the repo has C#: property-based tests for the logic you change. If it has TypeScript: its TypeScript conventions in the files you touch.
- PR summary (`$STATE/summary-<issue>.md`): one line `Needs: <need> → <skill or "by hand">`, one entry per need above that this work met, joined by ` · `; and one line `Checked: <what the helper found> → <what was done>`, or `Checked: nothing found`. `factory open-pr` refuses a summary without both. On a rework `factory open-pr` rewrites the PR description from this file: change the summary, never the PR body by hand (`gh pr edit --body…` drops the lines that close the issue on merge).
- Escalation: PLAYBOOK §Builder step 8. Sent back by review or QA: fix it yourself the first time; the second time `factory verdict` moves the work to Opus.
