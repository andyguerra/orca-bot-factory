---
name: job-model
description: The TLA+ model of who holds a job and when a run counts as dead (tools/dev/model/). Use before and after a change to leases, dispatch, claims, recovery, the pause, or the checks before a verdict or a PR (tick.py, lease.py, awake.py, workspace.start, orca.chat_idle_since, claim.py, recover.py, has_work.py, next_pr.py, has_review.py, joins.py, still_mine.py, verdict.py, open_pr.py), or when verify.sh says "FAIL job model".
---

# The job model

It checks that a dead run's job is picked up again, that two runs never work on one job, that a live run keeps its job, and that a job
gets one result per round. A break costs double work, or a job that nobody does until a person notices. The rules in plain words, and
what they cannot promise: `docs/design/who-holds-a-job.md`.

## Does my change touch it?

Each action in `tools/dev/model/Jobs.tla` names the function it stands for:

| Code | In the model |
|---|---|
| `engine/py/factory/tick.py`: `_tick`, `_release_leases`, `_dispatch` | `Begins`, `MayRelease`, `TickReadsLease`, `ModelLimited`, `TickReleases`, `TickAsks`, `TickWritesLease` |
| `engine/py/factory/lease.py`: `start`, `done`, `write` | `RunStarts`, `RunMarksLease`, `RunFinishes`, `RunReleases`, `WritesLease` |
| `engine/py/factory/awake.py`: `beat`, `back` | `PcSleeps` |
| `engine/py/factory/workspace.py`: `start` (only its lease) | `RunStarts` |
| `engine/py/factory/orca.py`: `chat_idle_since` | `Over` |
| `lines/dev/py/line/claim.py`: `claim`; `lane.py`: `building`, `ready`, `rework` | `Takeable`, `RunPicks`, `RunEndsClaim` |
| `lines/dev/py/line/next_pr.py`: `pick`, `_pick_in_run` | `Takeable`, `RunPicks` |
| `lines/dev/py/line/has_review.py`: `run`; `joins.py`: `History.just_picked` | `SendsToJoin` |
| `lines/dev/py/line/recover.py`: `gone`, `_recover`; `has_work.py`: `run` | `Gone`, `Recoverable`, `Recovers` |
| `lines/dev/py/line/verdict.py`: `verdict`; `still_mine.py`: `run` | `MayWrite`, `RunChecks`, `RunMovesStage`, `RunIsRefused` |
| `lines/dev/py/line/open_pr.py`: `open_pr` | `MayWrite` (build), `RunChecks`, `RunMovesStage` |

Last confirmed against the code at `f5a4352`. To see what changed there since:

```
git log --oneline f5a4352.. -- engine/py/factory/tick.py engine/py/factory/lease.py engine/py/factory/awake.py engine/py/factory/workspace.py engine/py/factory/orca.py lines/dev/py/line/claim.py lines/dev/py/line/lane.py lines/dev/py/line/next_pr.py lines/dev/py/line/has_review.py lines/dev/py/line/joins.py lines/dev/py/line/recover.py lines/dev/py/line/has_work.py lines/dev/py/line/verdict.py lines/dev/py/line/still_mine.py lines/dev/py/line/open_pr.py
```

Move that commit forward (both places) only after you have read each of those changes and the model describes them.

## Run it

```
python tools/dev/setup_tlc.py                      # once per clone: the pinned TLC. It needs Java 11 or newer
python tools/dev/model/check.py                    # all settings, about 35 seconds. verify.sh runs this
python tools/dev/model/check.py review-known-228   # one setting, with the steps TLC found
```

The check does not read the Python code, so a changed function fails nothing by itself. Make the same change in the model first, run it, and
then change the code.

- **The change puts a new rule into the code:** set it to "yes" in the table at the top of `Jobs.tla`. `check.py` stays as it is: its
  `new-` settings have the rule already, and its `known-` settings start from the rules before the fixes, so they keep showing the problem.
- **The change is a rule the model does not have:** add a name to `RULES`, use it with `On("...")` in the action, and give it a line in `WITHOUT` with
  the promise that breaks without it. If nothing breaks, the rule is not needed for these promises: say so in the pull request.
- **The change alters a step:** change that action, and keep to one action for one step of the code that nothing can interrupt.

## Read a result

- `X is broken` in a `new-` setting: the rules do not hold. Run that setting alone. Each state shows the step and only what it changed.
  Read it with the pstack `/statechart` skill, with the settings from `python tools/dev/model/check.py --cfg <folder>`.
- `X should be broken, but everything holds`: a rule was left out and nothing broke. Either the rule no longer does anything in the model, or
  another rule now covers it.
- `not through <step>`: the known problem still fails, but on another, shorter path.
- `TLC stopped without an answer`: a mistake in `Jobs.tla`. TLC's message follows.

**A real bug or a mistake in the model?** Go through the steps next to the functions in the table. It is a bug when the code can take each step,
in that order. It is a mistake in the model when one of them cannot happen: correct that action, and never the promise.

In `Jobs.tla`, start a list of `/\` or `\/` that goes on over several lines on a line of its own. TLC goes by columns, and after
`ELSE` or `==` on the same line the tabs of the next line do not line up.
