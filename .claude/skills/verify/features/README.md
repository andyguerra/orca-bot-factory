# Factory verification map

Every `factory` command and station step, and how to check it. `verify.sh <step>` means the tool runs it for real or over the fake GitHub; `tests` means only `factory test` (the gate) covers it, with a by-hand check where one is safe. Feature files: [install](install.md), [workspace](workspace.md), [station](station.md), [orca-item](orca-item.md), [notify](notify.md).

## Baseline

- Run from a checkout of this repo, in Git Bash, with Orca running. Every check starts from `verify.sh install` in the same run.
- Never point any of it at the owner's real repos, `FACTORY_MAIN_CHECKOUT` or GitHub: the scratch install names `factory-verify/no-such-repo` and every token is a dummy.

## Commands

| Command | Check |
|---|---|
| `start` | `verify.sh install start`: a real Orca workspace and the brief |
| `cleanup` | `verify.sh install start cleanup`: gone from disk and Orca |
| `config-set` | `verify.sh install` sets four keys and reads one back |
| `stations check` | `verify.sh install` on the shipped `stations.tsv` |
| `has-work`, `claim`, `next-pr`, `still-mine`, `stage` | `verify.sh install station`, over the fake GitHub |
| `notify` | `verify.sh install notify`: watch for the toast |
| `label`, `escalate`, `verdict`, `ship`, `open-pr`, `gate` | tests (`lines/dev/tests/`); they write to GitHub or push, so no real run |
| `has-improve`, `improver-mark`, `has-liaison`, `liaison-feed`, `liaison-post`, `digest`, `has-medic`, `has-qa-batch` | tests; by hand on the scratch install, the ones that read GitHub (`has-liaison`, `has-improve`, `has-qa-batch`) fail with HTTP 401: the dummy token, never the owner's. `has-medic` reads only local state and exits 1 there |
| `lease start/done`, `log-run`, `limited`, `lane`, `mouse` | tests; by hand on the scratch install: `factory lease start verify:1`, then `lease done verify:1` (state lives in `scratch/.git/factory/`) |
| `tick`, `setup-bots`, `status`, `pause`, `resume` | tests; never `tick`, `setup-bots`, `pause` or `resume` by hand against real Orca: they create, edit or pause the owner's automations (`status` only reads them) |
| `test` | the gate (`tools/dev/verify.sh`) |

## Station steps

| Station | Steps (PLAYBOOK) | Checked by |
|---|---|---|
| builder | start → claim → gate → open-pr → cleanup → lease done | start, claim, cleanup: `verify.sh`; gate, open-pr: tests |
| reviewer, qa | start → next-pr → still-mine → verdict → cleanup | next-pr, still-mine: `verify.sh station`; verdict: tests |
| shipper | ship | tests |
| medic, improver, jared | their `has-*` precheck, then their own commands | tests |
| scheduler (Nhịp) | tick → lane → the station's automation | tests |
