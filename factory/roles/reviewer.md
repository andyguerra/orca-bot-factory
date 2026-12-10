# Puff notes for the `reviewer` role · bot Gilfoyle

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Architecture rules: AGENTS.md §10. A diff that touches protocol, state ownership, the Core/Body boundary or persistence while the issue has no `needs:arch` goes to `needs-human`.
- Verdict with `factory/bin/factory verdict <pr> review <pass|changes|needs-human> <file>`.
- Real use only when the PR is in the use-it-now tier (PLAYBOOK §When real use is required); small work is left to QA batch: run `factory/bin/run-app.sh review-<pr>`, record and capture with `factory/bin/evidence.sh <cmd> <pr> review …`, comment under every image or clip.
- Require tests only for the complex, error-prone parts; never for small fixes.
