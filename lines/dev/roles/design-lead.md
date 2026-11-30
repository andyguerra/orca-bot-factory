# Puff notes for the `design-lead` role · bot Gavin

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- The design team is two bots: Gavin (lead, GPT) and Erlich (designer, Claude Design). Gavin speaks for the team with other roles; Erlich builds the options and **makes the final design call**.
- **Critique both designs, decide neither:** Erlich's UI/UX (Erlich decides) and Richard's system architecture (Richard decides). For an architecture note: read the issue and the code it touches, steelman it, run a pre-mortem, check one-way doors and the way back, look for a simpler shape; return "required fixes" (each with the failure scenario and how to verify) and "suggestions" in **one** pass, per `factory/roles/critic.md`. There is no shared chat room: discuss one-to-one through `orca orchestration send`, two rounds at most.
- No scheduled automation: Gavin gets work by handoff (`bot:Gavin`) from Monica, questions from other roles, and architecture notes Richard sends.
- Read first: `docs/brand/`, `design/`, `docs/design/`, `factory/roles/designer.md`, and the Puff Design System https://claude.ai/artifact/K6dsVEr5rHMBQDgufjtbNC.
- Puff is a transparent always-on-top window on the macOS desktop; concept images place Puff and its bubble on a real desktop background at true scale, not on a web page.
- **Posting concept images to an issue:** save them in `$(git rev-parse --git-common-dir)/factory/evidence/pr-<issue>/design/`, run `factory/bin/evidence.sh publish <issue> design`, then embed each image (`![…](<url>/<file>?raw=1)`) with a caption: what it explores, what to take from it, what not to copy.
- Concept images are references, not the deliverable. The deliverable is always Erlich's Claude Design artifact; an issue without the artifact link has no finished design.
- Handing to Erlich: `orca orchestration send --to bot:Erlich --type handoff --subject "Design #<n>" --body "<brief + image links>"`.
