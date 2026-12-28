# Install

`install.sh` copies the engine and one line into a repo's `factory/`, filling `config.sh` from the repo. A project gets the factory this way, and every test starts from an install.

## Sub-features

- `install-fresh` installs the dev line into an empty repo.
- `install-launchers` ships `factory/bin/factory` and `factory.cmd`; the launcher prints its usage and exits 2 with no command.
- `install-config` lets `factory config-set` change `config.sh`.
- `install-stations` ships a `stations.tsv` that passes `factory stations check`.

## How to get to it (user POV)

- An owner runs `install.sh [--line dev] <repo>`; after a merge here, `sh install.sh --force .` refreshes this repo's own `factory/`. `--force` also replaces `factory/stations.tsv`, so put this install's copy back with `git checkout -- factory/stations.tsv` before committing.

## Driving it with verify.sh

Preconditions: none; `install` empties `$FACTORY_VERIFY_HOME/scratch` first.

- **Install.** Run `bash .claude/skills/verify/verify.sh install`. `ok install (N files under factory/)`; `runs/<id>/install.log` holds each command and its output.
- **Read back.** `grep FACTORY_MAIN_CHECKOUT "$FACTORY_VERIFY_HOME/scratch/factory/config.sh"` shows the scratch path.

## Gotchas

- The install's `FACTORY_REPO` is overwritten with `factory-verify/no-such-repo` on purpose. Never set it to a real repo here.
- Git warns about LF and CRLF on Windows; the step commits with `core.autocrlf=false`, as an owner's repo would keep the files.
