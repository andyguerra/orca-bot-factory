# Bot run log standard

`runs.jsonl` follows the **bot run log standard, version 1**. The standard lives in the Bot Metrics
repo: [spec/bot-run-log](https://github.com/ngoclinh93qt/orca-bot-metrics/tree/main/spec/bot-run-log)
(what each field and word means, the rules for readers, how it may change).

- `bot-run-log-v1.schema.json` here is a copy of that repo's `spec/bot-run-log/v1.schema.json`.
  Change the standard there first, then copy it here.
- `factory log-run` writes the lines (shell scripts call it through `log_run` in `bin/lib.sh`).
  `words` in `py/factory/runlog.py` turns this factory's station and result names into the shared `role`,
  `outcome` and `place`. A new station or result goes into that table and into `tests/test_runlog.py`
  (Bot Metrics' `src/runlog.test.ts` keeps the same table for lines written before the standard).
- Check a log: `node <bot-metrics>/spec/bot-run-log/check.mjs .git/factory/runs.jsonl`.

# factory status

`factory-status-v1.schema.json` is what `factory status --json` prints, the Bot Factory panel's only way to read engine
state (`docs/adr/0001-plugin-engine-contract.md`). Additive changes keep `"schema": 1`; a breaking change makes it 2.
`tests/test_cli.py` checks the output against it.
