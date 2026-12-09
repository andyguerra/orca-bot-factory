#!/usr/bin/env bash
# Attaches this project's stations to the Orca Bots team (bots are shared by every project; see PLAYBOOK §The bot team).
# Stations, schedules, models and prechecks live in factory/stations.tsv. Safe to rerun. Two modes (FACTORY_SCHEDULER, config.sh):
#   nhip (default): one automation "<project> · Nhịp" on Laurie whose precheck factory/bin/tick.sh dispatches each station run (#118);
#                    removes old station automations named in the table.
#   stations (the way back, `FACTORY_SCHEDULER=stations factory/bin/setup-bots.sh`): disables and removes Nhịp, removes one-off runs not yet run,
#                    clears leases, then recreates one automation per station (with model fallbacks through factory/bin/lane.sh).
. "$(dirname "$0")/lib.sh"
ORCA="${ORCA:-/Applications/Orca.app/Contents/Resources/bin/orca}"
M="$FACTORY_MAIN_CHECKOUT"; B="$M/factory/bin"; TZ_="${FACTORY_TZ:-UTC}"; P="$(basename "$M")"
MODE="${FACTORY_SCHEDULER:-nhip}"
case "$MODE" in nhip | stations) ;; *) die "FACTORY_SCHEDULER must be nhip or stations" ;; esac
existing="$("$ORCA" automations list --json 2>/dev/null || echo '{}')"
# The machine-wide gate (~/.orca/bin/slot.sh): spaces out run starts, blocks when the machine is overloaded.
# Stations mode: an intraday job that misses its time is skipped (grace 10 minutes); daily/weekly jobs catch up and wait their turn (--wait).
SLOT="$HOME/.orca/bin/slot.sh"
id_of() { echo "$existing" | jq -r --arg n "$1" '[.. | objects | select(.name? == $n) | .id][0] // empty'; }
rm_auto() { # full name
	local id; id="$(id_of "$1")"; [ -n "$id" ] || return 0
	"$ORCA" automations remove --id "$id" --json >/dev/null && echo "removed $1"
}
mk() { # bot name agent model effort trigger grace precheck section task
	local bot="$1" name="$P · $2" agent="$3" model="$4" eff="$5" trig="$6" g="$7" pre="$8" sec="$9" task="${10:-}" pc=() w=""
	local prompt="Project: $P ($M, GitHub $FACTORY_REPO). Station: $sec. Follow $M/factory/RUN.md.${task:+ Task for this run: $task.}"
	prompt="$prompt Start with this one command; its first line WORKTREE=<path> is this run's worktree, then it prints everything this station must read: $M/factory/bin/factory start $sec"
	local id; id="$(echo "$existing" | jq -r --arg n "$name" '[.. | objects | select(.name? == $n) | .id][0] // empty')"
	[ "$g" -le 10 ] || w=" --wait"
	[ -x "$SLOT" ] && pre="$SLOT$w${pre:+ $pre}"
	[ -n "$pre" ] && pc=(--precheck "$pre" --precheck-timeout 120)
	pc+=(--missed-run-grace-minutes "$g")
	if [ -n "$id" ]; then
		"$ORCA" automations edit "$id" --prompt "$prompt" --agent "$agent" --model "$model" --effort "$eff" --trigger "$trig" --timezone "$TZ_" \
			${pc[@]+"${pc[@]}"} --json >/dev/null && echo "updated $name"; return
	fi
	"$ORCA" automations create --bot "$bot" --name "$name" --agent "$agent" --model "$model" --effort "$eff" \
		--runs-in new --results-to chat --trigger "$trig" --timezone "$TZ_" ${pc[@]+"${pc[@]}"} --enabled \
		--prompt "$prompt" --json >/dev/null && echo "created $name"
}
suffix() { case "$1" in codex) echo " (GPT fallback)" ;; opus) echo " (Opus fallback)" ;; *) echo " ($1 fallback)" ;; esac; }
rows() { grep -v '^#' "$FACTORY_DIR/stations.tsv" | grep -v '^$'; }

if [ "$MODE" = nhip ]; then
	# Remove the old station automations first, then turn on Nhịp, so two schedules never dispatch at once.
	while IFS=$'\t' read -r key bot name chain eff cron grace pre sec task; do
		IFS=, read -r -a parts <<<"$chain"; i=0
		for p in "${parts[@]}"; do
			n="$name"; [ "$i" = 0 ] || n="$name$(suffix "${p%%:*}")"
			rm_auto "$P · $n"; i=$((i + 1))
		done
	done < <(rows)
	"$B/tick.sh" --seed # stations without a .slot get the latest slot: a job the old schedule just ran is not dispatched again
	name="$P · Nhịp"; id="$(id_of "$name")"
	prompt="Nhịp alarm run ($P). Read the last 20 lines of $STATE_DIR/nhip/error.log if it exists; if not, report \"the Nhịp precheck could not run\", with the output of \`git -C $M branch --show-current\` and the path to $B/tick.sh. Send the owner 3 lines in ${FACTORY_CHAT_LANGUAGE:-English}: what happened, since when, what to do. Change nothing."
	pc=(--precheck "\"$B/tick.sh\"; [ \$? -eq 1 ] && exit 1; exit 0" --precheck-timeout 120 --missed-run-grace-minutes 10)
	if [ -n "$id" ]; then
		"$ORCA" automations edit "$id" --prompt "$prompt" --agent claude --model sonnet --effort low --trigger "*/5 * * * *" \
			--timezone "$TZ_" "${pc[@]}" --json >/dev/null && echo "updated $name"
	else
		"$ORCA" automations create --bot Laurie --name "$name" --agent claude --model sonnet --effort low --runs-in new \
			--results-to chat --trigger "*/5 * * * *" --timezone "$TZ_" "${pc[@]}" --enabled --prompt "$prompt" --json >/dev/null &&
			echo "created $name"
	fi
	exit 0
fi

# stations: disable and remove Nhịp → remove one-off runs "<project> · <station> · dd/mm HH:MM" not yet run → clear leases → recreate each station.
id="$(id_of "$P · Nhịp")"
[ -z "$id" ] || { "$ORCA" automations edit "$id" --disabled --json >/dev/null; rm_auto "$P · Nhịp"; }
echo "$existing" | jq -r --arg p "$P · " '.. | objects | select(.once? != null and (.name? // "" | startswith($p))
	and (.name | test(" · [0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2}$")) and (.lastRunAt == null)) | .id' |
	while read -r id; do "$ORCA" automations remove --id "$id" --json >/dev/null && echo "removed pending run $id"; done
rm -f "$STATE_DIR"/nhip/*.lease
while IFS=$'\t' read -r key bot name chain eff cron grace pre sec task; do
	IFS=, read -r -a parts <<<"$chain"; labels=""
	for p in "${parts[@]}"; do labels="${labels:+$labels,}${p%%:*}"; done
	[ "$pre" = - ] && pre="" || pre="$B/$pre"
	[ "$task" = - ] && task=""
	i=0
	for p in "${parts[@]}"; do
		l="${p%%:*}" m="${p#*:}" a=claude n="$name" c="$pre"
		[ "$l" = codex ] && a=codex
		[ "$i" = 0 ] || n="$name$(suffix "$l")"
		[ "${#parts[@]}" = 1 ] || c="$B/lane.sh $labels $l${pre:+ $pre}"
		mk "$bot" "$n" "$a" "$m" "$eff" "$cron" "$grace" "$c" "$sec" "$task"
		i=$((i + 1))
	done
done < <(rows)
