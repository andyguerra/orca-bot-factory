#!/usr/bin/env bash
# Tests tick.sh (Nhịp, #118) with a fake clock (TICK_NOW), a fake station table and fake orca/gh/slot.sh/limits, on a copy of factory/ in a temp repo.
# No network, no real automations. Run when tick.sh, lease.sh or stations.tsv change: bash factory/tests/tick-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
M="$(. "$src/config.sh"; echo "$FACTORY_MAIN_CHECKOUT")"; P="$(basename "$M")" # the project name tick.sh uses
export T; T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
git init -q "$T/repo" && cp -R "$src" "$T/repo/factory"
bin="$T/repo/factory/bin"; N="$T/repo/.git/factory/nhip"; runs="$T/repo/.git/factory/runs.jsonl"
gh() { echo "fake gh: not used in this test: $*" >&2; return 1; }
export -f gh
# Fake limits: FAKE_FABLE=1 / FAKE_CODEX=1 mean out of limit.
printf '#!/bin/sh\n[ "${FAKE_FABLE:-}" = 1 ]\n' >"$bin/fable-limited.sh"
printf '#!/bin/sh\n[ "${FAKE_CODEX:-}" = 1 ]\n' >"$bin/codex-limited.sh"
printf '#!/bin/sh\nexit 0\n' >"$bin/pre-yes.sh"; printf '#!/bin/sh\nexit 1\n' >"$bin/pre-no.sh"
cat >"$T/orca" <<'EOF'
#!/bin/bash
printf '%s\n' "$*" >>"$T/orca.log"
case "$1 $2" in
"automations create")
	[ -z "${FAKE_CREATE_FAIL:-}" ] || { echo "fake error" >&2; exit 1; }
	n=$(( $(cat "$T/idn" 2>/dev/null || echo 0) + 1 )); echo "$n" >"$T/idn"
	echo "{\"ok\":true,\"result\":{\"automation\":{\"id\":\"auto-$n\"}}}" ;;
"automations list") cat "$T/list.json" 2>/dev/null || echo '{"result":{"automations":[]}}' ;;
"automations remove") echo '{"ok":true}' ;;
"automations runs") cat "$T/runs.json" 2>/dev/null || echo '{"result":{"runs":[]}}' ;;
esac
EOF
cat >"$T/slot" <<'EOF'
#!/bin/bash
n=$(cat "$T/slots" 2>/dev/null || echo 99); [ "$n" -gt 0 ] || exit 1; echo $((n - 1)) >"$T/slots"
EOF
chmod +x "$bin"/*.sh "$T/orca" "$T/slot"
export ORCA="$T/orca" SLOT="$T/slot" FACTORY_STATIONS="$T/stations.tsv"
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails + 1)); fi; }
at() { TZ=Asia/Ho_Chi_Minh date -j -f '%Y-%m-%d %H:%M:%S' "$1:00" +%s; }
table() { printf '#key\tbot\tname\tchain\teffort\tcron\tgrace\tprecheck\tsection\ttask\n' >"$FACTORY_STATIONS"; printf '%s\n' "$@" | tr '|' '\t' >>"$FACTORY_STATIONS"; }
reset() { rm -rf "$N" "$T/orca.log" "$T/idn" "$T/slots" "$T/list.json" "$T/runs.json"; mkdir -p "$N"; : >"$runs"; }
tick() { TICK_NOW="$(at "$1")" "$bin/tick.sh" >/dev/null 2>&1; }
setslot() { at "$2" >"$N/$1.slot"; }
creates() { cat "$T/orca.log" 2>/dev/null | grep -c '^automations create'; }
created() { grep '^automations create' "$T/orca.log" 2>/dev/null | sed -n "${1}p"; }
has() { case "$1" in *"$2"*) echo yes ;; *) echo no ;; esac; }
runs_n() { jq -s --arg r "$1" '[.[]|select(.station=="nhip" and .result==$r)]|length' "$runs"; }
lease() { jq -cn --argjson at "$(at "$2")" --arg m "$3" --arg st "${4:-}" '{at:$at,slot:$at,automation_id:"auto-old",model:$m} + (if $st=="" then {} else {started:$st} end)' >"$N/$1.lease"; }

# K7: no station has work → exit 1, no run created.
reset; table "qa|Big Head|QA|codex:gpt-x,opus:opus|high|*/15 * * * *|10|pre-no.sh|qa|-"
setslot qa "2026-11-30 09:45"
tick "2026-11-30 10:03"; check "K7 no work: exits 1" 1 "$?"
check "K7 creates no run" 0 "$(creates)"; check "K7 a slot without work is still recorded" "$(at "2026-11-30 10:00")" "$(cat "$N/qa.slot")"

