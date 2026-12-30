# Product Factory

The product development pipeline for this project, running on this machine with the **Orca Bots** team shared by every project, plus Claude, Codex and GitHub.

- **The bot team:** 9 bots in `~/.orca/bots/` (Monica, Richard, Gavin, Erlich, Dinesh, Gilfoyle, Big Head, Laurie, Jared). A bot's SOUL.md describes only its role; the role table is in [PLAYBOOK.md](PLAYBOOK.md) §The bot team.
- **Specific to this project:** the process in [PLAYBOOK.md](PLAYBOOK.md), the configuration in [config.sh](config.sh), notes for each role in [roles/](roles/).
- **What the owner does:** discusses ideas with Monica in Orca, sets direction and goals, and answers the rare batched question. The team closes design and architecture itself. Read the digest in the pinned issue. Feedback: the `factory:feedback` label, or tell Monica.
- **Schedule:** one automation, "<project> · Nhịp" (`orca automations list`), dispatching the rows of [stations.tsv](stations.tsv). Recreate it with `factory/bin/factory setup-bots`.
- **Board:** the GitHub Project "<project> · Product Factory", grouped by the **Stage** field.
- **Gate:** `factory/bin/factory gate` scans the branch for secrets (the lines its commits add to files, the names of the files and folders they add, and each commit's own message and headers) with the pinned gitleaks, runs the base branch's `tools/dev/verify.sh` on the branch's files on this machine and writes the commit status `factory/checks` (no GitHub Actions). It pushes exactly the commit it scanned; `factory escalate` scans and pushes a branch the same way, and so does `factory push`, for unfinished work: it runs no `verify.sh` and writes no status. Without that gitleaks it stops: run `factory/bin/factory setup-gitleaks` once per clone, which all its worktrees share (again after a version bump). Its gitleaks scan uses only the factory's own settings and has no per-project allowlist, so test fixtures build their example keys at run time (as `REAL_KEY` in [tests/test_gate.py](tests/test_gate.py) does).
- **Logs:** `$(git rev-parse --git-common-dir)/factory/runs.jsonl`, one line per step in the [bot run log standard](../../engine/spec/README.md) (what Bot Metrics reads); script errors in `logs/errors.log`.
- **Language:** English for everything written to the repo or GitHub; the end-of-run chat summary is in `FACTORY_CHAT_LANGUAGE` (`config.sh`; RUN.md step 6).
- **Setting up from scratch:** `gh auth refresh -s project` → `factory/bin/setup-github.sh` → `factory/bin/factory setup-gitleaks` → `factory/bin/factory setup-bots`.
