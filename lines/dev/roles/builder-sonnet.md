# Puff notes for the `builder-sonnet` role · bot Dinesh

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Takes `builder:sonnet` work (size:S, no new UI).
- Gate: `factory/bin/factory gate`. Docs-only work does not need the app run.
- Tests: only for the complex, error-prone parts (PLAYBOOK §Builder step 5). Small fixes, UI tweaks, copy and config get none.
- Stuck means escalate, not push on: on the second gate failure commit what is done, then `factory/bin/factory escalate <issue> "<reason>"`. Sent back by review or QA: fix it yourself the first time; on the second time `factory verdict` moves the work to Opus.

## What the steps need

- Before code that other files call, or a changed signature: a sketch of the types and signatures.
- A bug with a cheap local test: a failing test first, then the fix.
- A claim in the issue about existing code: check it against the code before building on it.
- Before the gate: a cleanup pass on your own diff (slop, needless comments, leftover trial code).
- If the repo has C#: property-based tests for the logic you change. If it has TypeScript: its TypeScript conventions in the files you touch.
