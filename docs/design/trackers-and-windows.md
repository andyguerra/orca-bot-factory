# Porting the factory to Windows and to trackers other than GitHub

Status: proposal, 2026-12-04. Nothing in this document is built yet.

## Goal

Run the factory on a Windows host with Orca, and let it take work from Jira (later Linear or others) as well as from GitHub Issues. The bot team, the stations, the playbook, and the owner gates stay as they are. Only the bookkeeping layer changes.

The companion research in [orca-software-factories.md](../research/orca-software-factories.md) found no existing project closer to this goal. The work is a port, not a replacement.

## What ties the factory to GitHub today

"GitHub" in the current code is two different systems. Jira replaces only one of them.

- **The tracker** holds work items: issues, their stage, lane, size, dependencies, author, comments, and the digest, liaison, and compass threads.
- **The forge** holds code changes: pull requests, branches, the `factory/checks` commit status, verdict comments with the approved SHA, and the merge.

A team that moves to Jira usually keeps pull requests on GitHub, GitLab, or Bitbucket. So the design needs two ports, not one.

Measured on commit `e83a181`:

- 24 scripts call `gh`. The calls are `gh pr list` (12), `gh issue list` (10), `gh issue view` (8), `gh pr view` (7), `gh api` (11), and 16 others.
- Agents call `gh` directly in 7 places, all in `lines/dev/PLAYBOOK.md`: `gh issue create` (Navigator), `gh pr list --search` (Weekly compass), `gh pr checkout` and `gh pr diff` (Builder, Reviewer, QA). The role notes in `roles/` and `engine/RUN.md` contain no `gh` calls.
- Stage lives in `factory:<stage>` labels on both the issue and its pull request. `set_stage` in `engine/bin/lib.sh` writes both, and `project_sync` mirrors the issue stage to a GitHub Project column.
- An item id is a number everywhere: `#N` in "Depends on" lines, `Closes #N` in PR bodies, `issue#N` in the run log, `factory/<N>-<slug>` in branch names.
- Two rules in the tracker are security rules, not plumbing. The builders' list of ready issues takes only issues authored by `FACTORY_OWNER`, so a stranger's issue never reaches a builder. `factory mouse` treats removing the `qa:mouse-ok` label as a one-time permission.

## What stops it on Windows today

Each item below was observed on this Windows 11 host with Orca, Git Bash 5.3, `gh`, `jq`, and Python 3.13 installed.

| Blocker | Where | Observed |
|---|---|---|
| Orca runs prechecks in `cmd.exe` | `setup-bots.sh:54` writes `"$B/tick.sh"; [ $? -eq 1 ] && exit 1; exit 0` | Orca's bundle spawns prechecks with Node `spawn(cmd, {shell: true})`, which is `cmd.exe` on Windows. `cmd.exe` cannot parse that string. |
| `python3` is the Microsoft Store stub | `install.sh:55`, `tick.sh`, `codex-limited.sh`, `fable-limited.sh` | `install.sh` fails, so `./test.sh dev` fails before any test runs. |
| No IANA time zone data | `tick.sh` `slots()` uses `zoneinfo` | `ZoneInfo('Asia/Ho_Chi_Minh')` raises `ZoneInfoNotFoundError`. Windows Python needs the `tzdata` package. |
| No `lockf` | `tick.sh`, and the Builder's claim script | `lockf` is a BSD tool. Git Bash has neither `lockf` nor `flock`. |
| BSD `date` flags | `date -r <epoch>` in `tick.sh` (4 places), `date -j` and `date -v` in tests | GNU `date -r` reads a file's time, so `date -r 0` fails. |
| Symlinks off | the run workspace script's `ln -s` for the shared build folder (now `factory start`, a junction on Windows) | `core.symlinks=false`. Git Bash `ln -s` copies or fails without Developer Mode. |
| macOS paths and tools | `/Applications/Orca.app` (3 scripts), `/opt/homebrew/bin`, `lsof`, `osascript`, `ditto`, `open -a` | The Orca CLI is at `%LOCALAPPDATA%\Programs\orca\resources\bin\orca`. |
| `ffmpeg -pattern_type glob` | `evidence.sh` | Windows builds of ffmpeg do not support glob input. The frames are already numbered `%05d.jpg`. |
| Codex runs commands in PowerShell | Playbook commands such as the Builder's `eval "$(...)"` around its claim script | Claude Code on Windows uses Git Bash. Codex uses PowerShell, so a station on a `codex:` model cannot run bash syntax. Inferred from Codex's Windows behavior, not tested here. |