# K2/K3: */15 with work, the 10:03 tick dispatches the 10:00 slot (≤ 5 minutes late) on the right model; the next tick does not dispatch again.
reset; table "qa|Big Head|QA|codex:gpt-x,opus:opus|high|*/15 * * * *|10|pre-yes.sh|qa|-"
setslot qa "2026-11-30 09:45"
tick "2026-11-30 10:03"; check "dispatch: tick still exits 1" 1 "$?"
check "dispatches exactly 1 run" 1 "$(creates)"
c="$(created 1)"; check "run uses codex" yes "$(has "$c" "--agent codex --model gpt-x --effort high")"
check "one-off run for the right bot" yes "$(has "$c" "--bot Big Head --name $P · QA · 30/11 10:00")"
check "prompt has Lease <key>:<at>" yes "$(has "$c" "Station: qa. Follow $M/factory/RUN.md. Lease: qa:$(at "2026-11-30 10:03").")"
check "has --once --by" yes "$(has "$c" "--once --by")"
check "lease records id and model" "auto-1 codex" "$(jq -r '.automation_id+" "+.model' "$N/qa.lease")"
check "runs.jsonl dispatched" 1 "$(runs_n dispatched)"
rm -f "$N/qa.lease"; tick "2026-11-30 10:08"; check "next tick, same slot: no second dispatch" 1 "$(creates)"
# K3: Codex out of limit → Opus.
reset; table "qa|Big Head|QA|codex:gpt-x,opus:opus|high|*/15 * * * *|10|pre-yes.sh|qa|-"
FAKE_CODEX=1 tick "2026-11-30 10:03"
check "K3 codex out of limit → opus" yes "$(has "$(created 1)" "--agent claude --model opus")"
# Three-tier chain: fable out → codex; both out → opus.
reset; table "rv|Gilfoyle|Review|fable:claude-fable,codex:gpt-x,opus:opus|high|*/10 * * * *|10|pre-yes.sh|reviewer|-"
FAKE_FABLE=1 tick "2026-11-30 10:01"; check "fable out → codex" yes "$(has "$(created 1)" "--agent codex --model gpt-x")"
reset; FAKE_FABLE=1 FAKE_CODEX=1 tick "2026-11-30 10:01"; check "both out → opus" yes "$(has "$(created 1)" "--agent claude --model opus")"
reset; tick "2026-11-30 10:01"; check "none out → fable" yes "$(has "$(created 1)" "--agent claude --model claude-fable")"

# K5: asleep 20:00 → 23:10, Digest 21:00 (grace 720) runs exactly once; the prompt carries "Task for this run".
reset; table "digest|Laurie|Digest|sonnet:sonnet|low|0 21 * * *|720|-|shipper|only run digest.sh"
setslot digest "2026-11-29 21:00"
tick "2026-11-30 20:00"; check "K5 20:00 not due yet" 0 "$(creates)"
tick "2026-11-30 23:10"; check "K5 awake 23:10: Digest dispatched" 1 "$(creates)"
check "K5 prompt carries the task" yes "$(has "$(created 1)" "Task for this run: only run digest.sh. Lease: digest:$(at "2026-11-30 23:10").")"
rm -f "$N/digest.lease"; tick "2026-11-30 23:15"; check "K5 exactly once" 1 "$(creates)"
# A daily slot older than 720 minutes: skipped, skip-grace logged.
reset; setslot digest "2026-11-28 21:00"
tick "2026-11-30 09:05"; check "daily slot over 720 minutes: no dispatch" 0 "$(creates)"
check "skip-grace logged" 1 "$(runs_n skip-grace)"
tick "2026-11-30 09:10"; check "skip-grace logged once" 1 "$(runs_n skip-grace)"

