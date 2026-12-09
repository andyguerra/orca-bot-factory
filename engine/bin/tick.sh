#!/usr/bin/env bash
# Nhịp (#118): the only precheck of the automation "<project> · Nhịp" (every 5 minutes), replacing one automation per station.
# For each station in factory/stations.tsv: a new cron slot → the station's precheck → a machine slot (~/.orca/bin/slot.sh)
# → a one-off run for the station's bot on the right model of its fallback chain (`orca automations create --once`) → lease.
# Exit 1: normal, Nhịp spends no model run. Exit 0: alarm (the Nhịp run reads nhip/error.log and tells the owner),
# at most once an hour. The automation wraps it: `tick.sh; [ $? -eq 1 ] && exit 1; exit 0`, so a missing file or a
# syntax error (any code other than 1) also becomes an alarm.
#   tick.sh --seed   writes .slot = the latest slot for each station that has none (setup-bots.sh calls it when switching to Nhịp,
#                    so a job the old schedule just ran is not dispatched again).
# State in $STATE/nhip/ (not committed): <key>.slot, <key>.lease, <key>.wait, last, begin, alarm-last,
# error.log, paused. Tests: TICK_NOW=<epoch>, FACTORY_STATIONS=<table>, ORCA=<fake orca>, SLOT=<fake slot.sh>;
# test: factory/tests/tick-test.sh
. "$(dirname "$0")/lib.sh"
N="$STATE_DIR/nhip"; mkdir -p "$N"
if [ -z "${TICK_LOCKED:-}" ]; then # one tick at a time; if another tick holds the lock, stop quietly
	w=0; [ "${1:-}" != --seed ] || w=30 # --seed (setup-bots.sh) waits for a running tick to finish
	rc=0; TICK_LOCKED=1 /usr/bin/lockf -k -t "$w" "$N/tick.lock" "$0" "$@" 2>/dev/null || rc=$?
	[ "$rc" -eq 75 ] && exit 1
	exit "$rc"
fi
B="$FACTORY_DIR/bin"; M="$FACTORY_MAIN_CHECKOUT"; P="$(basename "$M")"; TZ_="${FACTORY_TZ:-UTC}"
ORCA="${ORCA:-/Applications/Orca.app/Contents/Resources/bin/orca}"
SLOT="${SLOT:-$HOME/.orca/bin/slot.sh}"
TABLE="${FACTORY_STATIONS:-$FACTORY_DIR/stations.tsv}"
NOW="${TICK_NOW:-$(date +%s)}"
BUDGET="${TICK_BUDGET:-90}" # seconds; stations not reached wait for the next tick (the Nhịp precheck has 120 seconds)
rm -f "$N/.alarm"

err() { echo "$(date -u +%FT%TZ) $*" >>"$N/error.log"; }
alarm() { # reason → error.log; this tick becomes an alarm if none was raised in the last hour
	err "alarm: $*"
	local a; a="$(cat "$N/alarm-last" 2>/dev/null || echo 0)"
	[ $((NOW - a)) -lt 3600 ] || { echo "$NOW" >"$N/alarm-last"; touch "$N/.alarm"; }
}
verdict() { [ -f "$N/.alarm" ] && exit 0; exit 1; }
trap 'err "error $? at tick.sh:$LINENO: $BASH_COMMAND"; alarm "tick.sh failed midway"; verdict' ERR
put() { printf '%s\n' "$2" >"$1.tmp.$$" && mv "$1.tmp.$$" "$1"; } # file content, written as tmp+mv

slots() { # prints "key<TAB>slot": epoch of the latest cron time ≤ NOW (in FACTORY_TZ, searching back 8 days)
	python3 -I - "$NOW" "$TZ_" "$TABLE" <<'PY'
import sys, datetime, zoneinfo
now, tz = int(sys.argv[1]), zoneinfo.ZoneInfo(sys.argv[2])
def field(s, lo, hi):
    out = set()
    for part in s.split(","):
        rng, _, step = part.partition("/")
        if rng == "*": a, b = lo, hi
        elif "-" in rng: a, b = map(int, rng.split("-"))
        else: a = int(rng); b = hi if step else a
        out.update(range(a, b + 1, int(step or 1)))
    return out
for line in open(sys.argv[3], encoding="utf-8"):
    if not line.strip() or line.startswith("#"): continue
    f = line.rstrip("\n").split("\t"); c = f[5].split()
    mi, hr, dom, mon, dow = field(c[0], 0, 59), field(c[1], 0, 23), field(c[2], 1, 31), field(c[3], 1, 12), field(c[4], 0, 7)
    if 7 in dow: dow.add(0)
    t = datetime.datetime.fromtimestamp(now - now % 60, tz)
    for _ in range(8 * 1440):
        if t.minute in mi and t.hour in hr and t.month in mon:
            d, w = t.day in dom, t.isoweekday() % 7 in dow
            if (d or w) if (c[2] != "*" and c[4] != "*") else (d and w):
                print(f"{f[0]}\t{int(t.timestamp())}"); break
        t -= datetime.timedelta(minutes=1)
PY
}
row() { awk -F'\t' -v k="$1" '$1==k' "$TABLE"; }
slot_of() { awk -F'\t' -v k="$1" '$1==k{print $2}' <<<"$SLOTS"; }
ttl_of() { # section → lease minutes: the first matching "<glob>=<minutes>" of FACTORY_LEASE_TTL (config.sh), else 60
	local p
	for p in ${FACTORY_LEASE_TTL:-}; do
		# shellcheck disable=SC2254
		case "$1" in ${p%%=*}) echo "${p#*=}"; return ;; esac
	done
	echo 60
}

