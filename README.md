<p align="center"><img src="docs/images/hero.jpg" alt="Orca Bot Factory" width="100%"></p>

# Orca Bot Factory

A bot team that builds a real product on its own: a pipeline of [Orca](https://orca.dev) bots that picks up GitHub issues, builds them, reviews, tests, and ships, with the owner only deciding design and architecture.

The scripts are general. A project fills in `tools/dev/verify.sh`, the settings in `factory/config.sh` (`FACTORY_RUN_APP`, `FACTORY_RELEASE`) and its role notes in `factory/roles/` ([INSTALL.md](docs/INSTALL.md) step 6).

## Watch it run

The [Bot Metrics](https://github.com/ngoclinh93qt/orca-bot-metrics) plugin draws the factory live: each stage with its issues and PRs, the moves the run log shows (sent back in orange, waiting on a person in red), each bot at the stage it is working in, and every run on a timeline you can scrub back through.

<img src="docs/images/canvas.jpg" alt="Bot canvas of the factory building Puff" width="100%">

## What is here

The repo has an **engine** shared by every line of work, and **lines**, each a process for one kind of work.
`install.sh` puts one engine and one line into your repository as `factory/`.

- `engine/`: "Nhịp" (`factory tick`), one Orca automation every 5 minutes that dispatches each station from
  `stations.tsv`, with leases, model fallback when a model hits its limit, and no model tokens spent when there
  is no work. Also `factory start`, which makes a run's worktree and prints only what a station needs to read, the cleanup
  of finished worktrees, the run log, and stage labels. `engine/RUN.md` is what a bot does in one scheduled run.
- `lines/dev/`: the software line. Stages `idea → design → arch → ready → building → review → qa → approved →
  merged`, its `PLAYBOOK.md` (one section per station), `stations.tsv`, `config.sh`, role notes, and the
  bookkeeping scripts (claim, gate, verdict, ship...). Scripts keep the books, agents do the thinking.
  `CHANGELOG.md` and `changelog/` say why each rule exists. A marketing line is planned.
- `bots/<name>/SOUL.md`: who each bot is (Monica navigator, Dinesh builder, Gilfoyle reviewer and security,
  Big Head QA, Laurie shipper, Richard architect, Erlich and Gavin design, Jared liaison).
- `skill/orca-bot-factory/`: a skill that lets your agent install, run and fix the factory, or start a new line.
- `install.sh` and `test.sh`: install a line into a repo; run every test of every line.

## Set it up

```sh
git clone https://github.com/ngoclinh93qt/orca-bot-factory ~/orca-bot-factory
~/orca-bot-factory/install.sh --line dev /path/to/your-repo   # then edit factory/config.sh and stations.tsv
cd /path/to/your-repo
gh auth refresh -s project && factory/bin/setup-github.sh      # labels, board, digest issue
# create the nine bots in Orca and copy their souls from bots/
factory/bin/factory setup-bots                                 # one scheduler, every 5 minutes
```

Run `install.sh` again to update: scripts and tests are replaced, your `config.sh`, playbook and stations are
kept (`--force` replaces everything except `config.sh`).

Needs macOS (or Windows, see [docs/INSTALL.md](docs/INSTALL.md)), Orca with Claude Code (Codex optional), `gh`, `jq` and a script that builds and tests
your project. **The step-by-step guide, including what each project fills in, is in
[docs/INSTALL.md](docs/INSTALL.md).** To let your agent do it, copy `skill/orca-bot-factory` into its skills
folder (for Claude Code, `~/.claude/skills/`).

## Companion: Bot Metrics

A bot team spends a lot of tokens. **[Bot Metrics](https://github.com/ngoclinh93qt/orca-bot-metrics)**
is the Orca plugin made alongside this factory. It shows what each bot and station costs, where those
tokens go, a live canvas of the pipeline, and a ranked list of what to change. The factory's run log
feeds it, so it needs no setup.

```sh
orca plugin install ngoclinh93qt/orca-bot-metrics      # then again with --approve <fingerprint>
```

<a href="https://github.com/ngoclinh93qt/orca-bot-metrics"><img src="docs/images/bot-metrics.jpg" alt="Bot Metrics" width="100%"></a>

## License

MIT. See [LICENSE](LICENSE).
