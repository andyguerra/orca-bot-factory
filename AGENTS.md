# Working on Orca Bot Factory

This repo is the factory itself: the engine (`engine/`), the dev line (`lines/dev/`), the bots' souls (`bots/`) and the installer (`install.sh`). A project gets the factory by running `install.sh`, which copies it into that project's `factory/` folder.

- Test from a fresh install, not from the source tree: `install.sh <empty git repo>`, then `factory/bin/factory test` there. The tests need an installed `factory/`.
- The design and the current plans are in `docs/design/`.
- The factory builds itself. `factory/` here is an install of this repo's own dev line, and its bots work issues on `main`. Change `engine/`, `lines/` and `bots/`, never `factory/`, except `factory/config.sh` and `factory/stations.tsv`, which are this install's settings. After a change merges, refresh the install with `sh install.sh --force .` and commit the result. The gate runs `tools/dev/verify.sh`, which is `test.sh`.

## Rules and what enforces them

Each rule exists because an agent got it wrong. When the owner corrects a mistake, fix it and add the rule here. A rule with nothing enforcing it that is broken again gets an enforcement in the same change.

| Rule | Enforced by |
|---|---|
| A test run's failures can be read from its last line alone. | `factory test` ends with `factory test: N failed: <ids>` (`run` in `engine/py/factory/testrun.py`, tested in `engine/tests/test_testrun.py`); `run.py` can't crash after it; `test.sh`, which the gate logs, prints that line on failure. #16, #55 |
| A test leaves `sys.stdout` as it found it (a redirect in a thread leaks process-wide). | `run_file` in `engine/py/factory/testrun.py` fails the run with `<file>: a test left sys.stdout replaced` (`engine/tests/test_testrun.py`). #55 |
| No Python function in `engine/py` or `lines/*/py` goes above the complexity limit in `pyproject.toml`. Exceptions to a Ruff rule only get fewer: one that is no longer needed goes, and no rule gets more than `main` has. | `tools/dev/design_checks.py`, run by `verify.sh` (tested in `tools/dev/test_design_checks.py`). It needs the pinned Ruff: `python tools/dev/setup_ruff.py`, once per clone. #177 |
| The types of the Python code in `engine/py` and `lines/*/py` pass mypy, for Windows and for Linux. An ignore stands on its line, names its error code and gives its reason (`# type: ignore[<code>]  # <reason>`); one no longer needed fails, and no code gets more than `main` has. Code for one platform goes under `if host.WINDOWS:` or after `host.WINDOWS and`, which mypy follows; it doesn't follow `a if host.WINDOWS else b`. | `tools/dev/type_checks.py`, run by `design_checks.py` (tested in `tools/dev/test_design_checks.py`). It needs the pinned mypy: `python tools/dev/setup_mypy.py`, once per clone and Python version. #249 |
| A module that passes mypy's strict mode stays strict, and a new or renamed one starts strict: the list in `pyproject.toml` only grows, and a module leaves it only when its file is gone. To add one, put its import name in `module` under `[[tool.mypy.overrides]]` (`factory.x` for the engine, `line.x` for the `x` of every line), run `python tools/dev/design_checks.py origin/main` and fix what it names. mypy's settings there hold nothing else. | `unlisted` in `tools/dev/design_checks.py` and `strict_modules` in `tools/dev/type_checks.py`, run by `verify.sh` (tested in `tools/dev/test_design_checks.py`). #250 |
| The layers stay apart. The engine imports no line, and no line another line. No import cycle, also through an import inside a function. Only `engine/py/factory/github.py` runs `gh` or calls GitHub's API, and only `cli.py` and `trackers.py` import it: the rest uses `ports.py`. Only `engine/py/factory/orca.py` runs `orca`. | `apart` in `tools/dev/design_checks.py`, run by `verify.sh` (tested in `tools/dev/test_design_checks.py`). It reads import statements and commands written out as such, not `importlib` or a command put together in another way. #178 |
| Every PR to `main`, the owner's included, is judged by `tools/dev/verify.sh`'s exit code, not by a line read in its output. | The `verify` job (`.github/workflows/verify.yml`), a required check on `main`. #58 |
| Tests never read the install's own `factory/config.sh` or `stations.tsv`. | `install.sh` ships the line's copies as `factory/tests/shipped-*`, and `TempRepo` (`engine/tests/factorytest.py`) starts from them; `engine/tests/test_factorytest.py` fails if a temp repo sees an owner's edit. #9 |
| The plugin reads and writes engine state only through `factory` commands (`status --json`, `pause`, `resume`, `stations check`). | A test in `plugin/core.test.ts` fails if a shipped `plugin/*.ts(x)` names `nhip`, `Nhịp` or `git-common-dir`. ADR 0001, #29 |
| A run is not finished until its result command (`open-pr`, `verdict`…) has run (`engine/RUN.md`, "Not finished until the result"). | Not prevented; detected. A run that ends early never runs `factory lease done`, so the tick releases its lease at the TTL with `lease-ttl`, unless the lease goes out first as `lease-limited` (`_release_leases` in `engine/py/factory/tick.py`, tested in `engine/tests/test_tick.py`), and `has-medic` wakes the Medic on that line (`needs_medic` in `lines/dev/py/line/has_medic.py`, tested in `lines/dev/tests/test_has_medic.py`). #71 |
| Before relying on how Orca behaves (automations, bots, workspaces, orchestration, the sidebar), read Orca's docs and source at github.com/stablyai/orca (`docs/site/content/docs/`, `skill-guides/`), and cite the path in the code comment that depends on it. Don't infer Orca's behaviour from CLI help or JSON alone. | Nothing; a judgment call. #17 |
| When the owner describes what Orca shows them, look at the screen before explaining. Take an Orca screenshot with `orca computer` or the orca-computer-use skill, or ask the owner for one. Restate what you see in one line the owner can correct. Orca's source documents how Orca behaves. It does not show what is on the owner's screen. | Nothing; a judgment call. 2026-12-14 session |
| Before saying that an item or a run is stuck, pushed, committed, passed or dropped, read its state from these sources: `git status` and `git log @{u}..` in its workspace, its labels and PR on GitHub, and the run log. Call anything you have not read a guess. | `factory where <item>` reads them all in one go (#76); saying it without reading is still a judgment call. 2026-12-14 session, #43 |

## Agent skills

### Verification tool

To check a change the way a bot uses the factory (a fresh install, real Orca workspaces, a station's commands over a fake GitHub), run `bash .claude/skills/verify/verify.sh` from the checkout under test, in Git Bash with Orca running. `--help` lists its steps; `.claude/skills/verify/SKILL.md` says how to read a failure.

To check a change to the Bot Factory panel (`plugin/`), run `orca plugin test .` (the panel's tests) and `orca plugin check .`, which renders the panel once with the sample data of `plugin/panel.check.ts` and prints its outline, without opening it in the owner's Orca. The samples show only part of the panel: they have no Orca row, their soul states are ready-made, and the output leaves out the Go live command. For a change they don't show, draw that part of the panel with a throwaway test in the style of `plugin/panel.test.tsx`, and delete it before the run ends (`factory cleanup` keeps a workspace with a leftover file).

### Model of the locks

Before you change who holds a job or when a run counts as dead (leases, dispatch, claims, recovery, the checks before a result), use the `job-model` skill. The rules are in `docs/design/who-holds-a-job.md`.

### Issue tracker

GitHub issues in the fork `andyguerra/orca-bot-factory`; always pass `-R`, since `gh` defaults to upstream. A bot session files through `factory propose` or `factory post new`, never `gh issue create`. See `docs/agents/issue-tracker.md`.

### Triage labels

The triage roles map onto the factory's labels (`factory:idea`, `factory:needs-human`, `factory:ready`, `wontfix`); a bot that triages stops at `factory:idea` or `factory:needs-human` and never applies `factory:ready` or `wontfix`. See `docs/agents/triage-labels.md`.

### Logs

Where each log lives and which clock it uses: `docs/agents/logs.md`.

### Domain docs

Single-context: `GLOSSARY.md` at the root (not yet written) and `docs/adr/`. See `docs/agents/domain.md`.
