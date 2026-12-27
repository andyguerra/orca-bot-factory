# shellcheck shell=bash disable=SC2034 # sourced by factory/bin/lib.sh; the scripts that source it read these values
# Dev line configuration. install.sh fills in the repo, owner, base and checkout; check every other value. The Improver may propose changes here (except the safety limits, see PLAYBOOK §Improver).
FACTORY_REPO="acme/app"
FACTORY_OWNER="acme"
FACTORY_BASE="main"
FACTORY_MAIN_CHECKOUT="/path/to/app"
FACTORY_STATUS_CONTEXT="factory/checks"
FACTORY_PROJECT_TITLE="App · Product Factory"
FACTORY_MAX_ROUNDS=1          # a PR sent back more often than this stops and goes to the Navigator; safety: only the owner may raise it
FACTORY_NAVIGATOR_BOT="Monica"     # the Orca bot that hears about such a PR; when it can't be told, the owner is alerted
FACTORY_WIP_OPUS=1
FACTORY_WIP_SONNET=1
FACTORY_REVIEW_QUEUE_MAX=0        # 0 = off; a number: builders take no new issue while this many PRs wait at review (all lanes); rework is still claimed
FACTORY_LIAISON_ISSUE=37           # the Dev ↔ Marketing liaison issue (Jared)
FACTORY_APP=""                     # the app window QA/Reviewer record and capture (app name or pid:N), for example "MyApp"
FACTORY_RUN_APP=""                 # run-app.sh: the command that starts the app, run at the worktree top with FACTORY_QA_DIR and TMPDIR set
                                   #   for example: 'MYAPP_DATA_DIR="$FACTORY_QA_DIR/data" ./tools/dev/run-app.sh'
FACTORY_RELEASE=""                 # release.sh: the command that builds and installs origin/<base> after verify.sh passes (FACTORY_RELEASE_SHA set); empty = no releases
FACTORY_EVIDENCE_BRANCH="factory-evidence"   # orphan branch holding evidence images/videos, embedded in PR comments
FACTORY_QA_BATCH_SIZE=5            # small user-visible work: with this many PRs queued, QA uses them all for real in one run
FACTORY_QA_BATCH_MAX_DAYS=3        # ...or when the oldest queued PR has waited this many days
FACTORY_CODEX_PROBE_MIN=60       # Codex/Fable limited with no reset time: the next tier works this many minutes, then the model gets one trial run
FACTORY_SQUEEZE_MIN=6000         # `factory squeeze`: output up to this many characters is printed unchanged, longer output is shortened by the model below
FACTORY_SQUEEZE_MODEL="claude-haiku-5-5"
FACTORY_WT_MAX_AGE_HOURS="${FACTORY_WT_MAX_AGE_HOURS:-3}"        # `factory cleanup` (run by `factory start` at the start of each run) deletes clean, pushed bot-* worktrees older than this many hours
FACTORY_TARGET_MAX_GB=12          # `factory start`: a station's shared Rust build folder (<repo>-wt/.targets/<station>) is deleted for a fresh build past this many GB
FACTORY_SCHEDULER="${FACTORY_SCHEDULER:-nhip}"   # factory setup-bots: nhip = one automation "<project> · Nhịp" dispatching every station (factory tick, #118); stations = one automation per station (the way back)

# --- Engine settings (read by the shared scripts in factory/bin) ---
FACTORY_LINE="dev"
FACTORY_STAGES="idea design arch ready building review rework qa approved needs-human"   # each is a factory:<stage> label
FACTORY_PR_CLEAR_OFF_NEEDS_HUMAN="qa:needs-mouse"   # labels a PR loses when it leaves needs-human
FACTORY_TZ="UTC"                                    # time zone of the cron column in stations.tsv
FACTORY_LEASE_TTL="builder-*=240 reviewer=120 qa=120"   # section glob=minutes a run may hold its lease; for a script station (chain script:-), its command's time limit (others: 60)
FACTORY_SHARED_TARGET="target"                      # per-station shared build folder (Rust); empty = none
FACTORY_CHAT_LANGUAGE="English"                     # the language of the end-of-run summary sent to the owner's chat
