# Set up Orca Bot Factory

This guide puts the bot team to work on your own GitHub repository. It takes about an hour, most of
it spent adapting the playbook to your project.

The factory is a working example, not a framework. The scripts are general; step 6 lists the few
parts each project fills in.

## What you need

- **macOS or Windows.** QA records the app on screen, which the scripts do on macOS. See "Windows" below.
- **[Orca](https://orca.dev)** with **Claude Code** signed in. **Codex** is optional: QA, Medic and the
  reviewer's fallback use it first, then fall back to Claude.
- **A GitHub repository you own**, and the GitHub CLI signed in: `gh auth login`.
- **`jq`, `git` and `python3`**: `brew install jq gh`. Add `ffmpeg` if QA should attach video.
- **A check script** that builds and tests your project (step 6). The factory uses it instead of CI.

The `orca` command ships inside the app. If it is not on your `PATH`, use
`/Applications/Orca.app/Contents/Resources/bin/orca` on macOS or
`%LOCALAPPDATA%\Programs\orca\resources\bin\orca.exe` on Windows.

### Windows

- **Git for Windows.** Its Git Bash runs the station scripts. Install it with the default options.
- **Python 3.9 or newer** from python.org, so that `py -3` works. Then run `py -3 -m pip install tzdata`: Windows has no
  time zone data, and the scheduler needs it to read the `cron` column in your `FACTORY_TZ`. If it is missing, the scheduler
  alarms with this command in `nhip/error.log`, and every command that reads the settings stops at a `FACTORY_TZ` line and names it.
- **Run `factory.cmd` from cmd.exe or PowerShell**, in place of `factory/bin/factory` below, for example
  `factory\bin\factory.cmd setup-bots`. In Git Bash, `factory/bin/factory` works as written.
- Orca runs the scheduler's check in cmd.exe. `setup-bots` writes the line for it, so you do not.

## 1. Install the factory into your repository

Or let Orca's **Bot Factory** panel walk steps 1 to 7 (see the README). Install the plugin from this fork, never from
upstream (ngoclinh93qt): upstream's panel installs its bash engine over this one.

```sh
orca plugin install andyguerra/orca-bot-factory      # then again with --approve <fingerprint>
```

```sh
git clone https://github.com/andyguerra/orca-bot-factory ~/orca-bot-factory
~/orca-bot-factory/install.sh --line dev /path/to/your-repo
cd /path/to/your-repo
```

This puts three things in three places:

| | Where | Who changes it |
|---|---|---|
| The program | `factory/` in your repository. `factory/defaults` holds its own settings | an update; never edit it |
| The project's settings and role notes | `.factory/` in your repository | a pull request |
| Your settings and the station table | `~/.orca-bot-factory/projects/<name>/` on this PC | you |

`factory/` holds the engine and dev line scripts in `factory/bin`, the Python program behind `factory <command>`
in `factory/py` (the engine's and the line's commands), their tests in `factory/tests`, and the
line's playbook. To update later, run the same command: scripts, tests and `factory/defaults` are replaced, the playbook is kept
(`--force` replaces it too), and your settings and the project's are left alone.

The installer needs the remote `origin` to be your GitHub repository. Without it, it installs the program and stops there: set the
remote, then run `factory/bin/factory settings init`, which writes your folder. On another PC with the same repository, run that
command alone.

## 2. Point it at your repository

`install.sh` prints your folder on this PC. In its `config.sh` it filled in the first three settings below from your repository, and
the file `path` holds this checkout's folder: write the new one there when you move the checkout. Check them, then add what you want
to change, one `NAME="value"` line each. `factory/defaults/config.sh` lists every setting with its default.

In `config.sh` in your folder. An edit counts at once:

| Setting | What to put |
|---|---|
| `FACTORY_REPO` | `owner/repo` on GitHub |
| `FACTORY_OWNER` | your GitHub user or organisation (it owns the Project board) |
| `FACTORY_BASE` | the branch PRs merge into, usually `main` |
| `FACTORY_TZ` | the time zone of the schedule in `stations.tsv` (default `UTC`) |
| `FACTORY_CHAT_LANGUAGE` | the language of the bots' chat summaries; everything in the repo stays English |
| `FACTORY_NAVIGATOR_BOT` | the Orca bot that is told about a PR sent back too often and checks the other bots' proposals (default `Monica`); you are asked only when it can't be told |
| `FACTORY_REVIEW_QUEUE_MAX` | off by default (`0`); a number switches it on: builders take no new issue while that many PRs wait for review, but still take PRs sent back to them |

In `.factory/config.sh` in the repository. An edit counts once it is on your base branch, so that a pull request can't loosen the
rules it is judged by (before the first commit of `factory/`, the files in this checkout count):

| Setting | What to put |
|---|---|
| `FACTORY_PROJECT_TITLE` | the name of the GitHub Project board to create |
| `FACTORY_APP` | the app window QA records (an app name, or `pid:N`); empty for none |
| `FACTORY_RUN_APP` | the command that starts your app for QA and review, run at the worktree's top folder with `FACTORY_QA_DIR` and `TMPDIR` set |
| `FACTORY_RELEASE` | the command that builds and installs `origin/<base>` after `verify.sh` passes; empty for no releases |
| `FACTORY_MAX_ROUNDS` | how many times a PR may go back to its builder; the next return stops it and hands it to the Navigator (default 1) |
| `FACTORY_PROTECTED_PATHS` | files that decide whether a PR is good enough, written as git shows them (`test.sh`, not `./test.sh`; no wildcards), separated by spaces, a folder with a `/` at the end. Keep the settings files on it: they hold this list. A PR that changes one is built and checked as usual, then waits for you: press **Approve** on its item in Orca (a label on GitHub does not count, since the bots use your account there). Default: the gate's script, the GitHub workflows and the factory's settings files, `factory/defaults/config.sh` included, so an update that changes that file waits for you too. Add your own test script if `tools/dev/verify.sh` calls one; empty turns it off |
| `FACTORY_LIAISON_ISSUE` | the issue Jared uses to talk with a marketing team; ignore it if you have none |
| `FACTORY_SHARED_TARGET` | a build folder every worktree shares (`target` for Rust); empty for none |
| `FACTORY_LEASE_TTL` | minutes before a stuck station run is freed, per station glob |

`factory/bin/factory settings` shows every setting, its value and the file it comes from. Your folder wins over `.factory/`, so you
may also replace a project's value there, for this PC only, except `FACTORY_MAX_ROUNDS` and `FACTORY_PROTECTED_PATHS`: those two
count only in the project's file. The addresses, `FACTORY_TZ` and `FACTORY_SCHEDULER` count only in your
folder. Environment variables set nothing.

`stations.tsv` in your folder is the team: only the stations it lists run. In the columns name, grace, precheck, section and task a
cell may be `=`, which takes the program's value (`factory/defaults/stations.tsv`), also after an update. Bot, models, effort and
hours are always written out, so an update never changes them. If an update drops a station your table takes a `=` value for, that
station stops and you get one alarm. Check a table with `factory/bin/factory stations check <file>`: a broken one stops every station.

### Move an existing project

A project from before this layout has its settings in `factory/`: `config.sh`, `stations.tsv`, `project.env` and `roles/`. They go
on counting, and an update leaves them alone, until you move them:

1. Update the program: `install.sh --force <your repo>` (note your edits to the playbook first). Commit and push `factory/`.
2. In the main checkout, on the base branch and up to date, run `factory/bin/factory settings init`. It writes your folder on this PC and prints
   the files for `.factory/`. First it compares: unless every value and every station stays the same, it names what differs and
   writes nothing. A role note equal to the program's is left out. To print the files again, move your folder away and run it again.
3. In one pull request, add the printed files and delete `factory/config.sh`, `factory/stations.tsv`, `factory/project.env` and
   `factory/roles/`. From a role note, keep only what is your project's own: the program's note is now printed before it. A note you
   never edited is also printed when the program's has changed since: leave that one out.
4. After the merge, `factory/bin/factory settings` shows where each value comes from, and nothing left over.

**The way back:** revert that pull request. The old files are the project's settings again, and your folder still wins, with the same
values or your newer ones. To go back completely, also move your folder out of `~/.orca-bot-factory/projects/`, carry over by hand
what you changed there since, and pull the main checkout.

## 3. Set up GitHub

```sh
gh auth refresh -s project          # the board needs the project scope
factory/bin/setup-github.sh
factory/bin/factory setup-gitleaks  # dev line: the pinned secret scanner the gate runs, once per clone
```

This creates the labels (`factory:ready`, `factory:review`, `size:S`, `risk:*`…), a GitHub Project
with a **Stage** field, and a pinned digest issue. It writes the IDs to `.factory/project.env`:
commit that file. It is safe to run again, also before that.

## 4. Create the bots

The team is nine Orca bots. Bots live in `~/.orca/bots/<name>` and serve every project on the machine,
so you create them once.

| Bot | Role | Folder in this repo |
|---|---|---|
| Monica | Navigator: talks with you, shapes issues | `bots/monicai` |
| Richard | Architect | `bots/richard` |
| Gavin | Design lead | `bots/gavin` |
| Erlich | Designer | `bots/erlich` |
| Dinesh | Builder | `bots/dinesh` |
| Gilfoyle | Reviewer and weekly security | `bots/gilfoyle` |
| Big Head | QA | `bots/big-head` |
| Laurie | Shipper, medic, pipeline improver | `bots/laurie` |
| Jared | Dev ↔ marketing liaison | `bots/jared` |

1. Create each bot in Orca with exactly that name. You can ask any Orca bot to "create a bot named
   Dinesh for building code"; it shows a card, and the bot exists once you press **Create bot**.
2. `orca bot list` shows where each one lives. Copy its soul over the one Orca wrote, and add its
   avatar if you like:

   ```sh
   cp ~/orca-bot-factory/bots/dinesh/SOUL.md ~/.orca/bots/dinesh/SOUL.md
   ```

   The bot names and Monica's folder (`monicai`) must match what `orca bot list` shows. Other
   factory scripts and the station table refer to bots by name.

   The souls name no skills. Each station's role notes (`factory/defaults/roles/<station>.md`) say in its
   steps, in plain words, what each step needs, and the agent picks the matching skill from its
   own skill list, or does the step itself when none matches (`factory/RUN.md` step 3). To change which
   skills your bots use, install or remove skills on their agents; the souls stay as they are.

## 5. Choose the models

Every scheduled job is one row of `stations.tsv` in your folder on this PC (section 2): which bot runs it, on which schedule, with
which models, and which script decides whether there is work at all. The `chain` column lists models
in order of preference: `fable:claude-fable-5-2,codex:gpt-6.2-astra,opus:opus` means Fable, then GPT
through Codex when Fable is out of limit, then Opus. **Without Codex, remove the `codex:` entries.**
A chain may be a single model. The chain `script:-` means no model at all: the `task` column is the
`factory` command to run (`ship`, `digest`).

## 6. Adapt it to your project

These parts are specific to each project. Fill them in for your repo:

- **`tools/dev/verify.sh`**: `factory/bin/factory gate` runs this script on every PR, instead of CI. Create
  it in your repo so that it builds, tests and exits non-zero on failure, and merge it to the base branch first: the
  gate always runs the base branch's copy, on the PR's files, and fails without one. The script must find the repo
  from `$0` or the folder it starts in (the repo's root); the gate refuses one that names `BASH_SOURCE`. Every file the
  script starts, `$0` itself included, is the PR's.
- **`FACTORY_RUN_APP`** and **`FACTORY_RELEASE`** in `.factory/config.sh`: the commands that start your app for QA
  and install a release. Leave `FACTORY_RELEASE` empty, or remove the `release` row from `stations.tsv`, if you do
  not install releases on the factory's machine.
- **The other settings**: `factory/defaults/config.sh` says what each one is for; set the ones that apply.
- **`.factory/roles/<station>.md`**: what a role must know about your project. It is printed after the program's own note for that
  role (`factory/defaults/roles/`), so write only what is yours. Your folder on this PC may have a `roles/` too, printed last.
- **Files the playbook expects in your repo:** an `AGENTS.md` at the root (bots read it first) and
  your product goals in `docs/product/GOALS.md`. `install.sh` creates the issue template,
  `.github/ISSUE_TEMPLATE/factory.md`, when it is missing; edit it to suit your project.

Then check the scripts:

```sh
factory/bin/factory test      # the Python tests: the scheduler, the run log, leases, the GitHub adapter, the line's commands
for t in factory/tests/*-test.sh; do bash "$t" >/dev/null || echo "FAILED: $t"; done
factory/bin/factory test   # on Windows, from cmd.exe or PowerShell: factory\bin\factory.cmd test
```

Commit `factory/`, `.factory/` and the files above to your default branch. Station runs work in fresh worktrees
of that branch.

## 7. Start the schedule

```sh
factory/bin/factory setup-bots
orca automations list                # shows "<repo> · Nhịp"
```

This creates one automation, **Nhịp**, on Laurie, running every 5 minutes. Each tick, its precheck
(`factory tick`) looks at the rows of `stations.tsv` whose time has come. For each station it
runs the station's own work check, and starts a run on the first model in the chain that still has
limit. When there is no work, no model runs, so an idle factory costs nothing. Run the script again
after you edit `stations.tsv`.

## 8. Give it work

Talk to **Monica** in Orca about what you want. She asks what it is for, splits it into small issues,
labels them, and routes UI work through design and bigger changes through architecture. From
`factory:ready` on, the pipeline runs by itself:

```
idea → [design] → [arch] → ready → building → review → qa → approved → merged
```

You only step in when an issue or PR gets `factory:needs-human`, except a PR sent back past the round
limit (`FACTORY_MAX_ROUNDS`) and an approved PR whose merge stays blocked: the Navigator takes those.
Every evening the digest issue sums up the day.

## 9. Watch it and see what it costs

Install **[Bot Metrics](https://github.com/ngoclinh93qt/orca-bot-metrics)**, the companion Orca
plugin:

```sh
orca plugin install ngoclinh93qt/orca-bot-metrics      # then again with --approve <fingerprint>
orca plugin open ngoclinh93qt.bot-metrics --panel bot-metrics
```

Its **Canvas** follows every issue and PR through the stages above, live, from the factory's run log.
**Optimize** ranks what to change to spend fewer tokens, and **Did it work?** checks each change you
make.

## Day to day

| To… | Do |
|---|---|
| Pause everything | `touch "$(git rev-parse --git-common-dir)/factory/nhip/paused"`, or turn Nhịp off in Orca |
| Resume | remove that `paused` file |
| See what ran | `$(git rev-parse --git-common-dir)/factory/runs.jsonl` ([bot run log standard](../engine/spec/README.md)), or Bot Metrics |
| See script errors | `$(git rev-parse --git-common-dir)/factory/logs/errors.log` |
| Send feedback to the improver | label an issue `factory:feedback`, or tell Monica |
| Lend QA the real mouse for one run | label the PR `qa:mouse-ok` |

## When something is off

- **Nothing runs:** check that Nhịp is on (`orca automations list`) and that the `paused` file is
  gone, then read `factory/nhip/error.log` in the git common dir.
- **A label command fails with a Projects (classic) error:** use `factory label`, not
  `gh pr edit`.
- **The disk fills up:** each run deletes its worktree when it finishes (`factory cleanup`), and `factory start` sweeps old `bot-*`
  worktrees after `FACTORY_WT_MAX_AGE_HOURS`. Shared build folders are capped by `FACTORY_TARGET_MAX_GB`.
- **A model is out of limit:** the chain in `stations.tsv` moves to the next model on its own.
- **A builder died mid-run:** `factory has-work` notices once the lane is full and the dead run's lease is gone: it opens
  the PR if the branch already passed the gate, else moves the issue back to `ready` with a 🩺 comment. To read what a
  Claude-run bot was doing, open the newest `~/.claude/projects/C--Users-<user>--orca-bots-<bot>/<session>.jsonl`: Orca runs
  each bot in its home `~/.orca/bots/<bot>` (`src/main/bots/bot-home.ts` in github.com/stablyai/orca) and reads Claude
  transcripts from that folder's bucket under `~/.claude/projects` (`src/main/native-chat/session-file-resolver.ts`).