# K4: asleep 23:40 → 02:00: no Ship, no marketing update.
reset; table "ship|Laurie|Ship|sonnet:sonnet|low|*/15 8-23 * * *|10|pre-yes.sh|shipper|-" \
	"liaison|Jared|Marketing update|opus:opus|medium|0 9-21 * * *|10|pre-yes.sh|jared|-"
setslot ship "2026-11-30 23:30"; setslot liaison "2026-11-30 21:00"
tick "2026-12-01 02:00"; check "K4 02:00 no run" 0 "$(creates)"
tick "2026-12-01 07:55"; check "K4 07:55 still none" 0 "$(creates)"
tick "2026-12-01 08:01"; check "K4 08:01 Ship runs again" 1 "$(creates)"

# K6: a live lease → no dispatch, .slot unchanged.
reset; table "qa|Big Head|QA|codex:gpt-x,opus:opus|high|*/15 * * * *|10|pre-yes.sh|qa|-"
setslot qa "2026-11-30 09:45"; lease qa "2026-11-30 09:50" codex "2026-11-30T02:51:00Z"
tick "2026-11-30 10:03"; check "K6 lease held: no dispatch" 0 "$(creates)"
check "K6 .slot unchanged" "$(at "2026-11-30 09:45")" "$(cat "$N/qa.slot")"
# Lease started, automation gone, minute 20 → no dispatch, no release.
reset; setslot qa "2026-11-30 09:45"; lease qa "2026-11-30 09:43" codex "2026-11-30T02:44:00Z"
tick "2026-11-30 10:03"; check "started minute 20: no dispatch" 0 "$(creates)"; check "started minute 20: lease kept" yes "$([ -f "$N/qa.lease" ] && echo yes)"
# Lease not started, automation gone, minute 16 → release and dispatch.
reset; setslot qa "2026-11-30 09:45"; lease qa "2026-11-30 09:47" codex
tick "2026-11-30 10:03"; check "unstarted minute 16: lease released" 1 "$(runs_n lease-unstarted)"; check "unstarted: dispatched again" 1 "$(creates)"
check "unstarted: automation no longer listed is not removed" 0 "$(grep -c '^automations remove' "$T/orca.log")"
# Not started and the automation is still listed → remove it.
reset; setslot qa "2026-11-30 09:45"; lease qa "2026-11-30 09:47" codex
echo '{"result":{"automations":[{"id":"auto-old"}]}}' >"$T/list.json"
tick "2026-11-30 10:03"; check "unstarted still listed: removed" 1 "$(grep -c '^automations remove --id auto-old' "$T/orca.log")"
# Not started but fired (still listed, lastRunAt set: running, forgot to pass <lease>) → no removal, no dispatch, kept until the TTL.
reset; setslot qa "2026-11-30 09:45"; lease qa "2026-11-30 09:43" codex
echo '{"result":{"automations":[{"id":"auto-old","lastRunAt":"2026-11-30T02:43:05Z"}]}}' >"$T/list.json"
tick "2026-11-30 10:03"; check "fired not started: not removed" 0 "$(grep -c '^automations remove' "$T/orca.log")"
check "fired not started: no dispatch" 0 "$(creates)"; check "fired not started: lease kept" yes "$([ -f "$N/qa.lease" ] && echo yes)"
check "fired not started: no lease-unstarted" 0 "$(runs_n lease-unstarted)"
# Fired but Orca skipped it (bot paused), minute 6 → release with lease-skipped, remove the run, not an incident (no lease-unstarted).
reset; setslot qa "2026-11-30 10:00"; lease qa "2026-11-30 09:57" codex
echo '{"result":{"automations":[{"id":"auto-old","lastRunAt":"2026-11-30T02:58:05Z"}]}}' >"$T/list.json"
echo '{"result":{"runs":[{"status":"skipped_unavailable","errorCode":"botPaused"}]}}' >"$T/runs.json"
tick "2026-11-30 10:03"; check "skipped minute 6: lease-skipped release" "1 0" "$(runs_n lease-skipped) $(runs_n lease-unstarted)"
check "skipped: run removed" 1 "$(grep -c '^automations remove --id auto-old' "$T/orca.log")"
check "skipped: lease gone, reason logged" "no 1" "$([ -f "$N/qa.lease" ] && echo yes || echo no) $(grep -c 'skipped_unavailable botPaused' "$runs")"
check "skipped: the old slot is not dispatched again at once" 0 "$(creates)"
# Fired and really running (status not skipped), minute 6 → keep.
reset; setslot qa "2026-11-30 10:00"; lease qa "2026-11-30 09:57" codex
echo '{"result":{"automations":[{"id":"auto-old","lastRunAt":"2026-11-30T02:58:05Z"}]}}' >"$T/list.json"
echo '{"result":{"runs":[{"status":"running"}]}}' >"$T/runs.json"
tick "2026-11-30 10:03"; check "running minute 6: lease kept" "yes 0" "$([ -f "$N/qa.lease" ] && echo yes) $(runs_n lease-skipped)"
# The list read fails → no release under the 15-minute rule.
reset; setslot qa "2026-11-30 09:45"; lease qa "2026-11-30 09:47" codex; echo 'not json' >"$T/list.json"
tick "2026-11-30 10:03"; check "list error: no release, no dispatch" "0 0" "$(runs_n lease-unstarted) $(creates)"
# Lease past its TTL (QA 2 hours).
reset; setslot qa "2026-11-30 09:45"; lease qa "2026-11-30 07:50" codex "2026-11-30T00:51:00Z"
tick "2026-11-30 10:03"; check "past TTL: released" 1 "$(runs_n lease-ttl)"; check "past TTL: dispatched" 1 "$(creates)"
# The lease's model just ran out of limit → release, the next model takes it.
reset; setslot qa "2026-11-30 09:45"; lease qa "2026-11-30 09:50" codex "2026-11-30T02:51:00Z"
FAKE_CODEX=1 tick "2026-11-30 10:03"; check "model out of limit: released" 1 "$(runs_n lease-limited)"
check "model out of limit: opus takes it" yes "$(has "$(created 1)" "--model opus")"
# lease.sh: start marks started, done releases; only when <at> matches the current lease.
reset; lease qa "2026-11-30 09:50" codex; tok="qa:$(at "2026-11-30 09:50")"
"$bin/lease.sh" start "qa:123"; check "lease.sh start with a foreign <at>: untouched" no "$(jq -r 'if .started then "yes" else "no" end' "$N/qa.lease")"
"$bin/lease.sh" start "$tok"; check "lease.sh start" yes "$(jq -r 'if .started then "yes" else "no" end' "$N/qa.lease")"
"$bin/lease.sh" done "qa:123"; check "lease.sh done with a foreign <at>: lease kept, exits 0" "0 yes" "$? $([ -f "$N/qa.lease" ] && echo yes)"
"$bin/lease.sh" done "$tok"; check "lease.sh done" no "$([ -f "$N/qa.lease" ] && echo yes || echo no)"
"$bin/lease.sh" done "khong-co:1"; check "lease.sh done without a lease: exits 0" 0 "$?"
"$bin/lease.sh" done qa 2>/dev/null; check "lease.sh missing <at>: refused" 1 "$?"
# An old run still alive after release does not remove the new run's lease (review #163 item 1).
reset; table "qa|Big Head|QA|codex:gpt-x,opus:opus|high|*/15 * * * *|10|pre-yes.sh|qa|-"
setslot qa "2026-11-30 09:45"; tick "2026-11-30 10:00"; "$bin/lease.sh" start "qa:$(at "2026-11-30 10:00")"
tick "2026-11-30 12:05"; check "TTL: release run A, dispatch B" "1 2" "$(runs_n lease-ttl) $(creates)"
"$bin/lease.sh" done "qa:$(at "2026-11-30 10:00")"; check "A calls done: B's lease stays" "$(at "2026-11-30 12:05")" "$(jq -r .at "$N/qa.lease")"
tick "2026-11-30 12:15"; check "TTL: no third run" 2 "$(creates)"
reset; table "rv|Gilfoyle|Review|fable:claude-fable,codex:gpt-x,opus:opus|high|*/10 * * * *|10|pre-yes.sh|reviewer|-"
setslot rv "2026-11-30 09:50"; tick "2026-11-30 10:00"; "$bin/lease.sh" start "rv:$(at "2026-11-30 10:00")"
FAKE_FABLE=1 tick "2026-11-30 10:05"; FAKE_FABLE=1 tick "2026-11-30 10:10"
check "limit: release A, dispatch B on codex" "1 2 yes" "$(runs_n lease-limited) $(creates) $(has "$(created 2)" "--agent codex")"
"$bin/lease.sh" done "rv:$(at "2026-11-30 10:00")"; FAKE_FABLE=1 tick "2026-11-30 10:20"
check "limit: A calls done, no third run" 2 "$(creates)"

