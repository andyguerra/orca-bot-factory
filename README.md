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

## Set it up

```sh
cp -R orca-bot-factory/factory /path/to/your-repo/factory   # then edit factory/config.sh
gh auth refresh -s project && factory/bin/setup-github.sh   # labels, board, digest issue
# create the nine bots in Orca and copy their souls from bots/
factory/bin/setup-bots.sh                                   # one scheduler, every 5 minutes
```

Needs macOS, Orca with Claude Code (Codex optional), `gh`, `jq` and a script that builds and tests
your project. **The step-by-step guide, including what to adapt from Puff to your project, is in
[docs/INSTALL.md](docs/INSTALL.md).**

## Companion: Bot Metrics

A bot team spends a lot of tokens. **[Bot Metrics](https://github.com/ngoclinh93qt/orca-bot-metrics)**
is the Orca plugin made alongside this factory. It shows what each bot and station costs, where those
tokens go, a live canvas of the pipeline, and a ranked list of what to change. The factory's run log
feeds it, so it needs no setup.

```sh
orca plugin install ngoclinh93qt/orca-bot-metrics      # then again with --approve <fingerprint>
```

<a href="https://github.com/ngoclinh93qt/orca-bot-metrics"><img src="docs/images/bot-metrics.jpg" alt="Bot Metrics" width="100%"></a>
