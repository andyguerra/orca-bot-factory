# Bots as managers: plan

Status: plan, waiting for the owner's go. Nothing here is built yet.

## Goal

A station's bot run acts as a manager. It does its work in a workspace that Orca shows on the project board, owned by the bot and linked to the item. It may start worker agents in their own visible workspaces and brief them with the skills to use. When the run ends with its work pushed, its workspaces are removed. Git and Bot Metrics are the record, not the board.

## What the prototypes settled (2026-12-10, on `factory-sandbox`)

| Question | Answer | Evidence |
|---|---|---|
| Is a workspace a bot creates linked to that bot? | Yes, automatically. `orca worktree create` run from a bot's session records `botOwner: {botId, how: created}` and a lineage whose parent is the bot's folder workspace (`folder:<id>`, origin `orchestration`). | Laurie's throwaway run, `orca worktree show --json` on `proto-bot-ws` |
| Does `orca orchestration worker-start` work on Windows from a scheduled bot run? | Yes. The worker ran in its own new workspace, also `botOwner` Laurie, and reported `worker_done` `succeeded`. | Same run: dispatch `ctx_01484f1f2966` |
| Can the bot wait for the worker and read its result? | Yes, through the orchestration skill. | Same run |
| Where does the owner see a bot's workspaces? | Under the bot in the Bots part of the sidebar. They also show under their project once "Hide bot workspaces" (Workspace options > Filters, on by default) is off. Orca's docs: "Workers show up under the bot in the sidebar". | Dinesh's demo workspace `demo-dinesh`, seen by the owner; `stablyai/orca` docs and source (`hideBotCreatedWorkspaces`) |
| Can a workspace outlive its git worktree? | No, but emptying it with a sparse checkout keeps the entry. Not used: the owner chose to remove workspaces at run end and keep the record in git and Bot Metrics. | Prototype by hand, `proto-sparse` |

Orca's own docs and source (github.com/stablyai/orca) are the reference for every Orca behaviour this plan relies on. The documented way for a bot to start tracked workers is `orca orchestration worker-start --worktree new-child --repo <project>`: it nests the worker under the caller, and Orca wakes the caller when the worker reports. A parent workspace shows its children under an "N children" chip. A bot's own scheduled run always happens in its home folder, as a new chat; the visible work is in the workspaces it creates.

Still unknown, settled inside the PR that needs it:
- Whether a worker's own worker nests under that worker (`new-child` called from a worker).
- Workers do not inherit the bot's default model and effort (not documented, and `orca bot list` does not show the model). The factory passes them explicitly: the default is the model and effort of the station's row that started the run, which `setup-bots` also sets on the bot.

## The design

Today `factory start` makes a plain git worktree that Orca does not manage, and the bot does all the work inside its own chat. After this plan:

```
scheduled run of a station's bot (manager, in the bot's folder workspace)
 ├─ factory start            → an Orca workspace, owned by the bot, status in-progress
 ├─ the work, done by the bot or by up to 5 workers:
 │    factory worker-start   → a child Orca workspace with a worker agent and a brief naming its skills
 ├─ result command           → verdict, open-pr or ship, as today
 └─ run end (factory cleanup) → clean and pushed: removed through Orca, workers' workspaces too
                                unfinished: kept, for a person or the medic to look at
```

The factory keeps what Orca lacks: picking work, stages, the gate, verdicts, leases, the run log and the trackers. Orca does what it already does better: workspaces, ownership, the board, workers.

Defaults:
- **Worker agent, model and effort:** the bot's own Orca setting (`orca bot set --model/--effort`) is the default. The bot may pick a model of the same or lower capacity and any effort for a worker, and a worker may start its own workers, each a child workspace of the one that started it. Claude Code first.
- **Worker ceiling:** `FACTORY_MAX_WORKERS=5` per run, as a safety net against bugs. Below it, the bot decides.
- **Skills:** each bot's `SOUL.md` names the skills its role uses and the ones it must not use unattended; project-specific skills (cscheck for C#) go in the project's role notes. The manager names skills in each worker's brief.

## PRs, in landing order

| PR | Change | Depends on | Issue |
|---|---|---|---|
| 0 | Tests stop reading the install's own config | none | #9 |
| 1 | `factory start` creates a bot-owned Orca workspace | none | #12 |
| 2 | Run end removes the run's workspaces through Orca | 1 | #13 |
| 3 | `factory worker-start`: workers in child workspaces, ceiling, defaults | 1 | #14 |
| 4 | Skills in each bot's SOUL.md; pstack hook off for bot runs | none (3 for the worker-brief part) | #15 |

PR 0, 1 and 4 can start in parallel. PR 2 and 3 wait for 1.

### PR 0: tests independent of the install (#9)

