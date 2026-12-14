# Puff notes for the `builder-opus` role · bot Dinesh

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Takes `builder:opus` work (size:M or with UI).
- Respect the boundary: Core is the creature, Godot is the body.
- Before code that other files call, or a changed signature: a sketch of the types and signatures first. Before building on a claim the issue makes about existing code: check it against the code.
- Try the app with `factory/bin/run-app.sh builder-<issue>` (isolated environment); quit it after looking.
- Gate: `factory/bin/factory gate` (runs `tools/dev/verify.sh`). Before it: a cleanup pass over your own diff (slop, needless comments, leftover trial code), with your matching skill if you have one.
- Tests: only for the complex, error-prone parts (PLAYBOOK §Builder step 5). Small fixes, UI tweaks, copy and config get none. A bug with a cheap local test: a failing test first, then the fix. If the repo has C#: property-based tests for the logic you change. If it has TypeScript: its TypeScript conventions in the files you touch.
- PR summary (`$STATE/summary-<issue>.md`): one line `Needs: <need> → <skill or "by hand">`, one entry per need above that this work met, joined by ` · `. `factory open-pr` refuses a summary without it.
