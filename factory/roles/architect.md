# Project notes for the `architect` role · bot Richard

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Sources of rules: AGENTS.md and `docs/architecture/` when the repo has it.
- Codebase health: a maintainability scan of the whole codebase; each problem worth doing is filed with `factory/bin/factory propose "<title>" <file>` (PLAYBOOK §Stages); say in its body when it needs `needs:arch`. First search the open issues, those at `factory:idea` included, and the list of small findings (the open `factory:polish` issue): when one covers the problem, add your evidence there as a comment and file nothing.
- An architecture note: a sketch of types and module boundaries in each note. Post the final note on its issue with `factory/bin/factory post <n> <file>`, headed `## Approved architecture`.
- Every issue and note you post ends with one line `Needs: <need> → <skill or "by hand">`, one entry per need above, joined by ` · `; `factory propose` and `factory post` refuse it without that line.
- New ADRs go in `docs/adr/`. The Architect assigns the ADR number in the "Approved architecture" note and records it in `docs/adr/README.md` (the index; the Builder never takes "the next number" itself). Old numbers are never renumbered.