### Process spawn cost decides the implementation language

Measured on this host, 20 runs each:

| Command | Time per call |
|---|---|
| `/usr/bin/true` | 257 ms |
| `python -c 0` | 300 ms |
| `jq.exe` | 435 ms |
| `jq` through the scoop shim | 580 ms |
| `orca automations list` | 2.5 s |

The floor is process creation, not the tools. System time dominates each run, which suggests endpoint security scanning. That cause is a guess and was not checked. On macOS the same spawns take a few milliseconds.

`tick.sh` must finish inside Orca's 120-second precheck limit, and it stops dispatching after a 90-second budget. An idle tick spawns `cat`, `awk`, and `date` several times per station. With 16 stations that is roughly 60 to 100 processes, or 15 to 25 seconds before any precheck runs. Each precheck then calls `gh` and `jq` again. This estimate comes from reading the code, not from a timed run, because the current `tick.sh` cannot run on Windows. A busy tick on this host would plausibly miss its budget, and stations would drift by 5-minute slots.

## Two shapes

### Shape A: keep bash, add adapter files

`lib.sh` sources `tracker-$FACTORY_TRACKER.sh` and `forge-$FACTORY_FORGE.sh`. Each file defines the same functions, such as `item_query`, `item_set_stage`, and `change_merge`. A `platform.sh` replaces `lockf`, `date -r`, and `ln -s`. The precheck becomes `bash.exe -c "..."`.

- It is the smallest diff, and the fork stays close to upstream, which changes daily.
- Every bookkeeping step still runs as a chain of `gh`, `jq`, and `awk` processes. On this host that costs 250 to 600 ms per process.
- Codex stations still need bash wrapped in PowerShell.
- The tests keep faking `gh` with shell stubs, once per adapter.

### Shape B: one cross-platform `factory` program with typed ports

The bookkeeping moves into one Python program, `factory`, with standard library only plus `tzdata` on Windows. It runs as one process per command and talks HTTP in-process. Thin launchers `factory/bin/factory` (sh) and `factory/bin/factory.cmd` let bash, PowerShell, and `cmd.exe` all call `factory <verb>` the same way. The Orca precheck becomes `factory\bin\factory.cmd tick`.

- One process per command removes the spawn cost. The tracker and forge calls become in-process HTTP requests.
- One command syntax works in Git Bash, PowerShell, and `cmd.exe`, so Codex stations work unchanged.
- Locks, atomic writes, time zones, and junctions come from the Python standard library on both platforms.
- The tests use in-memory trackers and forges instead of shell stubs for `gh`.
- It rewrites 1,415 lines of bash and 11 test files. The bash encodes many lessons from real runs, and the comments and `changelog/` entries are the specification for each one. The fork stops taking upstream script changes. Upstream prose, such as the playbook, roles, and souls, still merges.

### Recommendation: Shape B

The spawn measurement decides it. Shape A works on macOS, but on this host it adds a fixed cost to every bookkeeping step that no adapter design can remove. Shape B also fixes the Codex and `cmd.exe` problems as a side effect of having one command syntax. The cost is the rewrite and the break from upstream scripts. Both are paid once, and the tracker seam forks every `gh` call site in either shape anyway.

If Windows with GitHub is needed before the rewrite lands, a Shape A patch of the Windows blockers alone is a stopgap. It does not add the tracker seam.

## The domain model

Names are Python, but the shape matters more than the language.

