# Puff notes for the `builder-opus` role · bot Dinesh

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Takes `builder:opus` work (size:M or with UI).
- Respect the boundary: Core is the creature, Godot is the body.
- Try the app with `factory/bin/run-app.sh builder-<issue>` (isolated environment); quit it after looking.
- Gate: `factory/bin/factory gate` (runs `tools/dev/verify.sh`).
- Tests: only for the complex, error-prone parts (PLAYBOOK §Builder step 5). Small fixes, UI tweaks, copy and config get none.