SLOTS="$(slots)"
if [ "${1:-}" = --seed ]; then
	while IFS=$'\t' read -r k s; do [ -f "$N/$k.slot" ] || put "$N/$k.slot" "$s"; done <<<"$SLOTS"
	exit 0
fi

if [ -f "$N/paused" ]; then # paused by the owner; after 24 hours remind once
	[ -n "$(find "$N/paused" -mmin +1440)" ] && [ ! -f "$N/paused-told" ] && { touch "$N/paused-told"; alarm "Nhịp paused for over 24 hours ($N/paused)"; }
	verdict
fi
rm -f "$N/paused-told"
# The previous tick started but never finished (hung, or cut by Orca after 120 seconds): alarm. A sleeping machine starts no tick, so no false alarm.
b="$(cat "$N/begin" 2>/dev/null || echo 0)"; l="$(cat "$N/last" 2>/dev/null || echo 0)"
[ "$b" -le "$l" ] || alarm "tick at $(date -r "$b" '+%d/%m %H:%M') did not finish (hung or over the precheck time)"
put "$N/begin" "$NOW"

# A station is due when its slot is newer than its .slot. Stations waiting for a machine slot (.wait holds when the wait began) go first, longest wait
# first; the rest in table order (K8: no station loses the machine slot forever).
newer() { local s; s="$(slot_of "$1")"; [ -n "$s" ] && [ "$s" -gt "$(cat "$N/$1.slot" 2>/dev/null || echo 0)" ]; }
due="$(i=0; while IFS=$'\t' read -r k s; do
	i=$((i + 1)); [ -n "$k" ] || continue
	if newer "$k"; then printf '%s\t%s\t%s\n' "$(cat "$N/$k.wait" 2>/dev/null || echo 9999999999)" "$i" "$k"; else rm -f "$N/$k.wait"; fi
done <<<"$SLOTS" | sort -n -k1,1 -k2,2 | cut -f3 | tr '\n' ' ')"

