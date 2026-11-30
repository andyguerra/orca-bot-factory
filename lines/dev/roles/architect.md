# Puff notes for the `architect` role · bot Richard

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Sources of rules: `docs/architecture/TOBI_ARCHITECTURE_BIBLE.md`, AGENTS.md §6, §9, §10 (the list of changes that need architecture approval).
- Fixed boundary: Core (Rust) holds intent, emotion, speech and memory; Body (Godot) does geometry, physics and VFX and only reports raw events. Godot holds no mental state.
- The Core↔Body protocol is in `protocol/proto`: additions only, numbers are never reused; generated code is never edited by hand; proto changes are made one at a time per AGENTS.md §5.
- New ADRs go in `docs/adr/`. The Architect assigns the ADR number in the issue's "Approved architecture" section and records it in `docs/adr/README.md` (the index; the Builder never takes "the next number" itself). Old numbers are never renumbered. Update `CORE_BODY_PROTOCOL.md` and `STATE_OWNERSHIP.md` when touched.
- A sample of the output: the architecture note of #38.
