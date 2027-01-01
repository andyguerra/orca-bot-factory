---
name: verify
description: Verify the Orca Bot Factory (this repo) the way a bot really uses it, beyond the test suite. Installs the line fresh into a scratch repo, runs `factory start` and `factory cleanup` against real Orca, walks a station's GitHub commands over a fake GitHub, and adds and cancels a throwaway Orca bot item. Use when a change touches engine/, lines/ or install.sh and you need proof it works for real, or when QA checks a factory PR against the real artifact.
---

# Verify the factory

The surface is the `factory` CLI, run by bots from bash, cmd.exe or PowerShell, plus what it does in Orca and on GitHub. `tools/dev/verify.sh` (the gate) runs the tests, whose fakes stand in for Orca and GitHub. This skill runs the real thing where that is safe.

## Launch

There is no server. One command does everything, from this checkout:

```
bash .claude/skills/verify/verify.sh                 # install start cleanup station item (about 1 minute)
bash .claude/skills/verify/verify.sh start cleanup   # only some steps; install is added first whenever a step needs it
bash .claude/skills/verify/verify.sh --dry-run       # the Orca and toast steps print what they would do instead
bash .claude/skills/verify/verify.sh install notify  # notify shows a real toast with sound, so it never runs by default
```

Steps always run in the order below, and nothing runs after a failed `install`: a later step would test an older install. One run at a time: a second one fails at once on `$FACTORY_VERIFY_HOME/lock`. Each step prints `ok <step> (...)`, `skip <step> (why)` or `FAIL <step>: <what>` plus a `next:` line saying what to do. The last line names every failed step; exit 1 when any failed. On Windows run it from Git Bash. From PowerShell use Git's bash, `& "$env:ProgramFiles\Git\bin\bash.exe" .claude/skills/verify/verify.sh`: a bare `bash` there is WSL's.

It works in `$FACTORY_VERIFY_HOME` (default `$TMPDIR/factory-verify`): `scratch/` is the repo the line is installed into, with its own bare `origin` in `scratch.git/`. Every `install` starts both afresh, so a clean-up of the Temp folder that took some of their files does no harm. Orca has no command to forget a project: the first `start` registers `scratch/` in Orca and hides it (`orca repo add`, `orca repo hide`), and it stays registered and hidden after that. Each new `FACTORY_VERIFY_HOME` registers one more, so keep the default unless you need a separate one.

## Doctor

Before driving, or when a step fails strangely:

```
command -v orca shellcheck py python3 git; orca repo show --repo "path:$(cygpath -m "${TMPDIR:-/tmp}")/factory-verify/scratch" --json | head -5
```

Orca must be running for `start`, `cleanup` and `item`. `item` only works inside a bot's chat (the item belongs to that bot); elsewhere it is skipped, not failed.

## Drive

`verify.sh` runs the steps in this order. The feature map (`features/README.md`) says which step checks which command, and how to check the commands it does not run.

- **install**: removes workspaces a failed run left (under `--dry-run` it fails on one instead), empties `scratch/` and `scratch.git/` and makes both repos anew, runs `install.sh --line dev`, checks the launchers and the usage text, checks that it wrote the owner's settings to `$FACTORY_VERIFY_HOME/owner/projects/scratch/` with the repository `factory-verify/no-such-repo` (the scratch remote's name; git's `insteadOf` sends it to the bare origin beside it), runs `factory stations check` on the table there, sets `FACTORY_SHARED_TARGET` to nothing in `.factory/config.sh`, commits and pushes, and reads it all back with `factory settings`.
- **start**: `factory start verify` in the scratch install. Passes only when it prints `WORKTREE=<path>`, the folder has `factory/`, Orca's record of it (`orca worktree show`) has a comment starting with `verify run`, which `factory start` gives `orca worktree create`, and the brief follows. Orca shows any git worktree of a registered project, so being known is not enough.
- **cleanup**: `factory cleanup <that path>` from outside it. Passes only when the folder is gone and Orca no longer lists it.
- **station**: `station.py` runs the installed copy's `factory.cli.main` with the tracker and forge served by the install's `tests/fakegithub.py`: `has-work opus`, `claim opus`, `next-pr review`, `still-mine`, `stage pr <n> rework`, `still-mine` again. It checks exit codes, output and the labels left on the fake.
- **item**: `orca bot item add` a throwaway item, then `orca bot item cancel` it.
- **notify** (only when named): `factory notify "Factory verify" ...`. It never fails by design, so the toast on screen is the proof.

## Evidence

Each run writes `$FACTORY_VERIFY_HOME/runs/<timestamp>/`: `<step>.log` with every command, its stdout, stderr and exit code; `start.brief` with what `factory start` printed; `worktree` with the path it made. Put the run's final lines and the folder path in the report. Proof standards: the real launcher and real Orca, not internal setters; a mutation is proven by reading it back (Orca's `worktree show`, the fake's labels), not by a command's own claim.

What stays fake, and why: GitHub. `trackers.load` has no command-line seam, so `station` swaps the adapters in-process; every subprocess also gets a dummy `GH_TOKEN` and the install names no real repo, so nothing can write as the owner. `gate`, `open-pr`, `verdict` and `ship` are not driven here; their tests cover them (`lines/dev/tests/`).

## Cleanup

The `cleanup` step removes the workspace `start` made. A run that stopped between them leaves a `bot-verify-*` workspace under Orca's `scratch` project; the next `install` removes it, or prints a `note install:` line when only its empty folder would not go. If the record of it in `scratch/.git/worktrees/` is gone too, nothing removes it: delete the folder by hand. Evidence folders under `runs/` are never removed by the tool; delete old ones by hand. Never remove `scratch/` while Orca runs a workspace of it.

## Proving a change breaks it

`verify.sh install start` against a checkout whose `factory start` prints a path without making the workspace fails with `FAIL start: ...` and the reason; one that makes a plain git worktree instead of an Orca workspace fails with `FAIL start: Orca's record of ... has no comment starting with "verify run" ...`.

Keep the map honest as the factory changes: `/maintain-verification-skill`.
