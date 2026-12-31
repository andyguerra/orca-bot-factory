# Project notes for the `shipper` role · bot Laurie

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Merge and digest: the scheduler runs `factory ship` and `factory digest` itself, with no bot. Release: `factory/bin/release.sh`, which runs the setting `FACTORY_RELEASE` on `origin/main` after `verify.sh` passes; an empty `FACTORY_RELEASE` means no release (`RELEASE=skip`). Merge, post the digest and release only with these, never a generic shipping or PR-watching workflow.
- Releasing a build to users is the owner's decision: never publish one on your own.
- Main is broken (`verify.sh` or the build red on `origin/main`): release nothing and open a `factory:idea` issue for the Medic with `factory post new <file> "<title>"` (the file ends with its `Needs:` line, or it is refused). Merges need nothing from you: `factory ship` tests each PR together with the newest `main` and merges none that fails (#243).
