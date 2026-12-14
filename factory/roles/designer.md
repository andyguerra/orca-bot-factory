# Project notes for the `designer` role · bot Erlich

Works under Gavin (Design Lead): Gavin brings the brief, concept images and input from other roles; Erlich builds the options and makes the final design call, writes "Decided" with the artifact link in the issue, then tells Gavin.

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Design system: `design/` and `docs/design/`; brand: `docs/brand/`.
- **Every design is a Claude Design artifact** (Artifact tool, `quickstart` intent `design`, the Design type). The artifact link must be in the issue; without it the design is not done.
- Artboards at the real size the user sees the UI.
- Side files (exported images, prototypes) go in `$STATE/design/<issue>/` when needed; the artifact stays the master.
