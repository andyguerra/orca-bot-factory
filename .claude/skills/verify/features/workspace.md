# Run workspace

`factory start <station>` makes a run's workspace through Orca from `origin/<base>` and prints `WORKTREE=<path>` then the brief; `factory cleanup <path>` removes it once it is clean and pushed.

## Sub-features

- `start-workspace` creates an Orca workspace (not a plain git worktree).
- `start-brief` prints RUN.md, the combined settings, the station's role notes and its PLAYBOOK sections after the `WORKTREE=` line.
- `cleanup-one` removes a named workspace from disk and from Orca.

## How to get to it (user POV)

- Every station's automation runs `factory start <station> [<lease>]` first and `factory cleanup <worktree>` last (RUN.md steps 1 and 5).

## Driving it with verify.sh

Preconditions: Orca is running; `install` ran in the same invocation.

- **Start.** Run `bash .claude/skills/verify/verify.sh install start cleanup`. `ok start (Orca workspace <path>)`: the folder has `factory/` and `orca worktree show --worktree path:<path>` has a comment starting with `verify run`, which `factory start` gives `orca worktree create` (Orca shows any git worktree of a registered project, so being known is not enough).
- **Cleanup.** Same run. `ok cleanup (workspace gone from disk and Orca)`.
- **Proof.** `runs/<id>/start.brief` is what a station would read; `runs/<id>/start.log` holds Orca's answer for the workspace.

## Gotchas

- Orca makes workspaces only for a registered project (`repo_not_found` otherwise), so `start` registers `scratch/` once and hides it. It stays in `orca repo list` with `hiddenAt` set.
- `start` sweeps the scratch repo's own `bot-*` workspaces older than `FACTORY_WT_MAX_AGE_HOURS`; it never sees the owner's projects.
- `cleanup` runs from `$FACTORY_VERIFY_HOME`: a sweep never removes the workspace it runs in.
