---
name: orca-bot-factory
description: Set up, run and fix an Orca Bot Factory, a team of Orca bots that works a GitHub repository through a pipeline of stations (build, review, QA, ship) on one scheduler. Use it to install the factory into a repo, add or change a station, pause or resume the team, find out why nothing runs, or start a new line (for example a marketing line).
---

# Orca Bot Factory

A factory has two parts, installed into a repository as `factory/`:

- **The engine** (shared by every line): Nhịp, one Orca automation every 5 minutes that reads the
  station table and dispatches each station's run. It also handles leases (one run per station at a time), model fallback when a
  model hits its limit, prechecks that spend no model tokens when there is no work, the run log, and
  `factory start`, which makes a run's worktree and prints only what a station needs to read (with `factory cleanup`
  to remove it afterwards).
- **A line**: the process for one kind of work. `dev` is issue → PR → review → QA → ship. A line is its
  `PLAYBOOK.md`, `stations.tsv`, `config.sh`, `roles/`, `brief.tsv`, `RUN-line.md` and its own scripts.

Source: https://github.com/andyguerra/orca-bot-factory (`engine/`, `lines/<name>/`, `bots/`, `install.sh`).
The `orca` command ships inside the app: if it is not on `PATH`, it is `/Applications/Orca.app/Contents/Resources/bin/orca`
on macOS and `%LOCALAPPDATA%\Programs\orca\resources\bin\orca.exe` on Windows.
The factory needs Python 3. On Windows, read "Windows" in the source's `docs/INSTALL.md` before installing.

## Install into a repository

1. Get the source: `git clone https://github.com/andyguerra/orca-bot-factory ~/orca-bot-factory`. If the folder is
   already there, check that `git -C ~/orca-bot-factory remote get-url origin` names that repository, then run
   `git -C ~/orca-bot-factory pull`.
2. `~/orca-bot-factory/install.sh --line dev <repo>`. The program goes in `factory/`, the project's settings in
   `.factory/`, and the owner's in a folder on this PC (`~/.orca-bot-factory/projects/<name>/`), which it prints. The
   repository, its owner, the base branch and the checkout's folder are filled in there from git.
3. Go through the settings with the owner (`factory/bin/factory settings` shows them all; `factory/defaults/config.sh` explains them).
   In `config.sh` in the owner's folder, ask about `FACTORY_TZ` (the time zone of the schedule),
   `FACTORY_CHAT_LANGUAGE`; in `.factory/config.sh`, for dev, `FACTORY_SHARED_TARGET`: `target` for Rust, empty otherwise.
4. Go through `stations.tsv` in the owner's folder with them: which bot runs each station, which models (the `chain`
   column, `label:model` in order of preference), and the hours. Remove the `codex:` entries if Codex is not
   signed in. Remove the stations they do not want.
5. Dev line only: the repo's base branch needs `tools/dev/verify.sh` (build and test, non-zero on failure; `factory gate` runs it
   instead of CI) and an `AGENTS.md` at the root. `install.sh` creates `.github/ISSUE_TEMPLATE/factory.md` when missing;
   commit it with `factory/` and `.factory/`.
6. Run the tests: `factory/bin/factory test`, then `for t in factory/tests/*-test.sh; do bash "$t" >/dev/null || echo "FAILED $t"; done`.
7. `gh auth refresh -s project && factory/bin/setup-github.sh`. Dev line: then `factory/bin/factory setup-gitleaks`, once per
   clone; `factory gate` stops without it.
8. Bots: every bot named in `stations.tsv` must exist in Orca (`orca bot list`). The owner creates missing ones;
   their souls are in `~/orca-bot-factory/bots/<name>/SOUL.md`. Never press Create or approve anything for the owner.
9. Commit `factory/` and `.factory/` (dev line: also `.github/ISSUE_TEMPLATE/factory.md`, `tools/dev/verify.sh` and `AGENTS.md`) to the base branch and push. Station runs work
   in fresh worktrees of `origin/<base>`.
