#!/usr/bin/env bash
# Real-use evidence for QA and the Reviewer: screenshots and video of the app window, pushed to the repo to embed in the PR.
#   evidence.sh shot  <pr> <role> <name> [app]   capture the app window -> <name>.jpg
#   evidence.sh start <pr> <role> <name> [app]   start recording (in the background)
#   evidence.sh stop  <pr> <role>               stop recording -> <name>.mp4 + <name>.gif
#   evidence.sh publish <pr> <role>             pushes to branch $FACTORY_EVIDENCE_BRANCH, prints the raw URL to embed
# role: qa | review. Captures use `orca computer` (it does not take the owner's mouse or keyboard).
. "$(dirname "$0")/lib.sh"
ORCA="${ORCA:-/Applications/Orca.app/Contents/Resources/bin/orca}"
cmd="${1:?shot|start|stop|publish}"; pr="${2:?pr}"; role="${3:?role}"
dir="$STATE_DIR/evidence/pr-$pr/$role"; mkdir -p "$dir"
grab() { # app out.jpg
	local p; p="$("$ORCA" computer get-app-state --app "$1" --max-elements 1 --screenshot-format jpeg --screenshot-max-edge 1280 --json 2>/dev/null | jq -r '.result.screenshot.path // empty')"
	[ -n "$p" ] && [ -f "$p" ] && cp "$p" "$2"
}
case "$cmd" in
shot)
	name="${4:?name}"; grab "${5:-$FACTORY_APP}" "$dir/$name.jpg" || die "could not capture the ${5:-$FACTORY_APP} window"
	echo "$dir/$name.jpg" ;;
start)
	name="${4:?name}"; app="${5:-$FACTORY_APP}"; [ -f "$dir/.rec.pid" ] && die "already recording; run stop first"
	fr="$dir/.frames-$name"; rm -rf "$fr"; mkdir -p "$fr"; echo "$name" >"$dir/.rec.name"
	( i=0; while :; do i=$((i+1)); grab "$app" "$fr/$(printf %05d $i).jpg" || sleep 0.3; [ "$i" -ge 1200 ] && break; done ) >/dev/null 2>&1 &
	echo $! >"$dir/.rec.pid"; echo "recording $name (up to ~12 minutes)" ;;
stop)
	[ -f "$dir/.rec.pid" ] || die "no recording in progress"
	kill "$(cat "$dir/.rec.pid")" 2>/dev/null || true; rm -f "$dir/.rec.pid"; sleep 0.5
	name="$(cat "$dir/.rec.name")"; fr="$dir/.frames-$name"
	n="$(ls "$fr" | wc -l | tr -d ' ')"; [ "$n" -gt 0 ] || die "no frames"
	# frames in order, ~1.7 real frames per second -> plays back at real speed
	ffmpeg -v error -y -framerate 1.7 -pattern_type glob -i "$fr/*.jpg" -vf "scale='min(1280,iw)':-2" -pix_fmt yuv420p "$dir/$name.mp4"
	ffmpeg -v error -y -framerate 1.7 -pattern_type glob -i "$fr/*.jpg" -vf "fps=3,scale=640:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors=96[p];[b][p]paletteuse" "$dir/$name.gif"
	rm -rf "$fr" "$dir/.rec.name"; echo "$dir/$name.mp4 $dir/$name.gif ($n khung)" ;;
publish)
	ev="$STATE_DIR/evidence-wt"; br="$FACTORY_EVIDENCE_BRANCH"
	if [ ! -d "$ev" ]; then
		if git ls-remote --exit-code --heads origin "$br" >/dev/null 2>&1; then git fetch -q origin "$br"; git worktree add -q "$ev" "origin/$br" --detach
		else git worktree add -q --detach "$ev" && git -C "$ev" checkout -q --orphan "$br" && git -C "$ev" rm -rfq . ; fi
	fi
	git -C "$ev" fetch -q origin "$br" 2>/dev/null && git -C "$ev" reset -q --hard "origin/$br" 2>/dev/null || true
	dest="pr-$pr/$role/$(date +%Y%m%d-%H%M)"; mkdir -p "$ev/$dest"
	find "$dir" -maxdepth 1 -type f \( -name '*.jpg' -o -name '*.png' -o -name '*.gif' -o -name '*.mp4' \) -exec mv {} "$ev/$dest/" \;
	git -C "$ev" add -A "$dest" && git -C "$ev" -c user.name=factory -c user.email=factory@localhost commit -qm "evidence: PR #$pr $role" && git -C "$ev" push -q origin "HEAD:refs/heads/$br"
	echo "https://github.com/$FACTORY_REPO/blob/$br/$dest"
	ls "$ev/$dest" ;;
*) die "invalid command: $cmd" ;;
esac
