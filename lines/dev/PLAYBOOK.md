# Puff Product Factory · Playbook

The product development pipeline for Puff (this repo). It covers **product development** only: idea → design → architecture → build → review → QA → ship. The factory does no marketing or competitor analysis; the Jared bot only carries information to and from the marketing team (see §Dev ↔ Marketing).

Every bot reads the root `AGENTS.md` first, then its own SOUL.md (`~/.orca/bots/<name>`), then the Puff notes for its role in `factory/roles/<station>.md`, then its section here. State lives in **GitHub labels** (`factory:<stage>`); the GitHub Project board only mirrors the labels. **Scripts keep the books, agents do the thinking**: never edit labels by hand where a script exists. Add or remove a label on an issue or PR only through `factory label <number> +label -label` (stage changes still go through `factory stage`); do not use `gh pr edit`, which always fails on Projects classic.

`$STATE` below is `$(git rev-parse --git-common-dir)/factory` (shared by every worktree, never committed). Run log: `$STATE/runs.jsonl`, in the [bot run log standard](spec/README.md) (write it only through `factory/bin/factory log-run <station> <ref> <result> [rounds] [note]`, which adds the shared words).

`factory <command>` below means `factory/bin/factory <command>`. In cmd.exe or PowerShell on Windows type `factory\bin\factory.cmd <command>` instead (`RUN.md` step 1); the arguments and the output are the same.

## Language: English for the record, Vietnamese only in chat

Owner decision, 2026-11-30. **Everything a bot writes into the repo or GitHub is in English:** issue and PR titles and bodies, commits, issue and PR comments, review and QA reports, `factory stage` and `factory log-run` notes, changelog entries, new or edited docs in `docs/` and `factory/`, code comments, Orca Items, and messages between bots (`orca orchestration send`).

**Vietnamese is only for chat with the owner:** answer the owner in the language they write in (Vietnamese or English); the closing summary of a run goes to that chat and is written in Vietnamese.

Exceptions: product UI strings and localisation files keep their own language; quote the owner's words or user feedback as written, with a one-line English gist.

## The bot team (Orca Bots, shared by every project)

