# Bot run log standard

`runs.jsonl` follows the **bot run log standard, version 1**. The standard lives in the Bot Metrics
repo: [spec/bot-run-log](https://github.com/ngoclinh93qt/orca-bot-metrics/tree/main/spec/bot-run-log)
(what each field and word means, the rules for readers, how it may change).

- `bot-run-log-v1.schema.json` here is a copy of that repo's `spec/bot-run-log/v1.schema.json`.
  Change the standard there first, then copy it here.
- `log_run` in `bin/lib.sh` writes the lines; `run_words` turns this factory's station and result
  names into the shared `role`, `outcome` and `place`. Its table names the dev line's stations; a line
  with other names redefines `run_words` in its `bin/lib-line.sh`. A new station or result goes into
  `run_words` and into the table in `tests/runlog-test.sh` (Bot Metrics' `src/runlog.test.ts`
  keeps the same table for lines written before the standard).
- Check a log: `node <bot-metrics>/spec/bot-run-log/check.mjs .git/factory/runs.jsonl`.