# K8: 4 stations due at once, slot.sh allows 1 per tick → dispatched in turn, waiting stations first, no slot lost.
reset; table "a|Dinesh|A|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-opus|-" \
	"b|Dinesh|B|sonnet:sonnet|medium|*/10 * * * *|10|pre-yes.sh|builder-sonnet|-" \
	"c|Big Head|C|opus:opus|high|*/15 * * * *|10|pre-yes.sh|qa|-" \
	"d|Gilfoyle|D|opus:opus|high|*/10 * * * *|10|pre-yes.sh|reviewer|-"
for k in a b c d; do setslot "$k" "2026-11-30 09:30"; done
for t in 10:00 10:05; do echo 1 >"$T/slots"; tick "2026-11-30 $t"; done
check "K8 two ticks: 2 runs" 2 "$(creates)"
check "K8 tick 1 dispatches a" yes "$(has "$(created 1)" "--name $P · A ·")"; check "K8 tick 2 dispatches b" yes "$(has "$(created 2)" "--name $P · B ·")"
rm -f "$N/a.lease" # a done; a's 10:10 slot is due, but c and d have waited since 10:00
for t in 10:10 10:15 10:20; do echo 1 >"$T/slots"; tick "2026-11-30 $t"; done
check "K8 waiting stations before new ones: c, d, then a" "yes yes yes" "$(has "$(created 3)" "· C ·") $(has "$(created 4)" "· D ·") $(has "$(created 5)" "· A ·")"
check "K8 no station loses its slot" 5 "$(creates)"

