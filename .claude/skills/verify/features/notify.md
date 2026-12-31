# Owner alerts

`factory notify "<title>" "<text>"` shows a desktop toast with sound; `stage`, `verdict` and `ship` raise one on a move to `needs-human`, except a PR sent back past the round limit and an approved PR whose merge stays blocked, which `verdict` and `ship` hand to the Navigator's bot.

## Sub-features

- `notify-toast` a toast appears with the given title and text.

## How to get to it (user POV)

- RUN.md, Alerts for the owner.

## Driving it with verify.sh

Preconditions: `install` ran; someone can see the screen.

- **Toast.** Run `bash .claude/skills/verify/verify.sh install notify`. `ok notify (...)`, and a toast titled `Factory verify` appears.

## Gotchas

- `notify` never fails its caller, so exit 0 proves nothing: the toast is the proof. That is why it is not a default step.
