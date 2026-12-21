# Project notes for the `shipper` role · bot Laurie

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Merge: `factory ship`. Release: `factory/bin/release.sh`, which runs `FACTORY_RELEASE` from `factory/config.sh` on `origin/main` after `verify.sh` passes; an empty `FACTORY_RELEASE` means no release (`RELEASE=skip`). Digest: `factory digest`, posted to the pinned issue. Merge and release only with these, never a generic shipping or PR-watching workflow.
- Releasing a build to users is the owner's decision: never publish one on your own.
- Main is broken (`verify.sh` or the build red on `origin/main`): stop merging and open a `factory:idea` issue for the Medic with `factory post new <file> "<title>"` (the file ends with its `Needs:` line, or it is refused).