# create fails → .slot unchanged, later stations still considered.
reset; table "a|Dinesh|A|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-opus|-" "b|Dinesh|B|opus:opus|high|*/10 * * * *|10|pre-no.sh|builder-sonnet|-"
setslot a "2026-11-30 09:50"; setslot b "2026-11-30 09:50"
FAKE_CREATE_FAIL=1 tick "2026-11-30 10:01"; check "create fails: tick exits 1" 1 "$?"
check "create fails: .slot unchanged" "$(at "2026-11-30 09:50")" "$(cat "$N/a.slot")"
check "create fails: later station still considered" "$(at "2026-11-30 10:00")" "$(cat "$N/b.slot")"
check "create fails: error.log gets stderr" yes "$(grep -q 'station a: automations create returned no id: fake error' "$N/error.log" && echo yes)"
check "create fails: every error.log line has a time" 0 "$(grep -vc '^[0-9]\{4\}-[0-9][0-9]-[0-9][0-9]T' "$N/error.log")"
date -u -v+1d +%FT%TZ >"$T/repo/.git/factory/medic-last"; "$bin/has-medic.sh"; check "has-medic: medic-last newer than the error → exits 1" 1 "$?"
echo "Error: stray line without a time" >>"$N/error.log"; "$bin/has-medic.sh"; check "has-medic: a line without a time does not count" 1 "$?"
rm -f "$T/repo/.git/factory/medic-last"; "$bin/has-medic.sh"; check "has-medic: error newer than medic-last → exits 0" 0 "$?"
tick "2026-11-30 10:06"; check "create fails: the next tick dispatches again" 2 "$(creates)"

