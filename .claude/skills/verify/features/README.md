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
| `settings init` | `verify.sh install`, for a new project; tests for one with the old files. Never by hand without `FACTORY_HOME` set: it writes the owner's folder |
| `settings`, `settings check` | tests; by hand on the scratch install: `factory settings` shows each value and where it comes from |
| `stations check` | `verify.sh install` on the table it wrote |
| `has-work`, `claim`, `next-pr`, `still-mine`, `stage` | `verify.sh install station`, over the fake GitHub |
| `notify` | `verify.sh install notify`: watch for the toast |
| `has-review`, `cannot-join` | tests (`test_joins.py`, real git conflicts over the fake GitHub); never by hand against the real repo: they move PRs |
| `label`, `escalate`, `verdict`, `ship`, `open-pr`, `gate`, `push`, `post`, `propose` | tests (`lines/dev/tests/`); they write to GitHub or push, so no real run |
| `setup-gitleaks` | tests; a real run downloads the pinned gitleaks into the state folder |
| `has-improve`, `has-orca-news`, `improver-mark`, `has-liaison`, `liaison-feed`, `liaison-post`, `digest`, `has-medic`, `has-qa-batch` | tests; by hand on the scratch install, the ones that read GitHub (`has-liaison`, `has-improve`, `has-qa-batch`) fail with HTTP 401: the dummy token, never the owner's. `has-orca-news` exits 0 there with no output; `has-medic` reads only local state and exits 1 there |
| `lease start/done`, `log-error`, `log-run`, `limited`, `lane`, `mouse` | tests; by hand on the scratch install: `factory lease start verify:1`, then `lease done verify:1` (state lives in `scratch/.git/factory/`) |
| `tick`, `setup-bots`, `status`, `pause`, `resume` | tests; never `tick`, `setup-bots`, `pause` or `resume` by hand against real Orca: they create, edit or pause the owner's automations (`status` only reads them) |
| `run-script`, `raise-owed` | tests; by hand on the scratch install: `factory run-script verify:1 1 has-medic` runs nothing without its lease (exit 1), `raise-owed` prints nothing when no flag is owed |
| `bot-metrics` | tests, with a made-up plugin; by hand: `factory bot-metrics` with Bot Metrics installed prints the total its panel shows for 7 days, and no window opens |
| `changed-tests` | tests; by hand from a checkout whose `factory/` has it: `factory changed-tests <sha>` only reads git; compare with `git diff --numstat origin/main...<sha>` |
| `where` | tests; by hand on the scratch install: `factory where 1` only reads, and prints the stage and change as unknown (HTTP 401: the dummy token) |
| `squeeze` | tests, with a fake in place of Haiku; by hand on the scratch install: `factory squeeze "which tests failed" -- factory/bin/factory test` makes one real Haiku call |
| `test` | the gate (`tools/dev/verify.sh`) |

## Station steps

Every station (`stations.tsv`) but the script ones starts with `factory start` and ends with `factory cleanup` and `lease done`; `start` and `cleanup` are checked by `verify.sh`. Between them:

| Station (stations.tsv) | Precheck | Commands it runs | Checked by |
|---|---|---|---|
| build-opus | has-work | has-work → claim → gate → open-pr (escalate) | has-work, claim: `verify.sh station`; the rest: tests |
| build-sonnet | has-work | has-work → claim → gate → open-pr (escalate) | has-work, claim: `verify.sh station`; the rest: tests |
| review | has-review | has-review → next-pr → still-mine → changed-tests → verdict | next-pr, still-mine: `verify.sh station`; has-review, changed-tests, verdict: tests |
| qa | next-pr | next-pr → still-mine → verdict (mouse) | next-pr, still-mine: `verify.sh station`; verdict, mouse: tests |
| qa-batch | has-qa-batch | has-qa-batch → verdict | tests |
| ship | next-pr | ship, started by the tick with no run around it (`script:-`) | tests |
| digest | - | digest, started by the tick (`script:-`) | tests (`digest-test.sh`) |
| release | - | `factory/bin/release.sh` | tests (`release-test.sh`) |
| medic | has-medic | has-medic → ship | tests |
| improve | has-improve | has-improve → improver-mark | tests |
| improve-week | has-orca-news | has-orca-news → improver-mark | tests |
| liaison | has-liaison | has-liaison → liaison-feed → liaison-post | tests |
| liaison-week | - | liaison-feed → liaison-post | tests |
| security, compass, health | - | none between start and cleanup (they read the code and file issues; compass also changes the list of small findings) | `verify.sh start cleanup` |
| the scheduler (Nhịp) | | tick → lane → the station's precheck | tests |

The station list and the Precheck column (the precheck's command, not its arguments) are checked against `stations.tsv` by `tools/dev/test_verify_map.py` (run by `tools/dev/verify.sh`): a station added, removed or given another precheck command there must change here.
