<p align="center"><img src="docs/images/hero.jpg" alt="Orca Bot Factory" width="100%"></p>

# Orca Bot Factory

A bot team that builds a real product on its own: a pipeline of [Orca](https://orca.dev) bots that picks up GitHub issues, builds them, reviews, tests, and ships, with the owner only deciding design and architecture.

It runs a small macOS desktop-companion app (Puff). It is published as a working example, not a framework: paths, labels and stations fit that project, so read it and adapt it.

## Watch it run

The [Bot Metrics](https://github.com/ngoclinh93qt/orca-bot-metrics) plugin draws the factory live: each stage with its issues and PRs, the moves the run log shows (sent back in orange, waiting on a person in red), each bot at the stage it is working in, and every run on a timeline you can scrub back through.

<img src="docs/images/canvas.jpg" alt="Bot canvas of the factory building Puff" width="100%">

## What is here

- `factory/PLAYBOOK.md`: the process. Stages (`idea → design → arch → ready → building → review → qa → approved → merged`), one section per station.
- `factory/RUN.md`: what a bot does in one scheduled run.
- `factory/stations.tsv` + `factory/bin/tick.sh`: "Nhịp", one Orca automation every 5 minutes that dispatches each station from the table, with leases, model fallback when a model hits its limit, and no model tokens spent when there is no work.
- `factory/bin/`: the bookkeeping scripts. Scripts keep the books (labels, verdicts, gate status, merge), agents do the thinking.
- `factory/roles/`: short notes per role; `factory/tests/`: tests for the scripts (`bash factory/tests/<name>-test.sh`).
- `factory/CHANGELOG.md` and `factory/changelog/`: why each rule exists, with the run or report that led to it.
- `bots/<name>/SOUL.md`: who each bot is and how it works (Monica navigator, Dinesh builder, Gilfoyle reviewer and security, Big Head QA, Laurie shipper, Richard architect, Erlich and Gavin design, Jared liaison).

## Use it

1. Copy `factory/` into your repo and set `factory/config.sh` (`FACTORY_REPO`, `FACTORY_OWNER`, `FACTORY_MAIN_CHECKOUT`).
2. `factory/bin/setup-github.sh` creates the labels.
3. Create the bots in Orca with the souls in `bots/`, then `factory/bin/setup-bots.sh` creates the scheduler automation.

Needs macOS (`lockf`), `gh`, `jq` and the Orca CLI.
