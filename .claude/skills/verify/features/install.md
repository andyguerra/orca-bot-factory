# Install

`install.sh` copies the engine and one line into a repo's `factory/`, starts the project's settings in `.factory/`, and writes the owner's on the PC with the addresses filled in from the repo. A project gets the factory this way, and every test starts from an install.

## Sub-features

- `install-fresh` installs the dev line into an empty repo.
- `install-launchers` ships `factory/bin/factory` and `factory.cmd`; the launcher prints its usage and exits 2 with no command.
- `install-config` writes the owner's settings with `factory settings init`; `factory settings` shows no unknown, ignored or left-over name.
- `install-stations` writes a `stations.tsv` on the PC that passes `factory stations check`.

## How to get to it (user POV)

- An owner runs `install.sh [--line dev] <repo>`; after a merge here, `sh install.sh --force .` refreshes this repo's own `factory/`.

## Driving it with verify.sh

Preconditions: none; `install` first makes `scratch/` and `scratch.git/` in `$FACTORY_VERIFY_HOME` anew, whatever state they are in.

- **Install.** Run `bash .claude/skills/verify/verify.sh install`. `ok install (N files under factory/)`; `runs/<id>/install.log` holds each command and its output.
- **Read back.** `cat "$FACTORY_VERIFY_HOME/owner/projects/scratch/path"` shows the scratch path, and `runs/<id>/settings` where each value comes from.

## Gotchas

- The scratch remote is named `factory-verify/no-such-repo` on purpose. Never give it a real repo's name here.
- Git warns about LF and CRLF on Windows; the step commits with `core.autocrlf=false`, as an owner's repo would keep the files.
