# 0002 · Settings come in three layers

Accepted 2026-12-24 · Richard (Architect) · issue #252, built in #264 to #271

## Context

One file, `factory/config.sh`, held the program's defaults, the project's rules and the owner's wishes, and what it lacked
came from the environment without anyone seeing it. The owner had no place of their own that an update can't overwrite,
and every command reads the file from the checkout it runs in, so a pull request is judged by its own copy.

## Decision

Three layers, one loader (`engine/py/factory/config.py`), one command that shows the result (`factory settings`). The last
layer that names a value wins, for that value only. The format stays `KEY="value"` and the names stay the same.

| Layer | Where | Who changes it |
|---|---|---|
| Program | `factory/defaults/`: `config.sh`, `stations.tsv`, `roles/`. Always replaced by `install.sh` | a pull request in this repo |
| Project | `.factory/` on the main branch: `config.sh`, `project.env`, `roles/`. Until a project has moved, the old files in `factory/` | a pull request in the project |
| PC | `~/.orca-bot-factory/projects/<name>/`: `path`, `config.sh`, `stations.tsv`, `roles/` | the owner |

- **The program's `config.sh` is the list of all settings,** each with its default, its home (address, project, pc or
  program) and its kind. The code holds no second default. A name that is not in the list is unknown: `factory settings`
  shows it and nothing uses it. The home is where a setting is normally set: a project may name a PC setting as its
  standard, and the PC may replace any project setting that is not marked `[not on the pc]`.
- **`[not on the pc]` marks a rule about how a pull request is judged** (#386): the round limit and the protected files. It
  belongs to the project, in one place that everybody can see. In the PC's file it is ignored and reported. A new setting gets
  the mark when a looser value would let a pull request go on without the owner's or the Navigator's decision. The mark is a
  second bracket, because a loader from before it stops on a first bracket it doesn't know.
- **An address has no default.** Without one the project is "not set up on this PC" and nothing starts.
- **A broken file stops everything:** a line that can't be read, a value of the wrong kind, a `$NAME` that nothing sets, or
  two entries for one checkout. A time zone this PC can't load counts too. It is checked by the setting's name, not as a kind
  in the list, because an engine from before that kind would refuse the main branch's whole list. No command then uses any layer. The tick starts nothing and alarms once per reason, until
  the settings can be read again.
- **`lease`, `log-run`, `log-error`, `pause` and `resume` read no setting,** so a run that is going can finish.
- **`path` names the project,** not the folder's name: a command compares it with the main checkout that all worktrees share.
  Another project's broken entry has no effect. A submodule or a bare repository is refused, because nobody has checked it.
- **The environment is no layer.** What a caller passes to one process (`FACTORY_HOME`, `FACTORY_STATIONS`, `TICK_NOW` and
  the like) is read straight from the environment and never through the settings.
- **The station table has no project layer** (#266). The PC's table lists the stations that run. In name, grace, precheck,
  section and task a cell may be `=`, which takes the program's value. Bot, models, effort and hours are always written out,
  because an update must not change them. A `=` row whose key the program no longer has starts nothing and is alarmed once;
  the other stations go on. Without a table on the PC, `factory/stations.tsv` in the checkout is used, which only a project
  with the old files has.
- **Scripts read `factory settings --shell`** instead of sourcing the file. It prints nothing when anything is broken.
  `lib.sh` keeps the output in a variable before `eval`, because bash goes on after a failed `eval "$(...)"`.
- **Only on the PC:** the addresses, `FACTORY_TZ` and `FACTORY_SCHEDULER`. In `.factory/` they are ignored and reported,
  because they are needed before the project's file may be read. An address the PC's entry lacks is read from
  `factory/config.sh` in the main checkout, never from the workspace's copy.
- **The project's rules come from `origin/<base>`,** and so does the program's `config.sh`, so that a pull request can't loosen
  the rules it is judged by. Only a setting main's list lacks comes from the checkout. `gate`, `open-pr`, `verdict` and `ship`
  fetch first and stop when they can't. The tick fetches just before the first start of a tick, and also when the settings
  are broken, or a repair merged on GitHub would never reach the PC. Everything else reads what the last fetch brought.
- **Before an install is committed,** when main has nothing of the factory, `.factory/` in the main checkout counts (or the old
  files there), so that a new project can be set up. A git error is not that case: the command stops.
- **The gate refuses a branch whose own list or project files are broken,** because after the merge no command would run, a
  repair's gate included. In `.factory/` it also refuses a name that is not a setting and a line that would not count there (#397),
  because nobody is told when such a line is merged; the other commands skip it and go on.
- **Role notes are printed one after the other** (#267), in the order of the layers, each under a heading that says where it
  comes from. The program's and the project's are read from `origin/<base>`. Until `.factory/` is there, `factory/roles/` takes
  the place of both, and the PC's notes still count. A project with neither has no notes of its own. `factory start` prints the combined settings instead of `config.sh`.

- **`factory settings init` writes the PC's entry** (#268): always every address, and the whole station table, with `=` where a cell is
  the program's. It never changes an entry that is there. For a project with the old files it writes only what the loader reads
  back as the same values and stations, both before and after the project's pull request. It writes `path` last: no command sees an entry without it.
- **`install.sh` writes no settings into `factory/`.** It never touches the old files either, so a project moves when its owner decides.

## Rejected

- PC settings in the project's git folder: a fresh clone would lose the owner's hours and models.
- PC settings for all projects now: with one project they are only one more place to look. They come with the second one.
- The whole station table without `=`: every change to a command in the program would have to be copied by hand.
- `=` for hours and models too: a program update would change the owner's hours without a word.
- Fetching in every command: half a second each time, and commands that only look would fail without a network.
- TOML or JSON: every file, script and test would change for no gain in this step.

## Consequences

- `engine/tests/test_config.py` fails when the code or a script asks for a name that is not in the list, or reads a setting
  from the environment.
- Every test sets `FACTORY_HOME`, so that none reads the owner's files (`factory test`, `TempRepo`, and each shell test).
- `FACTORY_SCHEDULER=stations factory setup-bots` no longer works: change the setting, then run `setup-bots`.
- `pause` and `resume` no longer refuse in `stations` mode (0001), because they would have to read the scheduler setting.
- An edit of the project's files counts once it is on the main branch, not before. What should count at once goes in the PC's file,
  unless it is marked `[not on the pc]`.
- A pull request that changes the program's code is still judged by its own code (step 2 of #245).