- [ ] Depends on: nothing.
- [ ] Files: `engine/tests/factorytest.py`, `lines/dev/tests/linerig.py`, `engine/tests/test_tick.py`.
- [ ] Change: every test context loads a fixed test config, never `factory/config.sh`. The real-table test checks shape only (10 columns, known prechecks, cron parses), not upstream's rows.
- [ ] Result: `factory test` passes in an install with `FACTORY_BASE=factory-sandbox` and a trimmed `stations.tsv`.
- [ ] Verification, unit: the full suite in the sandbox install, 0 failures (today 18 failures, 3 errors). Live: none needed. Perf: none.

### PR 1: the run's workspace is an Orca workspace

- [ ] Depends on: nothing.
- [ ] Files: `engine/py/factory/workspace.py`, `engine/py/factory/orca.py`, a fake Orca in `engine/tests/`, `engine/tests/test_workspace.py`, `engine/RUN.md`.
- [ ] Change: `factory start` calls `orca worktree create --repo path:<main> --base-branch origin/<base> --name <station>-<time> --comment "<station> run"` in place of `git worktree add`, then prints `WORKTREE=` as today. Orca's error stops the run with a message; there is no git fallback, because the factory always runs under Orca.
- [ ] Result: every station run's workspace appears under its bot in the sidebar, and under the project when "Hide bot workspaces" is off.
- [ ] Verification, unit: start against the fake Orca prints the workspace path and passes the right arguments. Live: one scheduled build run on `factory-sandbox`; `orca worktree show` on its workspace has `botOwner` = Dinesh. Perf: `factory start` time before and after, on the same machine (Orca's create may be slower than `git worktree add`).

### PR 2: remove at run end, through Orca

- [ ] Depends on: PR 1.
- [ ] Files: `engine/py/factory/cleanup.py`, `engine/py/factory/orca.py`, `engine/RUN.md`, tests.
- [ ] Change: `factory cleanup <workspace>`, which every run already calls at its end, keeps its rule (only a clean, pushed workspace) and removes it with `orca worktree rm`, together with any worker workspaces under it. The 3-hour sweep of old worktrees at `factory start` stays as the safety net for runs that died before cleanup, now also through Orca.
- [ ] Result: while a run works, its workspaces are on the board, owned by the bot; when it ends cleanly, they are gone. Unfinished ones stay for a person or the medic.
- [ ] Verification, unit: a clean pushed workspace is removed through the fake Orca; a dirty one is kept. Live: the sandbox line (build, review, QA, ship) shows each run's workspace in the sidebar while it runs and none after. Perf: none.

### PR 3: workers

- [ ] Depends on: PR 1.
- [ ] Files: a new `engine/py/factory/workers.py`, `engine/py/factory/cli.py`, `engine/RUN.md`, `lines/dev/PLAYBOOK.md` (builder and reviewer sections), tests.
- [ ] Change: `factory worker-start <brief-file>` starts a worker through the documented `orca orchestration worker-start --worktree new-child --repo <project>` path, under the run's workspace. It passes `--model` and `--effort` explicitly, defaulting to the station row's model and effort; a lower-capacity model or another effort may be given, never a stronger model. A worker may call it too, which makes a grandchild workspace. It refuses past `FACTORY_MAX_WORKERS` live workers for this run, counted across all levels. RUN.md says when delegating helps and that each brief names the worker's skills.
- [ ] Result: a bot can split its work; every worker is a visible, bot-owned workspace under the run's workspace.
- [ ] Verification, unit: the ceiling refuses the 6th worker across levels; the defaults come from the bot; a stronger model is refused. Live: a build run on a sandbox issue big enough to split, where Dinesh starts two workers and opens one PR. Perf: token cost of that run against a single-agent run of the same issue, from the session logs.

### PR 4: skills

- [ ] Depends on: nothing; the worker-brief wording waits for PR 3.
- [ ] Files: `bots/*/SOUL.md`, `lines/dev/roles/*.md` (an example of project skills), `engine/py/factory/setup_bots.py` (writes `PSTACK_SESSION_HOOK=off` into each bot folder's `.claude/settings.json`), `docs/INSTALL.md`.
- [ ] Change: each SOUL gets a short skills section, using the map agreed with the owner: builder `/poteto-mode` for workers, `/tdd`, `/architect`; reviewer `code-review`, `/blast-radius`, `security-review`, cscheck on C#; and so on. It also lists what never runs unattended (`/arena`, `/swarm`, `/interrogate`, `code-review` max/ultra, questions to the owner).
- [ ] Result: bots use the right skills on purpose, and the pstack hook no longer steers bot runs.
- [ ] Verification, live: a review run on a sandbox PR shows a `Skill` call to `code-review` in its session log, and no poteto-mode mandate in its context. Perf: none.

## What stays unproven after this plan

- Agents other than Claude Code as workers (#10).
- Jira-linked workspaces (`orca reference add`), until phase 4.
- macOS and Linux (#11).