```python
ItemId = NewType("ItemId", str)      # "123" on GitHub, "ABC-123" on Jira
ChangeId = NewType("ChangeId", str)  # "45" on GitHub, "!45" on GitLab

class Stage(StrEnum):
	IDEA = "idea"; DESIGN = "design"; ARCH = "arch"; READY = "ready"
	BUILDING = "building"; REVIEW = "review"; REWORK = "rework"; QA = "qa"
	APPROVED = "approved"; NEEDS_HUMAN = "needs-human"

@dataclass(frozen=True)
class Item:
	id: ItemId
	title: str
	body: str                # Markdown
	stage: Stage | None
	flags: frozenset[str]    # builder:opus, size:S, needs:arch, from:marketing ...
	trusted: bool            # authored by the owner; computed by the adapter
	open: bool
	url: str

@dataclass(frozen=True)
class Change:
	id: ChangeId
	branch: str
	head_sha: str
	stage: Stage | None
	flags: frozenset[str]    # builder:*, size:*, qa:mouse-ok, qa:skip ...
	item: ItemId | None
	verdicts: tuple[Verdict, ...]   # parsed from <!-- factory:<station>:<verdict> sha=... --> comments

class Tracker(Protocol):
	def get(self, id: ItemId) -> Item: ...                          # consistent read
	def query(self, stage: Stage, flags: Iterable[str] = ()) -> list[ItemId]: ...  # may lag; trusted items only
	def set_stage(self, id: ItemId, stage: Stage) -> None: ...      # idempotent; also mirrors to the board
	def set_flags(self, id: ItemId, add=(), remove=()) -> None: ...
	def take_flag(self, id: ItemId, flag: str) -> bool: ...         # remove once; True only for the remover
	def comment(self, id: ItemId, markdown: str) -> None: ...
	def create(self, title: str, body: str, stage: Stage, flags: Iterable[str]) -> ItemId: ...
	def open_dependencies(self, id: ItemId) -> list[ItemId]: ...    # raises Unverified when unreadable
	def close(self, id: ItemId) -> None: ...                         # done; nothing when already closed
	def thread(self, name: str) -> ItemId: ...                      # digest, liaison, compass

class Forge(Protocol):
	def get(self, id: ChangeId) -> Change: ...
	def query(self, stage: Stage, flags: Iterable[str] = ()) -> list[ChangeId]: ...
	def open(self, branch: str, title: str, body: str, item: ItemId, flags: Iterable[str]) -> ChangeId: ...
	def update_body(self, id: ChangeId, body: str, item: ItemId) -> None: ...  # names the item as `open` does
	def set_stage(self, id: ChangeId, stage: Stage) -> None: ...
	def set_flags(self, id: ChangeId, add=(), remove=()) -> None: ...
	def take_flag(self, id: ChangeId, flag: str) -> bool: ...
	def comment(self, id: ChangeId, markdown: str) -> None: ...
	def set_check(self, sha: str, state: CheckState, description: str) -> None: ...
	def check(self, sha: str) -> CheckState: ...
	def merge(self, id: ChangeId, expected_sha: str) -> MergeResult: ...   # Merged | HeadMoved | Conflict
	def fetch_ref(self, id: ChangeId) -> str: ...                   # git ref to check out
```

The station logic, such as claim, verdict, ship, and escalate, becomes plain functions that take a `Tracker`, a `Forge`, and a clock. Tests pass in-memory versions of all three.

### Decisions inside the model

