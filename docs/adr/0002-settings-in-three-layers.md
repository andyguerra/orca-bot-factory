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
| Program | `factory/defaults/`, always replaced by `install.sh` | a pull request in this repo |
| Project | `.factory/` on the main branch; until a project has moved, `factory/config.sh` and `factory/project.env` | a pull request in the project |
| PC | `~/.orca-bot-factory/projects/<name>/`: `path`, `config.sh` | the owner |

- **The program's `config.sh` is the list of all settings,** each with its default, its home (address, project, pc or
  program) and its kind. The code holds no second default. A name that is not in the list is unknown: `factory settings`
  shows it and nothing uses it.
- **An address has no default.** Without one the project is "not set up on this PC" and nothing starts.
- **A broken file stops everything:** a line that can't be read, a value of the wrong kind, a `$NAME` that nothing sets, or
  two entries for one checkout. No command then uses any layer. The tick starts nothing and alarms once per reason, until
  the settings can be read again.
- **`lease`, `log-run`, `log-error`, `pause` and `resume` read no setting,** so a run that is going can finish.
- **`path` names the project,** not the folder's name: a command compares it with the main checkout that all worktrees share.
  Another project's broken entry has no effect. A submodule or a bare repository is refused, because nobody has checked it.
- **The environment is no layer.** What a caller passes to one process (`FACTORY_HOME`, `FACTORY_STATIONS`, `TICK_NOW` and
  the like) is read straight from the environment and never through the settings.
- **Scripts read `factory settings --shell`** instead of sourcing the file. It prints nothing when anything is broken.
  `lib.sh` keeps the output in a variable before `eval`, because bash goes on after a failed `eval "$(...)"`.

## Rejected

- PC settings in the project's git folder: a fresh clone would lose the owner's hours and models.
- PC settings for all projects now: with one project they are only one more place to look. They come with the second one.
- TOML or JSON: every file, script and test would change for no gain in this step.

## Consequences

- `engine/tests/test_config.py` fails when the code or a script asks for a name that is not in the list, or reads a setting
  from the environment.
- Every test sets `FACTORY_HOME`, so that none reads the owner's files (`factory test`, `TempRepo`, and each shell test).
- `FACTORY_SCHEDULER=stations factory setup-bots` no longer works: change the setting, then run `setup-bots`.
- `pause` and `resume` no longer refuse in `stations` mode (0001), because they would have to read the scheduler setting.
- Until #265 the project layer still comes from the checkout, so a pull request can still change its own rules.