# Model limits: read once per tick, only when a station is due or a lease exists (lane.sh's rules).
LIM_fable=1 LIM_codex=1
if [ -n "$due" ] || ls "$N"/*.lease >/dev/null 2>&1; then
	"$B/fable-limited.sh" 2>/dev/null && LIM_fable=0
	"$B/codex-limited.sh" 2>/dev/null && LIM_codex=0
fi
limited() { case "$1" in fable) return "$LIM_fable" ;; codex) return "$LIM_codex" ;; *) return 1 ;; esac; }

# Release a lease: (b) past the station's TTL, (c') after 5 minutes, the run fired but Orca skipped it (skipped_*/dispatch_failed, e.g. bot paused):
# release with `lease-skipped`. (c) the run has not started after 15 minutes: not fired (still listed, lastRunAt empty: remove it)
# or no longer listed; fired but not marked started is kept until the TTL. (d) the run's model is out of limit (that run
# died of the limit; the next model takes it this tick). (a) is `factory lease done`.
skipnote=""
LIST="" # "id<TAB>lastRunAt" from automations list, read once; "?" means the read failed (no release under rule c)
for f in "$N"/*.lease; do
	[ -f "$f" ] || continue
	k="$(basename "$f" .lease)"
	at="" id="" model="" started=""
	IFS=$'\t' read -r at id model started < <(jq -r '[.at, .automation_id, .model, (.started // "")] | @tsv' "$f" 2>/dev/null) || true
	case "$at" in '' | *[!0-9]*) rm -f "$f"; err "lease $k broken, released"; continue ;; esac
	ttl="$(ttl_of "$(row "$k" | cut -f9)")"; why=""
	if [ $((NOW - at)) -gt $((ttl * 60)) ]; then why=ttl
	elif [ -z "$started" ] && [ $((NOW - at)) -gt 300 ]; then
		[ -n "$LIST" ] || LIST="$({ "$ORCA" automations list --json | jq -r '.result.automations[] | "\(.id)\t\(.lastRunAt // "")"'; } 2>/dev/null || echo '?')"
		ran="$(awk -F'\t' -v i="$id" '$1==i{print ($2=="" ? "no" : "yes")}' <<<"$LIST")"
		if [ "$LIST" = '?' ]; then :
		elif [ "$ran" = yes ]; then
			# Fired but not started: ask Orca what happened to it. If Orca skipped it (the bot or all of Orca paused, could not
			# dispatch), no session runs: release at once and remove the run, or the station sits idle until the TTL (2–4 hours) after the bot
			# is turned back on. Really running (forgot to pass <lease>) or unreadable: keep until the TTL as before.
			st="$("$ORCA" automations runs --id "$id" --limit 1 --json 2>/dev/null | jq -r '.result.runs[0] | "\(.status // "")\t\(.errorCode // "")"' 2>/dev/null || true)"
			case "${st%%$'\t'*}" in
			skipped_* | dispatch_failed)
				why=skipped; skipnote="${st//$'\t'/ }"
				"$ORCA" automations remove --id "$id" --json >/dev/null 2>&1 || err "could not remove run $id of $k" ;;
			esac
		elif [ $((NOW - at)) -gt 900 ]; then
			why=unstarted
			[ "$ran" != no ] || "$ORCA" automations remove --id "$id" --json >/dev/null 2>&1 || err "could not remove run $id of $k"
		fi
	elif limited "$model"; then why=limited
	fi
	[ -n "$why" ] || continue
	rm -f "$f"; log_run nhip "$k" "lease-$why" 0 "$model $id${skipnote:+ ($skipnote)}"; skipnote=""
done

station() { # one station: precheck → machine slot → create → lease → .slot. Code 3: no machine slot.
	local k="$1" s="$2" bot name chain eff cron grace pre sec task
	IFS=$'\t' read -r k bot name chain eff cron grace pre sec task <<<"$(row "$k")"
	if [ "$pre" != - ]; then
		# shellcheck disable=SC2086
		set -- $pre
		"$B/$1" "${@:2}" >/dev/null 2>&1 || { put "$N/$k.slot" "$s"; rm -f "$N/$k.wait"; return 0; }
	fi
	if [ -x "$SLOT" ] && ! "$SLOT" >/dev/null 2>&1; then
		[ -f "$N/$k.wait" ] || echo "$NOW" >"$N/$k.wait"
		return 3
	fi
	local p l m="" agent=claude chosen=""
	IFS=, read -r -a parts <<<"$chain"
	for p in "${parts[@]}"; do
		l="${p%%:*}" m="${p#*:}"
		{ [ "$p" = "${parts[${#parts[@]}-1]}" ] || ! limited "$l"; } && { chosen="$l"; break; }
	done
	[ "$chosen" = codex ] && agent=codex
	local prompt="Project: $P ($M, GitHub $FACTORY_REPO). Station: $sec. Follow $M/factory/RUN.md."
	[ "$task" = - ] || prompt="$prompt Task for this run: $task."
	prompt="$prompt Lease: $k:$NOW." # the run's own <at>: an old run's `factory lease` never touches a new run's lease
	# The opening command is in the prompt: the run spends no model call just to read RUN.md (`factory start` prints RUN.md too).
	prompt="$prompt Start with this one command; its first line WORKTREE=<path> is this run's worktree, then it prints everything this station must read: $M/factory/bin/factory start $sec $k:$NOW"
	local out id
	out="$("$ORCA" automations create --bot "$bot" --name "$P · $name · $(date -r "$s" '+%d/%m %H:%M')" \
		--agent "$agent" --model "$m" --effort "$eff" --runs-in new --results-to chat --once \
		--by "$(date -u -r $(($(date +%s) + 60)) +%FT%TZ)" --timezone "$TZ_" --prompt "$prompt" --json 2>"$N/create.err" || true)"
	id="$(jq -r '.result.automation.id // empty' <<<"$out" 2>/dev/null || true)"
	if [ -z "$id" ]; then err "station $k: automations create returned no id: $(tr '\n' ' ' <"$N/create.err" | cut -c1-300)"; return 0; fi
	jq -cn --argjson at "$NOW" --argjson slot "$s" --arg id "$id" --arg m "$chosen" \
		'{at:$at, slot:$slot, automation_id:$id, model:$m}' >"$N/$k.lease.tmp" && mv "$N/$k.lease.tmp" "$N/$k.lease"
	put "$N/$k.slot" "$s"; rm -f "$N/$k.wait"
	log_run nhip "$k" dispatched 0 "$chosen $m $id"
}

noslot=0
for k in $due; do
	s="$(slot_of "$k")"
	[ ! -f "$N/$k.lease" ] || continue # the previous run is still going: no duplicate dispatch, .slot unchanged
	grace="$(row "$k" | cut -f7)"
	if [ $((NOW - s)) -gt $((grace * 60)) ]; then
		put "$N/$k.slot" "$s"; rm -f "$N/$k.wait"; log_run nhip "$k" skip-grace 0 "slot $(date -r "$s" '+%d/%m %H:%M')"
		continue
	fi
	[ "$noslot" = 0 ] || { [ -f "$N/$k.wait" ] || echo "$NOW" >"$N/$k.wait"; continue; }
	[ "$SECONDS" -lt "$BUDGET" ] || break
	rc=0
	set +e
	(trap 'err "station $k: error $? at tick.sh:$LINENO: $BASH_COMMAND"; exit 2' ERR; set -e; station "$k" "$s")
	rc=$?; set -e
	case "$rc" in 0) ;; 3) noslot=1 ;; *) alarm "station $k failed (code $rc)" ;; esac
done
put "$N/last" "$NOW"
verdict
