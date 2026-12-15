# Orca bot items

Bots track their work as Orca items (`orca bot item`). The factory's runs report through them, so the tool proves a run can add and close one.

## Sub-features

- `item-add` adds an item to the bot the command runs under.
- `item-cancel` closes it with a reason.

## How to get to it (user POV)

- A bot runs `orca bot item add` and `orca bot item cancel` from its chat.

## Driving it with verify.sh

Preconditions: run inside a bot's chat (a factory run is one); Orca is running.

- **Add and cancel.** Run `bash .claude/skills/verify/verify.sh item`. `ok item (added and cancelled item N)`.
- **Proof.** `orca bot item show N` shows it `Canceled` with done-means `cancelled by verify.sh`.

## Gotchas

- Outside a bot's chat the step prints `skip item (...)`, not a failure.
- The cancelled item stays in the bot's closed items (`orca bot item list --all`): that is the trace of the check.
