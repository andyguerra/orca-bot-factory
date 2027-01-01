# Where each log lives, and its clock

`factory where <item>` reads the run log, git, GitHub and the runs' Orca chats for one item and prints local time with the
UTC time beside it. Read a log by hand only for what it does not show. `<state>` is `<git common dir>/factory/`, shared by every worktree of the repo
(`git rev-parse --git-common-dir`); on this install that is `D:/SPT/orca-bot-factory/.git/factory/`.

The review queue remembers its joins in the run log only (`lines/dev/py/line/joins.py`, #366): `stage pr#<n> rework:join` (sent to be joined; the note starts with
the PR's HEAD), `review pr#<n> picked` (a review run took it), `reviewer - joins-wait` (no review in this slot, for the joins to come back) and
`reviewer join-unknown` (a conflict, `main` or its checks could not be read: reviewed as usual). `<state>/review-queue.lock` is held while a PR is picked or moved.

The empty `runs.jsonl.lock`, `errors.log.lock` and `error.log.lock` beside three of these logs are what writers lock while they append (#19).
The empty `<state>/gate-<workspace>.lock` is what a gate, or `factory escalate`, holds while it runs there; its modified time is when the last one started (#196, #323). `factory cleanup` holds it while it deletes that workspace (#138).
`<state>/ship.lock` is what `factory ship` holds while it runs, and `<repo>-wt/factory-ship/<pr>-<time>/`, beside the main checkout, the folder its gate runs in, removed after the gate or by the next ship (#243).

Ship's results in the run log (station `shipper`): `merged`, `carried`, `waiting` and `skipped:unreadable` (the PR
stays at `approved`, the note says why; unreadable: GitHub did not give its details or what it closes, #194) and
`blocked:<why>`. Those of the test with the newest `main`: `blocked:merge` (a conflict, or GitHub refused for 10 minutes), `blocked:gate-not-green`,
`blocked:gate-timeout`, `blocked:check-failed` and `blocked:check-stuck` (a check that GitHub requires).
`blocked:wrong-base`: the PR goes into another branch than `FACTORY_BASE` (#387). After `merge`, `gate-not-green`, `check-failed` and `wrong-base`
the PR stays at `approved` and the note says why; the 6th in a row is `stuck:navigator` (`stuck` when that bot could not be told).

| What | Where | Clock |
|---|---|---|
| Run log: claims, gates, verdicts, stage moves, dispatches | `<state>/runs.jsonl`, one JSON line per event (`engine/spec/bot-run-log-v1.schema.json`); `ws` names the run's worktree, `session` its Orca chat (lines before #76 have none) | UTC, `2026-12-14T14:24:19Z` |
| Errors the Medic reads | `<state>/logs/errors.log` | UTC, `2026-12-14T15:09:31Z` at the line's start |
| Gate output | `<state>/logs/gate-<sha12>.log`, and `gate-<sha12>-2.log` and so on for more runs on the commit; a scan by `factory escalate` also takes a number there, and a refused one shows in `factory where` as the gate's result on that commit; a failure is also kept as `<that name>-fail-<time>.log` | UTC in the failure file's name, `20261214T142419Z` |
| Scheduler (Nhịp) | `<state>/nhip/last` and `<station>.slot`: epoch seconds; `<station>.lease`: JSON, its fields in `engine/py/factory/lease.py`; `chats.jsonl`: the lease each chat's run started with, one JSON line per start; `error.log`: tick errors | UTC: epoch, `2026-12-14T15:09:31Z` in `error.log` |
| An outage of GitHub access: since when, checks failed, day of the last desktop alert, whether its Needs you flag is up | `<state>/nhip/outage`, there only while it lasts (`engine/py/factory/access.py`); the run log keeps `blocked:remote` or `blocked:auth` and `access-back`, station `nhip`, ref `github` | epoch seconds (UTC); the day is in `FACTORY_TZ` |
| What a script station's command printed (ship, digest: no chat, no model) | `<state>/nhip/<station>.log`, every run appended after a `--- <time> factory <command>` line; a failure is also a `failed` line of station `nhip` in the run log. Ship prints one `PR=<n>` line per PR (`MERGED`, `BLOCKED`, `WAITING`, `SKIPPED` or `LEFT`, with why), the `GATE=` lines of each gate it ran, and last a `ship:` line for what was not a PR's fault | UTC, `2026-12-24T12:25:00Z` on that line |
| Long outputs `factory squeeze` shortened, in full, deleted after `KEEP_DAYS` | `<state>/squeeze/<time>-<pid>.txt` (`engine/py/factory/squeeze.py`) | UTC in the file's name, `20261227T142419Z` |
| Needs you flags no bot's chat has raised yet | `<state>/owed-flags/*.json` (`engine/py/factory/owed.py`) | epoch seconds (UTC) |
| Issue and PR labels, comments, checks | GitHub (`gh issue view -R <repo>`, `gh pr view`) | UTC |
| A run's Orca chat (ship and digest have none) | `orca agent show orca_session_id:<id> --json` (state, title, last reply, `updatedAt`), `orca agent read <id>` | epoch milliseconds (UTC) |
| A dispatch's automation run | `orca automations runs --id <automation id> --json` (`chatSessionId`); the one-off automation is gone soon after its run | epoch milliseconds (UTC) |
| Orca's own trace | `%APPDATA%\orca\logs\main.trace.ndjson`, one span per line | `startTimeUnixNano`, epoch nanoseconds (UTC) |
| A bot's transcripts | `~/.claude/projects/C--Users-<user>--orca-bots-<bot>/*.jsonl` | UTC, `2026-12-15T11:02:17.123Z` |
| Orca's window, chat titles | the run's chat title, as `15/12 12:00` | local time (`FACTORY_TZ` for titles the scheduler writes) |
| Worktree names | `bot-<station>-<YYYYMMDDTHHMMSS>` | local time of the computer that made it |