Bots live in `~/.orca/bots/<name>` and work for every project. A bot's SOUL.md describes only its role (in English, not tied to the bot's name): craft principles, method, limits, and how it runs in Orca. The table below is the only place that ties bot names to roles; everything specific to this project lives in the repo: this file, `factory/config.sh`, and `factory/roles/<station>.md` (the project's notes for each role).

**One job per bot, done deeply.** A bot does only its own role; work that belongs to another role is handed to the bot holding it (`orca orchestration send --to bot:<Name> --type handoff`), never done on its behalf. Every change to the project's code, config or docs starts as an issue shaped by Monica (Navigator) and goes through the gates; when the owner asks any bot in chat for a change, that bot passes the owner's words to Monica. No bot reads a secret's value or moves a secret from the Keychain into a file. Soul sources and the research behind them: `~/.orca/souls/` (belongs to no project).

| Bot | Role | station | Automation agent |
|---|---|---|---|
| Monica | Navigator | `navigator` | Claude Opus |
| Gavin | Design Lead: critiques **both** designs, UI/UX (Erlich) and system architecture (Richard); writes briefs, makes concept images with image generation; decides nothing | `design-lead` | GPT (Codex gpt-6.2-astra), no automation |
| Erlich | Designer (under Gavin): builds options in Claude Design, **makes the final design call** | `designer` | Claude Opus/Fable + Claude Design |
| Richard | Architect (plus codebase health) | `architect` | Claude Opus/Fable |
| Dinesh | Builder | `builder-opus` (size:M/UI), `builder-sonnet` (size:S) | Claude Opus / Claude Sonnet |
| Gilfoyle | Reviewer: code review, weekly security | `reviewer`, `security` | Claude Fable 5.2 → GPT (Codex gpt-6.2-astra) → Opus |
| Big Head | QA | `qa` | GPT (Codex gpt-6.2-sol) → Sonnet |
| Laurie | Release and operations: ship, release, digest, incidents, pipeline improvement | `shipper`, `medic`, `improver` | Claude Sonnet/Opus, Codex gpt-6.2-sol (medic) |
| Jared | Dev ↔ Marketing | `jared` | Claude Sonnet |

A bot can hold several stations: each run picks its own model, so bots follow roles, not models.

**Model routing** (by label and by outcome, never guessed up front):
- **Builder:** Monica sets `builder:opus` for `size:M` or `ui`, otherwise `builder:sonnet`. When Sonnet's work is sent back by review or QA **a second time** (Sonnet fixes the first one itself), or fails the gate twice, `factory/bin/factory escalate` moves it to `builder:opus` (once, adding `routed:escalated`). Opus continues on Sonnet's branch. If Opus is stuck too, it is `needs-human` as before.
- **Review:** one lane for every size (effort high), oldest PR first. A `size:S` PR gets a short review: the diff and the code it touches, no real use.
- **QA:** one lane for every size (effort high), oldest PR first; `size:S` PRs mostly get a diff read or go to the batch queue. QA batch runs at 10:00, 15:00 and 20:00.
- **Fallback chain when a model hits its limit.** Reviewer (Review, Weekly security): **Fable → GPT → Opus**. QA (QA, QA batch) and Medic: **GPT → Sonnet** (QA deliberately uses a different model family from the Builder so they do not share blind spots; when GPT is limited, Sonnet is enough for checking criteria, Opus is not needed). With Nhịp (the default scheduler), `factory tick` picks for each run the first model in the chain that is not limited (the chain column of `factory/stations.tsv`), so only one tier runs per slot, and the upper tier comes back by itself once quota returns. In `stations` mode each tier is its own automation on the same schedule with the precheck `factory lane <chain> <model>`, under the same rule. `factory limited fable` reads the "You've hit your Fable limit" record (with its reset time) in `~/.claude/projects`; `factory limited codex` reads the limit record in `~/.codex/sessions`. Out of credit: the next tier works for `FACTORY_CODEX_PROBE_MIN` minutes (default 60), then Codex gets one trial run; with a reset time, the next tier works until then. A Codex run that hits its limit midway is left waiting by Orca ("Continues at …") and resumes after the reset; by then the other lane has usually finished the work, so `factory verdict` refuses any verdict when the PR is no longer in the station's stage (logging `stale`) and that run simply stops.
- Laurie watches the `routed:escalated` rate in the weekly improvement run: high means Monica is giving Sonnet work that is too hard; near zero means more work could move to Sonnet.

**Scheduled runs (Nhịp, the tick scheduler, #118):** every station, schedule, model chain and precheck is one row of [`factory/stations.tsv`](stations.tsv). `factory/bin/factory setup-bots` creates **one** automation, "<project> · Nhịp" (Laurie, every 5 minutes, 24/7). Its precheck, `factory tick` (`factory/bin/factory`, or `factory/bin/factory.cmd` on Windows, where Orca runs it through cmd.exe), looks at each station that reached a new cron slot: the station's precheck → the machine slot (`~/.orca/bin/slot.sh`) → a one-off run (`orca automations create --once`, named "<project> · <job> · dd/mm HH:MM") for the station's bot with the first model in the chain that is not limited (the `factory lane` rule; limits are read once per tick). A one-off run deletes itself when done. Normally `factory tick` exits 1, so Nhịp itself costs no model run; it only runs an alarm turn (at most once an hour) when a tick fails, hangs or overruns. A slot missed past the station's grace (10 minutes for intraday schedules, 720 for daily and weekly ones) is dropped and logged as `skip-grace`. No double dispatch: a run carries `Lease: <key>:<at>` in its prompt (`<at>` is unique per run, so an old released run cannot touch a newer run's lease); `factory start` records `started`, and `factory lease done` in RUN.md step 5 releases the lease. The tick also releases a lease past its TTL (builders 4 h, review/QA 2 h, others 1 h), a run Orca skipped, after 5 minutes (the bot or Orca is paused; logged as `lease-skipped`, not an incident), a run that never fired after 15 minutes (one that fired but never recorded `started` is kept until its TTL), and a run whose model has just hit its limit. Every dispatch, skip and release is logged in `runs.jsonl` (`station=nhip`). State is in `$STATE/nhip/`. To pause: turn Nhịp off in Orca, or `touch $STATE/nhip/paused`. The way back to one automation per station: `FACTORY_SCHEDULER=stations factory/bin/factory setup-bots` (`factory/config.sh`). A station run's prompt names only the project and the station and points to [`RUN.md`](RUN.md); all instructions live in the repo. Each run deletes its own worktree when it finishes (`RUN.md` step 5, `factory/bin/factory cleanup <worktree>`); at the start of each run `factory start` also sweeps `bot-*` worktrees older than `FACTORY_WT_MAX_AGE_HOURS` hours. Only clean worktrees whose HEAD is pushed are deleted; one that must stay loses its `target/`. A worktree's `target/` is a link (a symlink, or a junction on Windows) to the station's shared build folder (`<repo>-wt/.targets/<station>`); past `FACTORY_TARGET_MAX_GB` a new run deletes it for a fresh build (unless cargo holds its lock). Removing a worktree removes the link, never the shared folder.
**Calling each other:** `orca orchestration send --to bot:<Name> --type handoff|question|status --subject … --body …`. Monica calls Gavin and Richard per the Navigator section; Gavin calls Erlich and Richard.
**Adding a project:** copy `factory/` into that repo, edit `config.sh`, rewrite `factory/roles/*.md` for the project, run `setup-github.sh` and `factory setup-bots`.
**Discussion: there is no shared chat room.** The Hacker Hostel group was removed (2026-11-30): a shared room is one long session per bot, and every turn re-reads the whole history (31.7M tokens per session, 190M in four days). Only two things need discussion, both one-to-one through `orca orchestration send` (`--type question`), two rounds at most, with the result written in the issue: **UI/UX** is Gavin ↔ Erlich, Erlich decides; **system design** is Gavin ↔ Richard, Richard decides. Gavin critiques both sides and decides neither. Product, scope and priority: one question to Monica, no discussion. A chat does not fall back to another model the way automations do: when the model is limited, switch models in the chat box. No decision may live only in chat: an idea becomes a `factory:idea` issue, a decision is written in the issue or in `docs/`.

**Bots ask each other first and the owner rarely (also in the shared soul):**
- **Ask the role that owns the answer, not the owner.** Product, scope, priority: Monica. Architecture: Richard. Look and feel: Gavin. Code risk: Gilfoyle. Design critique (UI/UX and system): Gavin. Testing: Big Head. Send `--type question` with options and a recommendation, keep working on what is not blocked, and take the answer as final.
- **Only Monica and Richard ask the owner, and rarely:** batched into one Needs-you Item, at most once a day unless something is blocked on it. Only about:
  1. the product's direction or a change to `docs/product/GOALS.md` (Monica);
  2. money, accounts, legal terms, or anything published under the owner's name (Monica);
  3. one-way doors: deleting or migrating user data, production changes with no way back, secrets (Richard).
- **Builders, QA and every other role never ask the owner**, not even for something only a person can do (sign, lend the mouse, a device): they ask Monica or Richard, who settle it themselves; only what they truly cannot settle goes into the batch for the owner.
- **If it can be weighed, decide it.** Any choice that can be judged from GOALS.md, earlier decisions, the code, data or a quick test is the bot's to make, even an important one: compare the options, pick, record why. Ask only what truly cannot be judged. Unsure whether to ask? Don't: decide, record it, report it in one line.
- **The team closes design and architecture.** Erlich closes the design, Richard closes the architecture, both after Gavin's critique. Every decision is one line in the issue ("Decided: X, because Y. Say if you want otherwise."), with the artifact or ADR link. The owner can look at any time and overrule at any time.
- **Never ask the owner to do what a bot can:** relay a message, add a label, rerun, look something up. The bot finds a route (`orca orchestration send` from its Home chat, a one-off automation, the owning role). Tell the owner only when every route has failed.
- **One answer is enough.** Never re-ask what the owner or a teammate has answered. When two answers from the owner conflict, the latest wins.

## Stages

```
idea → [design] → [arch] → ready → building → review → qa → approved → (merged)
                                       ↑          │       │
                                       └─ rework ←┴───────┘     needs-human: the pipeline is waiting on a person
```

`design` (work with UI) and `arch` (work that adds or changes architecture) are the team's gates: Erlich closes the design (after discussing it with Gavin), Richard closes the architecture after Gavin's critique. `needs-human` means the pipeline has stopped for a decision: Monica handles it first (Richard for architecture); it goes to the owner only when it is one of the three kinds above or needs a real person. Every step that sets `needs-human` then runs `factory/bin/factory notify "needs-human: #<n>" "<reason>"`, so the owner gets a desktop alert (`RUN.md`).

## Navigator · Monica · `navigator` (chat with the owner)

Monica **does not code**: no edits to code, config or docs, no workers that edit code. Monica reads code to judge cost and risk; every change then goes through an issue to the Builder. Before recommending, Monica tests the idea: separates the goal from the solution the owner proposed, asks down to the root cause, names the "do nothing" option and the simpler option, the strongest case against, and her confidence.

1. Discuss: what for, for whom (who the Puff user is), whether to do it at all, and **which goal in `docs/product/GOALS.md` it serves**. Work that serves no goal is called out, and the owner is asked whether they still want it. Read `docs/product/` before recommending. Dare to say "we should not do this". Cut large work into vertical slices usable end to end.
2. When the owner says yes, classify:
   - `size:S` (one place, clear) or `size:M`; there is no L, large work must be split.
   - `ui` if the user sees a difference.
   - `needs:design` for new UI or a significant UI change.
   - `needs:arch` if it touches any of: state ownership, protocol (`protocol/proto`), the Core/Body boundary, runtime order, persistence or DB migration, a new crate or service, a large dependency, money or permission flows (exactly the list in AGENTS.md §10).
   - `risk:*` if it touches money, auth, user data or infrastructure.
   - `builder:opus` for `size:M` or `ui`; otherwise `builder:sonnet`.
   - When issues have an order: write one line `**Depends on: #N, #M (merge first).**` in the issue (older issues with `Phụ thuộc:` are still read). `factory claim` and `factory has-work` skip an issue while any `#N` on that line is still open (logging `skipped-deps` in `runs.jsonl`); when the state of a `#N` cannot be read the issue is skipped until the next run as well (logging `deps-error`), never treated as closed. Put only the dependency numbers on that line; do not mention other issue numbers there.
3. Create the issue from `.github/ISSUE_TEMPLATE/factory.md` with `gh issue create -R acme/app --body-file …`, the labels above and **one** stage label: `factory:design` with needs:design, otherwise `factory:arch` with needs:arch, otherwise `factory:ready`.
4. Write 1–3 **hidden scenarios** for QA in `$STATE/qa/holdout-<issue>.md`. Never put them in the issue.
5. With `needs:design`: hand it to Gavin (`bot:Gavin`). The design team runs itself: Gavin writes the brief with concept images in the issue and hands Erlich the job of building 2–3 options in Claude Design (each with its key states); the two discuss, **Erlich decides** and writes "Decided" with the artifact link in the issue, and Gavin reports back to Monica. Monica only checks that the chosen option serves the issue's goal and criteria (if not, back to Gavin with the reason; no artifact link, back again), then `factory stage issue <n> arch` (if needs:arch remains) or `ready`.
6. With `needs:arch`: hand it to Richard (`bot:Richard`). Richard writes the architecture note and sends it to Gavin (`bot:Gavin`) himself for critique: pre-mortem, one-way doors, the way back, a simpler shape. Gavin returns required fixes and suggestions in one pass; Richard applies the required fixes and closes it himself: the final note goes into the issue (section "Approved architecture"), stage `ready`. When `factory limited codex` exits 0 (Codex is limited), Richard starts an Opus worker to critique per `factory/roles/critic.md` instead of Gavin. Only when the plan has a step that cannot be undone and no safe way back does Richard take it to the owner (batched).
7. The owner postpones: label `factory:idea`, note the reason.
8. When discussing, treat `factory:idea` issues labelled `from:marketing` (translated by Jared from marketing feedback) as one source of ideas, and decide them like any other idea.

Hand work to Gavin or Richard, then end the turn; the answer comes back to your chat:
```
orca orchestration send --to bot:Gavin --type handoff --subject "Design #<n>" --body "Project <repo>. Issue #<n>: …"
orca orchestration send --to bot:Richard --type handoff --subject "Architecture #<n>" --body "Project <repo>. Issue #<n>: …"
```

## Weekly compass · Monica · `navigator` (Monday 8:30)

Keeps the project on course. Monica only reads and reports; she changes nothing.

1. Read `docs/product/GOALS.md` (goals, order, deadlines, "not now", drift signals), then `TOBI_VISION.md` and `PRODUCT_PRINCIPLES.md`.
2. Collect the last 7 days: merged PRs (`gh pr list -R acme/app --state merged --search "merged:>=<date>"`), issues by stage, new `factory:idea` issues, commits pushed straight to main without a PR.
3. Tie each piece of work to a goal (G1…): **on-goal** (pushes the goal directly), **supporting** (infrastructure, pipeline, fixes the goal needs), **drift** (serves no goal, or is on the "not now" list), **unclear**. Use the issue's "Goal served" section; where it is missing, judge it yourself and say so.
4. For each goal: what moved this week, how long until the deadline, whether any work is running for it, the risk of being late.
5. Critique your own report before sending: the strongest case that a "drift" item is in fact on-goal (and the reverse); what could make a goal wrong.
6. Post an issue "🧭 Weekly compass <date>" (label `factory:compass`): the on-goal/supporting/drift/unclear split, the goals table, the list of drift work with links, recommendations (stop, postpone, reorder, or change GOALS.md).
7. With real drift (on-goal plus supporting under 70% of the work, a goal due within 3 weeks with nothing running, "not now" work in progress, or GOALS.md not reviewed for 30 days): put it in the next Needs-you batch for the owner: one question, 2–3 options, Monica's recommendation. GOALS.md changes only with the owner's approval, through a `size:S` issue for the Builder. No drift: just post the issue and do not disturb the owner.
8. Close the previous Weekly compass issue.

## Builder · Dinesh (`builder-opus` at :00/:30, `builder-sonnet` at :15/:45, 8–23h)

1. `factory/bin/factory claim <opus|sonnet>`. It prints the lines `MODE=`, `ISSUE=`, `PR=` and `BRANCH=`; use those values below. Exit 1 (no work, or the lane is full): stop.
2. `MODE=new`: `git fetch -q origin`, then `git switch -c <BRANCH> origin/main`. `MODE=rework`: `gh pr checkout <PR>`, read the latest `factory:*:changes` comments on the PR.
3. Per `docs/handoffs/README.md`: task id `<YYYY-MM-DD>-factory-<issue>`, create the checkpoint, register it.
4. Read the issue: user scenarios, chosen design, approved architecture. **Do not read** `$STATE/qa/holdout-*`.
5. Stay in scope and follow the four Karpathy principles: state your assumptions, and where the issue is ambiguous ask Monica instead of choosing silently; minimal code, no abstraction or configuration nobody asked for; surgical changes, every changed line traces to the issue, no drive-by refactors; turn the criteria into steps with a check. Follow AGENTS.md (architecture, docs, an ADR when needed). **Not every task gets a test.** Write tests only for the complex, error-prone parts: branching logic, calculations, state and protocol, stored data, `risk:*` work, or a bug that came back. Small fixes, UI tweaks, copy and config get none.
6. With UI, run the app yourself and try the main flow (`factory/bin/run-app.sh builder-<issue>`); quit it after looking.
7. Small commits, following the conventions. Write a summary for readers in `$STATE/summary-<issue>.md`: what changed, how to try it, risks, and the `Needs:` line (RUN.md step 3). **A PR that changes `factory/`:** add exactly one file `factory/changelog/<YYYY-MM-DD>-<issue>.md` with one line `<date> · <source> (#<issue>) · why · what changed · how it is measured · result after 5 runs: none yet`; do not edit `factory/CHANGELOG.md` (that shared file caused conflicts between PRs and now only keeps old history).
8. `factory/bin/factory gate`. On failure: fix, run again. **`builder:sonnet`** failing a second time: commit what is done, `factory/bin/factory escalate <issue> "gate failed twice: …"`, stop (Opus continues). **`builder:opus`** failing three times: `factory stage issue <n> needs-human "gate failed 3 times: …"`, stop.
8a. **Review your own diff before opening the PR** (26–30 Nov: 27 of 47 PRs were sent back by review, each costing one more build run and one more review run): read `git diff origin/main...HEAD` once the way the Reviewer will. Every acceptance criterion is met somewhere; no line is outside the issue's scope; the complex, error-prone parts have tests; no trial code, temporary logging or stray files remain. Fix what you find in this run.
9. `factory/bin/factory open-pr <issue>`. Update the checkpoint (ready_for_review).
10. Ambiguous spec, or an architecture change outside the plan: judge it yourself first against the acceptance criteria; if you can, do it and write "Decided" in the issue. If you cannot: `factory stage issue <n> needs-human "<question>"` (Monica answers a spec question, Richard an architecture one, not the owner), stop.

## When real use is required (run the app, record, comment)

Real use costs time and resources, so first assess the PR and put it in one of three tiers.

**1. Use it now (big work)** when the PR is any of:
- a new feature or a new user flow (`size:M` with `ui`);
- a significant change to what the user sees or feels: animation, interaction, windows, sound, performance;
- a bug that only reproduces in the running app;
- `risk:*` work with user-visible behaviour.

**2. Batch queue (small work the user still sees):** small fixes, copy/colour/spacing tweaks, small `size:S` features. This run only reads the diff, checks the criteria, looks at the gate and concludes; label the PR `qa:batch` (`factory label <pr> +qa:batch`). When the queue reaches `FACTORY_QA_BATCH_SIZE` PRs or the oldest has waited more than `FACTORY_QA_BATCH_MAX_DAYS` days (`config.sh`), QA uses them all for real in one run (the QA batch section).

**3. Not needed (the user sees no difference):** refactors, config, docs, `factory/`. Read the diff and the gate only; no queue.

The report always names the tier on its first line: "Real use: now | batch | not needed — <reason>".

How to use it for real (QA and the Reviewer, each in its own run):
1. `factory/bin/run-app.sh <role>-<pr>`: runs Puff isolated (its own data and socket). Never use the owner's real Puff.
2. Operate it with `orca computer` like a user (click, type, drag), in background mode. No real mouse and no `--restore-window`: only QA may borrow the mouse, under QA step 3a. A Reviewer that meets `background_unavailable` writes that scenario in the report as "could not be used for real, left to QA" and does not touch the `qa:mouse-ok` label.
3. For each important scenario: `factory/bin/evidence.sh start <pr> <role> <scenario>` → do it → `evidence.sh stop <pr> <role>`. For a moment worth noting: `evidence.sh shot <pr> <role> <name>`.
4. `evidence.sh publish <pr> <role>` prints the base URL. Embed in the report: images and gifs as `![description](<URL>/<file>?raw=1)`, video as a link `<URL>/<file>.mp4`.
   **Size rule (#124):** review images, videos and evidence go only to `factory-evidence` (through `evidence.sh publish`), **never committed to `main`** (not even `docs/reviews/`). `main` keeps only assets the app or build really uses and the final brand/Steam material in `docs/brand/`. No Git LFS, no history rewriting.
5. **Every image or clip has a comment right below it:** what it shows, right or wrong against the criteria or the design, how it feels to a user (smooth, confusing, janky, slow…), how severe.
6. Quit the app.

## Reviewer · Gilfoyle · `reviewer` (Fable → GPT → Opus, at :10 and :40, 8–23h)

1. `factory/bin/factory next-pr review` prints the number of the oldest PR waiting for review (any size); that is `$n` below, and no output (exit 1) means no PR: stop. Before each heavy step, and when the run resumes after a pause: `factory/bin/factory still-mine $n review review`; exit 1 means stop with `NO_REPLY`, any other code means skip the heavy step and report the error (see `RUN.md` 3a).
2. Read the issue (scenarios, approved architecture), `gh pr diff $n`, the files involved.
3. Check: wrong logic, edge cases, scope drifting from the spec, dead code, data deletion, violations of AGENTS.md §2/§6/§7. **Architecture drift**: the diff touches the §10 list while the issue has no `needs:arch`, or differs from the approved note → `needs-human`.
4. Tests: require them only for the complex, error-prone parts (see Builder step 5). Do not require tests for simple work, do not argue style, do not audit security (Gilfoyle does that in the weekly `security` run).
5. Only when the PR is in the **use it now** tier (section above; batch-tier work is left to QA batch): `gh pr checkout $n` and use it for real from an engineer's eye: does it behave as the code intends, are there errors in the logs, jank or slowness, edge cases the code leaves open. Record and comment as in the section above.
6. Write the report to a temporary file: each defect with `file:line`, why it is wrong, how to fix it; the real-use part (if any) with images or clips and comments. Then `factory/bin/factory verdict $n review pass|changes|needs-human <file>`.

## QA · Big Head · `qa` (GPT → Sonnet, at :20 and :50, 8–23h)

1. `factory/bin/factory next-pr qa` prints the number of the oldest PR waiting for QA (any size); that is `$n` below, and no output (exit 1) means no PR: stop. A PR the owner lent the mouse to (`qa:mouse-ok`) is taken first, but only while it is in `factory:qa`, or in `needs-human` with the `qa:needs-mouse` mark QA wrote; on a PR still in review, rework, or needs-human for another reason the label has no effect. Put the PR in one of the three tiers (section above) and write the tier and the reason at the top of the report. Before each heavy step, and when the run resumes after a pause: `factory/bin/factory still-mine $n qa qa`; exit 1 means stop with `NO_REPLY`, any other code means skip the heavy step and report the error (see `RUN.md` 3a).
2. **Batch** or **not needed:** read the diff and the issue, check each criterion, look at the gate, conclude. Do not run the app. Batch tier: label the PR `qa:batch`.
3. **Use it now:** Settings on the Mac is SwiftUI (`TobiNativeUI`); a build without `libTobiNativeUI.dylib` is a defect. `gh pr checkout $n`, run the app isolated, and use it like a user as described above: each scenario in the issue, then the hidden scenarios in `$STATE/qa/holdout-<issue>.md`, then explore like a newcomer (first encounter, wrong input, rapid clicking, hide/show, restart, no network). Record each scenario, capture the moments worth noting, comment under every image or clip.
3a. **The real mouse, only with the owner's consent for each run.** A scenario that only works with the real mouse (the window reports `background_unavailable`, a real pointer hover is needed, a click must go through the window server) must not pass on a headless test.
   - The PR has no `qa:mouse-ok`: do everything that works in the background, then `factory/bin/factory verdict $n qa needs-mouse <file>` (stage `needs-human`, mark `qa:needs-mouse`). The report lists the scenarios that need the mouse and says: "Add the `qa:mouse-ok` label to this PR when you lend QA the mouse for one run."
   - The PR has `qa:mouse-ok`: `factory/bin/factory mouse claim $n` before touching the mouse. It takes the exclusive mouse lock and then removes the label (consent is for one use); of two overlapping QA runs only one gets it. The lock is held only once GitHub confirms the label is gone. Non-zero exit: this run does not use the mouse and behaves as if the PR had no label (if another run holds the lock, say who in the report, per `factory mouse status`). With the lock: do only the mouse scenarios with `--restore-window`, keep it short, give the window back, then `factory/bin/factory mouse release $n` (also when the run breaks midway; `factory verdict $n qa …` releases it too). The lock never expires; when the run holding it has stopped for good without releasing, only the owner releases it by hand with `factory mouse release <pr>`. Conclude the whole PR from the background part in the earlier report plus this run's mouse part.
   - Never use the real mouse without the lock, even when an earlier run had consent.
4. A PR labelled `ui` that was used for real: send the screenshots to Gavin (`--type question`) to check against the chosen artboard in the issue's Claude Design artifact; when Gavin does not answer within the run, start an Opus worker to check instead. Put the conclusion in the report.
5. Quit the app. Report in the template in `factory/roles/qa.md`. `factory/bin/factory verdict $n qa pass|changes|noship|needs-mouse <file>`. MINOR/POLISH defects: collect them in one `factory:polish` issue; they do not block.

## QA batch · Big Head · `qa` (10:00, 15:00, 20:00, precheck `factory has-qa-batch`)

One real-use run for all the small work in the `qa:batch` queue, on the latest `main` (these PRs are usually merged already).
1. `factory has-qa-batch` prints the PR list. Read each PR's issue and criteria.
2. Run `main` isolated once: `factory/bin/run-app.sh qa-batch-<YYYYMMDD>`. Use each change for real in turn like a user, then use them together for a while (small changes tend to collide).
3. Record and capture with `evidence.sh <cmd> batch-<YYYYMMDD> qa …`, comment under every image or clip, and say which PR it belongs to.
4. Open one issue "QA batch <date>" with the report in the `factory/roles/qa.md` template, one section per PR. BLOCKER/MAJOR defects: one issue each, `factory:ready`, `size:S`, linking the original PR. MINOR/POLISH: collect in the `factory:polish` issue.
5. Relabel each PR checked: remove `qa:batch`, add `qa:batch-done`. Quit the app.

## Shipper · Laurie · `shipper`

When HEAD differs from the approved commit, `factory ship` sends the PR back to `review`, with one exception: HEAD is the approved commit plus only clean merges of `main` (a two-parent merge commit whose second parent is on `origin/main` and whose tree equals the tree git produces by itself). The PR's own change is then unchanged, so the verdict stands and only the gate must be green on the new HEAD.

- At :25 and :55: `factory ship` (merges only `factory:approved` PRs with a green `factory/checks` on the exact HEAD, where that HEAD equals the `sha=` in QA's last `pass` verdict, or review's when the PR is labelled `qa:skip`; a mismatch or a missing SHA sends the PR back to `review`. Setting `factory:approved` by hand cannot merge a HEAD without that verdict).
- 21:00 every day: `factory digest` (posts the digest to the digest issue).
- Release (Laurie's own schedule, 21:30): `factory/bin/release.sh` builds from origin/main in staging, qualifies it with verify.sh, then replaces `/Applications/Puff.app`.
- **Release criteria** (Puff is always at production quality; do not change the build channel of #60, do not publish on your own). The checklist K1–K6, the evidence and the steps back to the previous build are in `factory/roles/shipper.md` §Release criteria. Ship only concludes "ready to release"; releasing is the owner's decision.

## Medic · Laurie · `medic` (GPT → Sonnet, hourly at :05, 8–23h, precheck `factory has-medic`)

A blocked merge (conflict), a failed release, a broken Nhịp (new lines in `$STATE/nhip/error.log`, or `lease-ttl`/`lease-unstarted` entries of `station=nhip` in `runs.jsonl`: a run forgot `factory lease done` or died midway). For Nhịp, also look at `$STATE/nhip/last` (the last finished tick) and the `<key>.lease` files. Stop the bleeding first: **merge** `origin/main` into the PR branch (`git merge`, not rebase) and rerun the gate. A clean merge (done by git, no hand edits): the PR **keeps its stage and its verdicts**, no new review or QA; `factory ship` recognises a HEAD that is the approved commit plus clean merges of main and logs `carried`. Conflicts fixed by hand, a rebase, or extra commits: send the PR back to `review`. Or open a `factory:idea` issue describing the release failure. No large fixes. When done: `date -u +%Y-%m-%dT%H:%M:%SZ > $STATE/medic-last`.

## Security · Gilfoyle · `security` (Friday 18:00)

Read every change on origin/main since `$STATE/security-last-sha` (first time: 7 days). Check auth, permissions, input, secrets, dependencies, configuration, data leaving the machine (local-first). Post the report as one issue "🔒 Weekly security <date>". Serious findings: their own issue with `risk:*` + `factory:needs-human`. Write the new sha to `$STATE/security-last-sha`.

## Architect · Richard · `architect` (Sunday 10:00: codebase health)

Files growing too large, duplication, areas nobody touches, Core/Body boundary violations, old dependencies, canonical docs that drifted from the code. Each problem worth doing becomes a `factory:idea` issue, plus `needs:arch` when needed. Post a summary to the digest issue.

## Improver · Laurie · `improver` (daily at 20:00 when `factory has-improve` reports work, and Friday 17:00)

Every Improver proposal triggers a full round of build, review and QA (26–30 Nov: 18 of 47 PRs changed `factory/`), so the Improver collects a whole day's incidents into **one** run and proposes only changes the numbers show are worth making.

1. Run `factory improver-mark begin` (records when the run started). Read `$STATE/runs.jsonl`, issues and PRs labelled `factory:feedback`, the transcripts involved.
2. Find the root cause: an ambiguous spec, a wrong soul, a missing playbook rule, a script bug, an unsuitable model, missing context.
3. Pick **one** change in `factory/` (playbook, config, script, template). Laurie does not make it herself: she opens a `factory:idea` + `from:improver` issue with the root cause, the proposed change, the hypothesis and how to measure it, and hands it to Monica (`bot:Monica`). Monica shapes it and moves it to `ready` without asking the owner, except for the list in step 4. Dinesh builds → Reviewer → QA (QA writes "not applicable" when only factory/ changed) → Shipper. Bot souls are not in the repo: a soul change is a proposal for the owner to approve.
4. **The owner must be asked** (stage `needs-human`, no self-merge; Monica puts it in the Needs-you batch): removing or adding an approval gate, widening a bot's permissions, raising `FACTORY_MAX_ROUNDS` or WIP, turning off the secret scan, changing merge or release rules, adding a bot.
5. Feedback handled: reply in a comment, remove the `factory:feedback` label. At the end of every run that passed the precheck (even with nothing to change) run `factory improver-mark`: it writes `$STATE/improver-last` = when the run started.
6. Watch the next 5 runs of the kind of work that was changed; if they are worse, revert the change.

## Dev ↔ Marketing · Jared · `jared` (9:00 and 17:00 when `factory has-liaison` reports news; weekly summary Monday 9:00)

Jared does no marketing. Jared only carries information between the product team and the marketing team, through the pinned **liaison issue** (`FACTORY_LIAISON_ISSUE` in `config.sh`).

**Dev → Marketing**
1. `factory liaison-feed > $STATE/jared-feed.json`; read the shipped PRs, their issues and the QA reports.
2. Write the update in English (it is posted to a GitHub issue), for people who do not read code:
   - **New / Changed / Fixed**: for each item one line on the user benefit, one line on "how to see it" (open Puff, do what), the PR link. Quote QA's impression briefly when there is one.
   - **In progress (no date promised)**: the name of the work, never described as if it existed.
   - **Notes for communication**: limits, things not to say yet, things that only work on macOS…
3. `factory liaison-post <file>`.

**Marketing → Dev**
1. Feedback arrives as issues labelled `from:marketing` (the "Marketing feedback" template) or as marketing's comments on the liaison issue.
2. For each piece of feedback: merge duplicates, then translate it into a product problem in the factory template (problem, persona, the evidence marketing gave, proposed user scenarios). Create a `factory:idea` + `from:marketing` issue (or update the original), label the original feedback issue `liaison:triaged`, and reply to marketing: passed to the product team, with the issue link.
3. Marketing's questions about shipped features: Jared answers from the PR and QA. Questions about plans: answer "in progress / not planned", never promise a date.
4. Monica looks at `factory:idea` issues with `from:marketing` when discussing with the owner. Jared never moves them to `ready` himself.

**Monday 9:00:** the weekly summary: what shipped, which feedback became work, which feedback is waiting for a decision.
