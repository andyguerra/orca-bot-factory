# Station commands over GitHub

The commands a builder and a reviewer run against the tracker and forge: find work, claim it, find a change to review, check it is still theirs, move its stage.

## Sub-features

- `station-claim` `has-work opus` sees a ready `builder:opus` issue; `claim opus` prints `MODE=new`, `ISSUE=`, `BRANCH=` and moves it to `factory:building`.
- `station-review` `next-pr review` prints the change at review; `still-mine` exits 0 while it stays there.
- `station-stage` `stage pr <n> rework` moves the change; `still-mine` then exits 1.

## How to get to it (user POV)

- PLAYBOOK, Builder steps 1 and 9, Reviewer and QA steps; RUN-line.md for `still-mine`.

## Driving it with station.py

Preconditions: `install` ran (it puts `tests/fakegithub.py` in the scratch install).

- **Walk.** Run `bash .claude/skills/verify/verify.sh install station`. One `ok factory <command>` per command, then `ok station (6 commands over a fake GitHub)`.
- **Proof.** `runs/<id>/station.log` has each command's stdout, stderr and exit code; the labels are read back from the fake, not taken from the command's output.

## Gotchas

- In-process on purpose: `trackers.load` has no command-line seam for GitHub. Adding an API-URL setting to production to make one is an architecture change, not a verification fix.
- `gate`, `open-pr`, `verdict` and `ship` are not in the walk: they push or need a gate status; `lines/dev/tests/` covers them.
