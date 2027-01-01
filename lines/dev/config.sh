# shellcheck shell=bash disable=SC2034 # read by factory/py/factory/config.py; nothing sources it
# The list of all settings (docs/adr/0002-settings-in-three-layers.md). Each line: NAME=default # [home kind] what it does.
#   home  address: where the project is, no default | project: a rule of the project | pc: the owner's wish | program: fixed
#   kind  text | number | durations ("<glob>=<minutes> ...") | one-of:a|b. An empty value counts only where the default is
#         empty or the line says "may be empty"; elsewhere it leaves the value of the layer below.
#   [not on the pc], a second bracket after those: the owner's file on the PC may not set it. A new setting gets it when a looser
#         value would let a pull request go on without the owner's or the Navigator's decision.
# A commented line with <LANE> or <STAGE> in its name stands for every name of that form. A name that is not here is unknown:
# `factory settings` shows it and nothing uses it. Project values: .factory/config.sh and .factory/project.env, or until those
# exist factory/config.sh and factory/project.env, always as the main branch has them: an edit counts once it is merged. The owner's:
# ~/.orca-bot-factory/projects/<name>/config.sh, beside a file `path` that holds the main checkout's folder. The last one wins,
# except that a line there for a setting marked [not on the pc] is ignored.
FACTORY_REPO=""            # [address text] the GitHub repository, owner/name; `factory settings init` fills in the four addresses
FACTORY_OWNER=""           # [address text] the GitHub account whose issues the factory trusts
FACTORY_BASE=""            # [address text] the branch changes are made against
FACTORY_MAIN_CHECKOUT=""   # [address text] the main checkout's folder; in the owner's folder the file `path` says it instead
FACTORY_STATUS_CONTEXT="factory/checks"   # [project text] the commit status the gate writes
FACTORY_PROJECT_TITLE="App · Product Factory"   # [project text] the title of the GitHub board and the digest issue
FACTORY_TRACKER="github"   # [project one-of:github] where issues and pull requests live
FACTORY_MAX_ROUNDS=1          # [project number] [not on the pc] a PR sent back more often than this stops and goes to the Navigator; safety: only the owner may raise it
FACTORY_PROTECTED_PATHS="tools/dev/verify.sh .github/ factory/config.sh factory/project.env factory/defaults/config.sh .factory/"   # [project text, may be empty] [not on the pc] files and folders (ending in /) that decide whether a PR is good enough: only the owner can approve a PR that changes one; empty = off; safety: only the owner may change it
FACTORY_NAVIGATOR_BOT="Monica"     # [pc text] the Orca bot that hears about a PR sent back too often and gets the bots' proposals; when it can't be told, the owner is asked
FACTORY_WIP_OPUS=1            # [pc number] issues the opus lane builds at once
FACTORY_WIP_SONNET=1          # [pc number] issues the sonnet lane builds at once
# FACTORY_WIP_<LANE>=1        # [pc number] the same for any other builder lane
FACTORY_REVIEW_QUEUE_MAX=0        # [pc number] 0 = off; a number: builders take no new issue while this many PRs wait at review (all lanes); rework is still claimed
FACTORY_LIAISON_ISSUE=""           # [project text] the number of the Dev ↔ Marketing liaison issue (Jared); empty = none
FACTORY_APP=""                     # [project text] the app window QA/Reviewer record and capture (app name or pid:N), for example "MyApp"
FACTORY_RUN_APP=""                 # [project text] run-app.sh: the command that starts the app, run at the worktree top with FACTORY_QA_DIR and TMPDIR set
                                   #   for example: 'MYAPP_DATA_DIR="$FACTORY_QA_DIR/data" ./tools/dev/run-app.sh'
FACTORY_RELEASE=""                 # [project text] release.sh: the command that builds and installs origin/<base> after verify.sh passes (FACTORY_RELEASE_SHA set); empty = no releases
FACTORY_EVIDENCE_BRANCH="factory-evidence"   # [project text] orphan branch holding evidence images/videos, embedded in PR comments
FACTORY_QA_BATCH_SIZE=5            # [project number] small user-visible work: with this many PRs queued, QA uses them all for real in one run
FACTORY_QA_BATCH_MAX_DAYS=3        # [project number] ...or when the oldest queued PR has waited this many days
FACTORY_CODEX_PROBE_MIN=60       # [pc number] Codex/Fable limited with no reset time: the next tier works this many minutes, then the model gets one trial run
FACTORY_SQUEEZE_MIN=6000         # [pc number] `factory squeeze`: output up to this many characters is printed unchanged, longer output is shortened by the model below
FACTORY_SQUEEZE_MODEL="claude-haiku-5-5"   # [pc text] the Claude model `factory squeeze` shortens with
FACTORY_WT_MAX_AGE_HOURS=3       # [pc number] `factory cleanup` (run by `factory start` at the start of each run) deletes clean, pushed bot-* worktrees older than this many hours
FACTORY_TARGET_MAX_GB=12          # [pc number] `factory start`: a station's shared Rust build folder (<repo>-wt/.targets/<station>) is deleted for a fresh build past this many GB
FACTORY_SCHEDULER="nhip"   # [pc one-of:nhip|stations] factory setup-bots: nhip = one automation "<project> · Nhịp" dispatching every station (factory tick, #118); stations = one automation per station (the way back)

# --- Engine settings ---
FACTORY_LINE="dev"         # [program text] the line this install runs
FACTORY_STAGES="idea design arch ready building review rework qa approved needs-human"   # [project text] each is a factory:<stage> label
FACTORY_PR_CLEAR_OFF_NEEDS_HUMAN="qa:needs-mouse"   # [project text, may be empty] labels a PR loses when it leaves needs-human
FACTORY_TZ="UTC"                                    # [pc text] time zone of the cron column in stations.tsv
FACTORY_LEASE_TTL="builder-*=240 reviewer=120 qa=120"   # [project durations, may be empty] section glob=minutes a run may hold its lease; for a script station (chain script:-), its command's time limit (others: 60). shipper= has to cover one gate and the wait for GitHub's required checks
FACTORY_SHARED_TARGET="target"                      # [project text, may be empty] per-station shared build folder (Rust); empty = none
FACTORY_CHAT_LANGUAGE="English"                     # [pc text] the language of the end-of-run summary sent to the owner's chat

# --- The GitHub board and the digest issue: setup-github.sh writes these to .factory/project.env ---
FACTORY_PROJECT_NUMBER=""     # [project text] the board's number
FACTORY_PROJECT_ID=""         # [project text] the board's id; empty = no board
FACTORY_STATUS_FIELD_ID=""    # [project text] the id of its Stage field
# FACTORY_OPT_<STAGE>=""      # [project text] the option id of a stage in that field
FACTORY_DIGEST_ISSUE=""       # [project text] the number of the digest issue
