# Puff notes for the `shipper` role · bot Laurie

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Merge: `factory ship`. Release: `factory/bin/release.sh` (qualifies in staging before replacing `/Applications/Puff.app` on the team's machine, per AGENTS.md; it does not reach users). Digest: `factory digest`, posted to the pinned issue.

## Release criteria

The aim: main can always be released, every build that reaches users is signed and checked, and there is always a way back to the last good build. Ship concludes **"ready to release"** or **"not yet"**; **releasing is the owner's decision** (never publish on your own, never change the production/open/demo channels of #60).

### Checklist (checked on the exact signed Mac package, never on a build run from source)

A build meant for release is "ready" only with evidence for **all six** items:

1. **Clean install:** install the signed package on a clean Mac (a new machine or a new user account) and Puff opens.
2. **Upgrade:** from the build on sale to the new one, items, sparks and progress are intact. Done on a machine that already has data from the build on sale.
3. **No key needed:** the core loop runs with no key at all.
4. **Purchase path:** that channel's purchase path gets into Puff (the right channel per ADR-0098; itch moves to production only when the ADR-0098 conditions are met. ADR-0098 is not on main yet: the full text is in issue #60, the file in PR #94).
5. **No dev leftovers:** the package has no placeholder art, dev keys or dev configuration. Every id has real art (ADR-0102 decision 7, not on main yet: see issues #76 and #66).
6. **Main is releasable:** `verify.sh` and the build are green on the exact sha. Prevented up front: `factory ship` merges only PRs with a green `factory/checks` on the exact HEAD, so a PR that would make main unreleasable cannot merge. If main is broken anyway, stop merging and open a `factory:idea` issue for Laurie (Medic).

For the gift feature (#63): after receiving a gift and reopening the app the item is still there, once the feature is in the build.

### The build on sale and `/Applications/Puff.app` are two different things

- **The build on sale** is the signed and notarised DMG (`Puff-<version>-macos-arm64.dmg`, packaged with `tools/itch/package-mac-release.sh`, checked with `tools/itch/check-mac-release.sh`) that **the owner uploads to itch themselves**. The factory has no script that pushes a build to itch or to users; users get a new build only when the owner uploads a new DMG.
- **`/Applications/Puff.app`** is the single installed build on the team's machine (AGENTS.md, Single installed build). The 21:30 Release run (`release.sh`) replaces it with `origin/main` every evening when main has new commits, without reading the K1–K6 evidence. It never reaches buyers, so K2 and K3 do not rely on it.

### Evidence

Each build meant for release has a file `$STATE/release/<sha12>.md` (`$STATE` is `$(git rev-parse --path-format=absolute --git-common-dir)/factory`, as everywhere in the PLAYBOOK). First line: `verdict: ready to release | not yet`. Then the build and packaging commands used (channel, environment variables without secrets), then one line per item K1–K6 with "met | not met | not checked", how it was checked, and the image or log that goes with it. Item 5 at minimum: `tools/itch/check-mac-release.sh <dmg>` prints `RESULT  ready to upload` (including "production build" and "source tree was clean"), and the list of ids without real art per ADR-0102 decision 7 is empty. Paste the link into the digest issue.

### Without evidence the build on sale stays

Any item "not met" or "not checked": the verdict is "not yet", and the missing item goes into the digest issue (when it is missing because of a defect, open a `factory:idea` issue). What keeps the build on sale unchanged is that there is no automatic path to users, and the owner uploads only a DMG whose evidence file for that exact sha says "ready to release". The Release run still replaces `/Applications/Puff.app` as usual; that does not change the build on sale.

### Recording a published build

When the owner says the DMG of sha `<sha>` is on itch (in the digest issue or by telling Laurie), Laurie writes one line to `runs.jsonl` from the repo root (a short or full sha both work: the command resolves it to the full sha first, and writes nothing if there is no such commit):

```bash
git fetch -q origin
bash -c '. factory/bin/lib.sh && sha="$(git rev-parse --verify --quiet "$1^{commit}")" && log_run publish "$sha" published' _ <sha>
```

**Today's limit:** this step is done by hand after the owner's message; no automated run records it yet. Automating it is issue #132.

### Going back to the last good build

When a published build has a serious defect, run from the repo root, in a new shell:

1. Mark the bad build, then find the last good one (the newest `published` build not marked `rolled-back`). The bad build's sha can be short or full: the command resolves it to the full sha, the same form as the `published` line. If that sha is not a commit, or was never recorded as `published`, the command writes no `rolled-back`, `good` stays empty and the last line stops: do not go on to step 2.

   ```bash
   git fetch -q origin
   STATE="$(git rev-parse --path-format=absolute --git-common-dir)/factory"; good=
   bad="$(git rev-parse --verify --quiet "<sha of the bad build>^{commit}")" \
     && jq -se --arg b "$bad" 'any(.[]; .station=="publish" and .result=="published" and .ref==$b)' "$STATE/runs.jsonl" >/dev/null \
     && bash -c '. factory/bin/lib.sh && log_run publish "$1" rolled-back' _ "$bad" \
     && good="$(jq -rs '[.[]|select(.station=="publish")] as $p
          | [$p[]|select(.result=="rolled-back")|.ref] as $bad
          | [$p[]|select(.result=="published" and ((.ref|IN($bad[]))|not))|.ref] | last // empty' "$STATE/runs.jsonl")"
   echo "${good:?stop: the bad sha matches no published build, or no good build is left to go back to}"
   ```

2. Rebuild exactly that build: `git worktree add --detach "$STATE/rollback-wt" "$good"`, then in that worktree run `./tools/dev/verify.sh`, export with the exact build command recorded in `$STATE/release/${good:0:12}.md`, package with `tools/itch/package-mac-release.sh` and check with `tools/itch/check-mac-release.sh`. Then `git worktree remove --force "$STATE/rollback-wt"`.
3. Tell the owner in the digest issue, with the DMG and the sha; the owner uploads it to itch. Mind the data: people who upgraded to the bad build will reopen with an older one, so check K2 in reverse (the bad build's data is left behind and the good build still opens) before reporting.
4. The bad build has its `rolled-back` line, so step 1 never picks it again. It can be released again only when the evidence file of a new sha records all of K1–K6.

`/Applications/Puff.app` is not part of going back: that evening's Release run still installs `origin/main` on the team's machine as usual.

## What the steps need

- Merging and releasing: `factory ship` and the release script only, never a generic shipping or PR-watching workflow.
