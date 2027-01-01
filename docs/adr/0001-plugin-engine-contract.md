# 0001 · The plugin talks to the engine only through the `factory` CLI

Accepted 2026-12-14 · Richard (Architect) · issue #29, PR #72

## Context

The Bot Factory panel (`plugin/`) first read and wrote engine state itself: `<state>/nhip/paused` and `nhip/last`, the
scheduler's automation name, the station table's columns and the rule that checks them. Those copies had already
drifted from the engine: the panel named the automation after the repository folder, the engine after
`FACTORY_MAIN_CHECKOUT`, so a moved clone showed "not created" while the old automation still dispatched.

## Decision

The plugin never opens a file under `<state>/` and never re-derives an engine rule. It asks the installed engine:

- `factory status --json`: line, scheduler mode, the automations `setup-bots` keeps in place that exist (null when Orca
  does not answer or the install is fresh), pause, last tick, stations. Schema: `engine/spec/factory-status-v1.schema.json`.
- `factory pause` / `factory resume`: the only writers of `nhip/paused` besides a person. The panel hides
  Pause in `stations` mode, where the file has no effect.
- `factory settings --json`: which file each of the panel's two tabs opens and saves (`files.pc`, `files.stations`), and what is
  broken. It prints this with exit 1 when the settings are broken, so that the panel can open the file for repair (#269).
- `factory settings check <file>`, `factory stations check <file>`: the panel saves `config.sh` and `stations.tsv` only after it passes.
  `settings check` takes a file in a project's folder on the PC as the PC's file, so the panel puts its trial copy there.

Allowed direct reads, for install detection only: whether `factory/bin/` exists, `factory/.factory-version`, and
`FACTORY_LINE` in `config.sh` for a factory not installed by Bot Factory. Without an entry on the PC (`files.pc` is null) the
config tab opens `factory/config.sh`, when `files.project` does not name `.factory/`.

For Go live the panel also looks which project files are in the folder and asks git whether the main branch has them: `factory/`,
`config.sh`, `project.env` and `roles/*.md` in `.factory/`, the issue template and `tools/dev/verify.sh`. It reads none of them (#269).

Version skew: an engine older than the panel answers a command it lacks with exit 2 and its general usage; the panel
then says "factory/ is older than this panel" and how to update it. A `schema` other than 1 means "update the plugin".
Additive changes keep schema 1; a breaking change makes it 2.

`"execution": "trusted-worker"` is bounded: the worker runs `install.sh` from its own checkout, `factory <fixed command>`
and `setup-github.sh` from the chosen repository, `git` and `orca`, as argument lists. On Windows a `.cmd` call goes
through cmd.exe as one line, so `launch()` refuses any word holding `%`, `"` or `^`.

The engine writes no bytecode (`run.py` sets `sys.dont_write_bytecode`), and `install.sh` clears what an older engine
left anywhere in `factory/`, so a repository that does not ignore `__pycache__/` can still go live.

## Rejected

- Keep direct file access, document the paths, pin them with a test: two copies of every rule; a test pins paths, not meaning.
- Reads direct, writes through the CLI: the defects found were in the reads and derived rules.
- The plugin imports engine Python modules: couples TypeScript to internal Python APIs instead of a stated command surface.
- `install.sh` writes `factory/.gitignore`: hides the bytecode instead of not writing it, and adds a file every repo must keep.

## Consequences

- Enforced by a test in `plugin/core.test.ts` that fails if a shipped plugin file names `nhip`, `Nhịp` or `git-common-dir`.
- `overview.get` runs `factory status` alongside its git calls, so it costs one engine start, not more.
- Apply souls never loses text: every replaced `SOUL.md` stays in a backup of its own (`SOUL.orig.md`, `SOUL.orig-2.md`, ...).