- **Stage stays a label in every tracker.** GitHub uses `factory:ready`. Jira uses a label with a configurable prefix, `factory-ready` by default, because Jira labels allow no spaces and the colon has not been tested. The label is the source of truth, so the factory works with any Jira workflow and needs no Jira admin. Jira status becomes an optional board mirror, the same job `project_sync` does for the GitHub Project today. The mirror maps a stage to a status name and moves the item by transition name at run time, never by a saved transition id. A stage with no mapped status leaves the board alone.
- **The pull request's item is the one its branch names** (`branch_item` in `engine/py/factory/ports.py`). The PR body also carries a hidden marker, `<!-- factory:item=ABC-123 -->`. The last marker in the body counts, and `open` and `update_body` end the body with the item's own unless the last one already names it, so a summary that quotes another item's marker cannot stand in for it. The GitHub tracker adds `Closes #N`, and the Jira tracker puts the key in the PR title so Jira's development panel links it. This removes the GraphQL `closingIssuesReferences` call in the shell helper that finds a pull request's issue, which works only when issues and pull requests live in the same GitHub repository.
- **Dependencies keep the body convention.** The line `Depends on: #12, ABC-7` works in every tracker, and the parser accepts both id shapes. A tracker may also read native links, such as Jira "is blocked by". An unreadable dependency still raises `Unverified` and never counts as closed.
- **Trust stays in the adapter.** GitHub checks the author. Jira checks the reporter's account id against `FACTORY_OWNER_JIRA`. Jira projects often have many reporters, so this rule matters more there than on GitHub.
- **`take_flag` is the mouse rule.** The GitHub version is the current label DELETE that fails with 404 when the label is already gone. Jira has no conditional label delete. The Jira version must remove the label and then read the issue history to confirm that this run removed it. Until that exists, keep `qa:mouse-ok` on the forge side, where it lives today anyway.
- **Closing an item on merge is explicit.** `ship` calls `close` after every merge. On GitHub `Closes #N` usually closed the issue already, so `close` does nothing then; it still closes an issue whose `Closes #N` line was lost (#40). On Jira `close` transitions to the mapped done status.
- **One item, one repository.** A factory install serves one repository, and one item produces one pull request in it. A GitHub issue already lives in its repository. A Jira project often spans several repositories, so each install reads only its own items through a JQL filter in config, such as `component = app` or `labels = repo-app`. When work touches two repositories, the Navigator splits it into one item per repository and links them with a `Depends on:` line. The bots stay shared across repositories, as they are today.
- **Several trackers at once.** One install may read items from more than one tracker, for example Jira for product work and GitHub issues for the threads the bots open themselves (digest, ideas, feedback). `FACTORY_TRACKERS="jira github"` lists them; the first one is where new items and standing threads go unless a thread names its own. A composite tracker sends each call on an id to the tracker that owns it (`123` and `ABC-123` cannot be confused), merges `query` results, and orders them by creation time, because "lowest id first" means nothing across trackers. Each tracker keeps its own trust rule. Station code never assumes one tracker and never reads an id as a number. The forge stays one per install (GitHub).
- **Item ids are opaque strings.** Branch names become `factory/ABC-123-<slug>`. The run log writes `issue#ABC-123`. That breaks the current wording of `bot-run-log-v1.schema.json`, which says `issue#<n>`, and probably the [Bot Metrics](https://github.com/ngoclinh93qt/orca-bot-metrics) parser. Agree on a v1.1 with the Bot Metrics author before Jira lands.

### Adapters

| Port | Adapter | Calls | Auth |
|---|---|---|---|
| Tracker | `github` | GitHub REST | `gh auth token`, read once per process |
| Tracker | `jira` | `orca jira` commands, or Jira REST | Orca's saved Jira connection, or an API token in the OS keychain |
| Tracker | `linear` | `orca linear`, or Linear GraphQL | Orca's saved connection |
| Forge | `github` | GitHub REST | `gh auth token` |

`orca jira` covers search by JQL, issue read, create, comments, labels, and transitions by status name. It keeps the Jira token inside Orca, which matches the rule that no bot moves a secret into a file. It costs 2.5 seconds per call on this host. Use it for agent-facing commands and for prechecks that run one query. Use direct REST if the tick budget needs it. Whether `orca jira issue --json` returns issue links is not known yet, because no Jira site is connected on this host.

Only the GitHub forge is planned. A GitLab or Bitbucket forge fits the same port when a team needs one.

## Where the code goes

```
factory/
  bin/factory, bin/factory.cmd      launchers
  factory/                          the Python package
    cli.py                          one subcommand per current script: tick, lease, workspace, brief, claim, gate, verdict, ship ...
    platform.py                     lock, atomic write, junction or symlink, Orca CLI path, Python and bash discovery
    runlog.py                       bot run log v1, the run_words table
    schedule.py                     cron slots, leases, model fallback (today's tick.sh and *-limited.sh; the lease is `lease.py`)
    ports.py                        Item, Change, Stage, Tracker, Forge
    trackers/github.py, jira.py
    forges/github.py
    lines/dev.py                    claim, has_work, next_change, open_change, gate, verdict, ship, escalate, mouse, digest
  config.toml                       replaces config.sh, parsed at the boundary into one typed Config
  stations.tsv, brief.tsv, PLAYBOOK.md, roles/   unchanged format
```

Project-specific commands become config entries, not line scripts. Examples are `verify = "tools/dev/verify.sh"`, `run_app`, and `release`. `release.sh` and `run-app.sh` are Puff's install and launch steps for macOS. They belong to the project, not the dev line.

The playbook keeps its words. Its commands change from the scripts in `factory/bin` to `factory claim opus` and the like, and the 7 direct `gh` calls become `factory item create`, `factory change list --merged-since`, `factory change checkout`, and `factory change diff`. No command uses `eval` or `$(...)`, so the same line runs in every shell.

## What not to port

Checked 2026-12-09 against Orca 1.4.300 and the open issues and pull requests on [stablyai/orca](https://github.com/stablyai/orca). Orca has no public roadmap, so "planned" below means an open pull request or issue, not a promise.

- **Model fallback.** Orca merged account switching on usage limits in PR #61080. PR #60945, which adds a usage-limit fallback order for bots, is open. Do not port `codex-limited.sh` and `fable-limited.sh` until that PR is decided.
- **Polling on GitHub.** Orca automations can start on `github.labeled`, `github.ci_passed`, `github.pr_pushed`, and `github.pr_merged`. A GitHub-only install could start review, QA, and ship on events instead of the 5-minute tick. Jira has no trigger, so the tick stays for Jira.

Port only what Orca neither has nor plans: the stage machine and its stale-run guards, approval pinned to a commit SHA, leases and claim locks, the local gate with its secret scan, intake that trusts only the owner's items, escalation and the rework cap, and the run log.

## Plan

Each phase ends with a check that runs on both macOS and Windows.

1. **Subtract.** Move Puff's `release.sh`, `run-app.sh`, the Godot app name, and the Vietnamese chat default into project config. Check: `./test.sh dev` passes on macOS with no behavior change.
2. **Engine in Python.** Port `tick`, `lease`, `workspace`, `cleanup`, `brief`, the run log, and the limit checks. The line's bash scripts call `factory log-run` and friends. Delete each engine script in the same change that ports it. Check: the `tick-test.sh` and `cleanup-test.sh` cases pass as Python tests on both systems. Then run one real scheduled Nhịp on Windows through `factory.cmd tick` and time it.
3. **Ports with GitHub adapters.** Write `ports.py`, the in-memory fakes, and the GitHub tracker and forge. Every dev-line script that talks to the tracker or the forge is now a `factory` command (done: `still-mine`, `next-pr`, `has-work`, `claim`, `open-pr`, `gate`, `verdict`, `escalate`, `ship`, `mouse`, `digest`, `liaison-feed`, `liaison-post`, and the prechecks `has-liaison`, `has-qa-batch`, `has-medic`, `has-improve`, plus the engine's `improver-mark`, `label` and `stage`). Still bash: `setup-github.sh`, `evidence.sh`, `release.sh`, `run-app.sh`. Port each script's test cases first, then delete the script and update the playbook lines that call it. Check: the full dev suite passes, then one PR goes through build, review, QA, and ship on this fork, with the factory installed on a `factory-sandbox` branch that is also its `FACTORY_BASE`, so nothing merges into `main`.
4. **Jira tracker.** Start with the shared tests: one set that describes how any tracker behaves behind the `Tracker` port (queue order, `Unverified` instead of a guess, idempotent stage changes, a flag taken once), written from `ports.py` and not from how GitHub works. `GitHubTracker` passes it first, then every other tracker, the composite one included. Then add the Jira adapter, the composite tracker for `FACTORY_TRACKERS` with more than one tracker, `factory setup jira` to create labels and record the status map, and the run log v1.1 change agreed with Bot Metrics. Check: one Jira item goes from `ready` to merged with its pull request on GitHub, in an install that also reads GitHub issues.

## Open questions to settle by running

- Does `orca jira` work from an unattended precheck, before anyone opens the Orca window? Run a test automation with `orca jira search` as its precheck.
- Does a Codex station on Windows run `factory\bin\factory.cmd` from PowerShell without changes? Run one Codex QA dispatch.
- Does `orca jira issue --json` include issue links? Connect a Jira site and read one linked issue.
- Does a Jira label accept `factory:ready`? If yes, use the same prefix as GitHub.
- How long does an idle and a busy tick take on this host after phase 2? The 90-second budget holds only if the answer is under about 30 seconds.
