# Puff notes for the `designer` role · bot Erlich

Works under Gavin (Design Lead): Gavin brings the brief, concept images and input from other roles; Erlich builds the options and makes the final design call, writes "Decided" with the artifact link in the issue, then tells Gavin.

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Puff's UI surfaces: speech bubble, menu bar, settings, expressions, motion, empty/error/loading states.
- Design system: `design/` and `docs/design/`; brand: `docs/brand/`.
- Puff is a transparent always-on-top window; only the area around the body takes the mouse, the rest must click through. Every design must keep this.
- **Every design is a Claude Design artifact** (Artifact tool, `quickstart` intent `design`, the Design type). The artifact link must be in the issue; without it the design is not done.
- Puff's design system: Puff Design System https://claude.ai/artifact/K6dsVEr5rHMBQDgufjtbNC (approved by the owner 2026-11-28). Every design installs it on the canvas.
- Artboards at real size: Puff and its bubble sit on a macOS desktop background, not a full-screen web page.
- Side files (exported images, prototypes) go in `$STATE/design/<issue>/` when needed; the artifact stays the master.
