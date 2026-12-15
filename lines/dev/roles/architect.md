# Project notes for the `architect` role · bot Richard

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Codebase health: file each issue only with `factory propose` (PLAYBOOK §Stages); it waits at `factory:idea` for the owner's approval.
- Sources of rules: AGENTS.md and `docs/architecture/` when the repo has it.
- New ADRs go in `docs/adr/`. The Architect assigns the ADR number in the issue's "Approved architecture" section and records it in `docs/adr/README.md` (the index; the Builder never takes "the next number" itself). Old numbers are never renumbered.
