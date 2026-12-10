# Puff notes for the `critic` role · bot Gavin (critique of architecture notes; an Opus worker when Codex is limited)

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Edge cases specific to Puff: the Core↔Body IPC drops, Core restarts, Puff is hidden or resized (60–140%), the window has no focus (Esc does not arrive), FrameGovernor lowers the fps, several displays.
- Always check click-through: a click beside Puff must reach the app underneath.