# Alarms: a tick failing 3 times alarms once; an unfinished previous tick alarms; the wrapper turns any code other than 1 into 0.
reset; table "a|Dinesh|A|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-opus|-"
rcs=""; for t in 10:00 10:05 10:10; do FACTORY_STATIONS="$T/khong-co.tsv" tick "2026-11-30 $t"; rcs="$rcs$?"; done
check "error in 3 ticks: one alarm" 011 "$rcs"
check "error written to error.log" yes "$(grep -q 'tick.sh failed midway' "$N/error.log" && echo yes)"
reset; at "2026-11-30 09:55" >"$N/begin"; at "2026-11-30 09:50" >"$N/last"
tick "2026-11-30 10:00"; check "previous tick unfinished: alarm" 0 "$?"
reset; tick "2026-11-30 10:00"; check "first tick (no begin yet): no alarm" 1 "$?"
w() { sh -c "\"$1\"; [ \$? -eq 1 ] && exit 1; exit 0"; }
reset; setslot a "2026-11-30 10:00"
TICK_NOW="$(at "2026-11-30 10:01")" w "$bin/tick.sh"; check "wrapper: normal tick → 1" 1 "$?"
w "$bin/khong-co-tick.sh" 2>/dev/null; check "wrapper: tick.sh renamed → 0" 0 "$?"
# paused: no dispatch; after 24 hours alarm once.
reset; touch "$N/paused"; tick "2026-11-30 10:01"; check "paused: no dispatch, exits 1" "1 0" "$? $(creates)"
touch -t 202611280000 "$N/paused"; tick "2026-11-30 10:01"; r1=$?; tick "2026-11-30 10:06"; check "paused over 24 hours: one alarm" "0 1" "$r1 $?"

# --seed: stations without a .slot get the latest slot, no dispatch.
reset; setslot a "2026-11-30 09:00"
TICK_NOW="$(at "2026-11-30 10:03")" "$bin/tick.sh" --seed
check "--seed keeps an existing .slot" "$(at "2026-11-30 09:00")" "$(cat "$N/a.slot")"
rm -f "$N/a.slot"; TICK_NOW="$(at "2026-11-30 10:03")" "$bin/tick.sh" --seed
check "--seed records the latest slot" "$(at "2026-11-30 10:00")" "$(cat "$N/a.slot")"; check "--seed dispatches nothing" 0 "$(creates)"

# The real table: every row has 10 columns, valid keys, cron yields a slot.
real="$src/stations.tsv"
check "real table: every row has 10 columns" 0 "$(grep -v '^#' "$real" | awk -F'\t' 'NF!=10' | wc -l | tr -d ' ')"
check "real table: valid keys" 0 "$(grep -v '^#' "$real" | cut -f1 | grep -c '[^a-z0-9-]')"
reset; FACTORY_STATIONS="$real" TICK_NOW="$(at "2026-11-30 10:03")" "$bin/tick.sh" --seed
check "real table: every station has a slot" "$(grep -vc '^#' "$real")" "$(ls "$N"/*.slot | wc -l | tr -d ' ')"
check "real table: compass Monday 8:30" "$(at "2026-11-30 08:30")" "$(cat "$N/compass.slot")"
check "real table: health Sunday 10:00" "$(at "2026-11-29 10:00")" "$(cat "$N/health.slot")"
check "real table: QA batch 10,15,20" "$(at "2026-11-30 10:00")" "$(cat "$N/qa-batch.slot")"
check "real table: Ship :25/:55 8-23" "$(at "2026-11-30 09:55")" "$(cat "$N/ship.slot")"

[ "$fails" -eq 0 ] && echo "PASS" || { echo "$fails failed"; exit 1; }
