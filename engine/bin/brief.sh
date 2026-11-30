#!/usr/bin/env bash
# Prints exactly what a station run needs to read, instead of the whole PLAYBOOK.md (re-read on every model call):
# RUN.md (+ the line's RUN-line.md), config.sh, the role notes, and the station's PLAYBOOK sections.
# Which sections, and whether AGENTS.md is printed, comes from the line's factory/brief.tsv:
#   <station glob><TAB><regex of "## " headings><TAB><1 = print AGENTS.md, 0 = not>   (first matching row wins)
# Usage: brief.sh <station>   (run inside the run's worktree)
set -euo pipefail
st="${1:?station}"
F="$(cd "$(dirname "$0")/.." && pwd -P)"; R="$(cd "$F/.." && pwd -P)"
sec() { # print every "## …" section of the PLAYBOOK whose heading matches the regex
	awk -v re="$1" '/^## /{p = ($0 ~ re)} p' "$F/PLAYBOOK.md"
}
heads='^## Stages'; agents=1
if [ -f "$F/brief.tsv" ]; then
	while IFS=$'\t' read -r glob re ag; do
		case "$glob" in '' | '#'*) continue ;; esac
		# shellcheck disable=SC2254
		case "$st" in $glob) heads="$re"; agents="${ag:-1}"; break ;; esac
	done <"$F/brief.tsv"
fi
echo "===== factory/RUN.md"; cat "$F/RUN.md"
[ -f "$F/RUN-line.md" ] && { echo; echo "===== factory/RUN-line.md"; cat "$F/RUN-line.md"; }
echo; echo "===== factory/config.sh"; cat "$F/config.sh"
[ -f "$F/roles/$st.md" ] && { echo; echo "===== factory/roles/$st.md"; cat "$F/roles/$st.md"; }
echo; echo "===== factory/PLAYBOOK.md (only the sections of station $st)"; sec "$heads"
if [ "$agents" = 1 ] && [ -f "$R/AGENTS.md" ]; then echo; echo "===== AGENTS.md"; cat "$R/AGENTS.md"
elif [ "$agents" = 1 ]; then echo; echo "(No AGENTS.md at the repo root.)"
else echo; echo "(This station does not change code, so AGENTS.md is not printed; read $R/AGENTS.md if needed.)"; fi
echo; echo "(Team rules and the other sections: factory/PLAYBOOK.md. Read more only when a section above points there.)"
