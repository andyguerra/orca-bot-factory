# Dev line configuration (example values from Puff). The Improver may propose changes here (except the safety limits, see PLAYBOOK §Improver).
FACTORY_REPO="acme/app"
FACTORY_OWNER="acme"
FACTORY_BASE="main"
FACTORY_MAIN_CHECKOUT="/path/to/app"
FACTORY_STATUS_CONTEXT="factory/checks"
FACTORY_PROJECT_TITLE="Puff · Product Factory"
FACTORY_MAX_ROUNDS=2          # safety: only the owner may raise it
FACTORY_WIP_OPUS=1
FACTORY_WIP_SONNET=1
FACTORY_LIAISON_ISSUE=37           # the Dev ↔ Marketing liaison issue (Jared)
FACTORY_APP="Godot"                # the app QA/Reviewer record and capture (app name or pid:N); run-app.sh runs Puff in Godot
FACTORY_EVIDENCE_BRANCH="factory-evidence"   # orphan branch holding evidence images/videos, embedded in PR comments
FACTORY_QA_BATCH_SIZE=5            # small user-visible work: with this many PRs queued, QA uses them all for real in one run
FACTORY_QA_BATCH_MAX_DAYS=3        # ...or when the oldest queued PR has waited this many days
FACTORY_CODEX_PROBE_MIN=60       # Codex/Fable limited with no reset time: the next tier works this many minutes, then the model gets one trial run
FACTORY_WT_MAX_AGE_HOURS="${FACTORY_WT_MAX_AGE_HOURS:-3}"        # bot-cleanup.sh (run at the start of each run) deletes clean, pushed bot-* worktrees older than this many hours
FACTORY_TARGET_MAX_GB=12          # bot-workspace.sh: a station's shared Rust build folder (<repo>-wt/.targets/<station>) is deleted for a fresh build past this many GB
FACTORY_SCHEDULER="${FACTORY_SCHEDULER:-nhip}"   # setup-bots.sh: nhip = one automation "<project> · Nhịp" dispatching every station (tick.sh, #118); stations = one automation per station (the way back)

# --- Engine settings (read by the shared scripts in factory/bin) ---
FACTORY_LINE="dev"
FACTORY_STAGES="idea design arch ready building review rework qa approved needs-human"   # each is a factory:<stage> label
FACTORY_PR_CLEAR_OFF_NEEDS_HUMAN="qa:needs-mouse"   # labels a PR loses when it leaves needs-human
FACTORY_TZ="Asia/Ho_Chi_Minh"                       # time zone of the cron column in stations.tsv
FACTORY_LEASE_TTL="builder-*=240 reviewer=120 qa=120"   # section glob=minutes a run may hold its lease (others: 60)
FACTORY_SHARED_TARGET="target"                      # per-station shared build folder (Rust); empty = none
FACTORY_CHAT_LANGUAGE="Vietnamese"                  # the language of the end-of-run summary sent to the owner's chat