10. `factory/bin/factory setup-bots`, then `orca automations list` shows `<project> · Nhịp`.

Update later with the same `install.sh` command. It replaces scripts and tests, and keeps the playbook unless the owner
asks for `--force`. No update touches the settings. A project that still has them in `factory/`: "Move an existing project" in the
source's `docs/INSTALL.md`.

## Change a station

Edit the station's row in the owner's `stations.tsv` (`factory/bin/factory settings` names the file). The columns are separated by tabs:
`key bot name chain effort cron grace precheck section task`. A cell `=` takes the program's value.

- `precheck` is a script in `factory/bin`, or `factory <command> [arguments]` (for example `factory next-pr qa`). Exit 0 means there is work.
- `chain` is the models in order of preference, or `script:-` for a station with no model: its `task` is then the `factory` command to run, with its
  arguments, `effort` is `-`, and its output goes to `nhip/<key>.log`. Only the Nhịp scheduler runs one.
- `effort` is one effort for every run, or one followed by `<word>:<effort>` pairs: `medium,rework:high` runs at high when
  the precheck prints `rework`, and at medium otherwise.
- `section` picks the role notes and the `brief.tsv` row.

Check it with `factory/bin/factory stations check <file>`, then rerun `factory/bin/factory setup-bots`. A new section also needs a row in
`factory/brief.tsv` and a `## <Section>` in `PLAYBOOK.md`.

## Pause, resume, see what happened

- **Pause:** `touch "$(git rev-parse --git-common-dir)/factory/nhip/paused"`. **Resume:** delete that file.
- **Runs:** `$(git rev-parse --git-common-dir)/factory/runs.jsonl`, one JSON line per event.
- **Script errors:** `…/factory/logs/errors.log`. **Scheduler errors:** `…/factory/nhip/error.log`.

## Nothing runs: check in this order

1. `orca automations list`: Nhịp exists and is enabled.
2. There is no `nhip/paused` file.
3. Read the tail of `nhip/error.log`.
4. Run the station's precheck by hand from the main checkout: `factory/bin/<precheck>; echo $?` (for `factory <command>`: `factory/bin/factory <command>; echo $?`). Exit 1 means no
   work, which is normal.
5. A lease stuck from a dead run is in `nhip/<key>.lease`. Nhịp frees it after the TTL in `FACTORY_LEASE_TTL`.
6. Out of model limit: `factory/bin/factory limited codex` or `limited fable` exits 0 while limited, and the chain
   then moves to its next model.

## Start a new line (for example marketing)

1. Copy `lines/dev` to `lines/<name>` in the factory source and keep only what the new work needs.
2. Define the line's stages in `config.sh` `FACTORY_STAGES`. Each stage becomes a `factory:<stage>` label.
3. Write `PLAYBOOK.md`, with a `## Stages` section and one `## <Section>` per station, and fill `brief.tsv`.
4. Write `stations.tsv` and one precheck per station that takes work. A precheck must be cheap: `gh` and files
   only, never a model.
5. Put the line's helpers in `bin/lib-line.sh`. The engine's `factory/bin/lib.sh` sources it. A line's own Python commands go in
   `py/line/__init__.py` as `COMMANDS = {name: fn(args) -> exit code}`; `install.sh` copies them to `factory/py/line/` and
   `factory <name>` runs them. Its tests are `tests/test_*.py`.
6. Run `./test.sh <name>` in the factory source, then `install.sh --line <name> <repo>`.

A repository holds one line in `factory/`. To run two lines on one product, give each line its own repository,
for example the app repo for dev and a content repo for marketing.

## Rules

- Scripts keep the books and agents do the thinking. Change stage labels only through `factory stage`.
  Add or remove labels with `factory label`, not `gh pr edit`.
- Never move secrets out of the keychain or into files, logs, issues or chat.
- Write everything that goes to the repo or GitHub in English. Use the owner's language only in chat.
