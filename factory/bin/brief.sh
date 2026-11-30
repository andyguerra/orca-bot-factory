#!/usr/bin/env bash
# Prints exactly what a station run needs to read, instead of the whole PLAYBOOK.md (~40KB, re-read on every model call):
# RUN.md, config.sh, the role notes, the "Stages" section, the station's PLAYBOOK sections, and "When real use is required" where needed.
# AGENTS.md is printed only for stations that touch code. Usage: brief.sh <station>   (run inside the run's worktree)
set -euo pipefail
st="${1:?station}"
F="$(cd "$(dirname "$0")/.." && pwd -P)"; R="$(cd "$F/.." && pwd -P)"
sec() { # print every "## …" section of the PLAYBOOK whose heading matches the regex
	awk -v re="$1" '/^## /{p = ($0 ~ re)} p' "$F/PLAYBOOK.md"
}
case "$st" in
builder-opus | builder-sonnet) heads='^## (Stages|Builder|When real use is required)'; agents=1 ;;
reviewer) heads='^## (Stages|Reviewer|When real use is required)'; agents=1 ;;
qa) heads='^## (Stages|QA|When real use is required)'; agents=0 ;;
shipper) heads='^## (Stages|Shipper)'; agents=0 ;;
medic) heads='^## (Stages|Medic)'; agents=0 ;;
security) heads='^## (Stages|Security)'; agents=1 ;;
architect) heads='^## (Stages|Architect)'; agents=1 ;;
improver) heads='^## (Stages|Improver)'; agents=0 ;;
jared) heads='^## (Stages|Dev ↔ Marketing)'; agents=0 ;;
navigator) heads='^## (Stages|Navigator|Weekly compass)'; agents=0 ;;
*) heads='^## Stages'; agents=1 ;;
esac
echo "===== factory/RUN.md"; cat "$F/RUN.md"
echo; echo "===== factory/config.sh"; cat "$F/config.sh"
[ -f "$F/roles/$st.md" ] && { echo; echo "===== factory/roles/$st.md"; cat "$F/roles/$st.md"; }
echo; echo "===== factory/PLAYBOOK.md (only the sections of station $st)"; sec "$heads"
if [ "$agents" = 1 ]; then echo; echo "===== AGENTS.md"; cat "$R/AGENTS.md"
else echo; echo "(This station does not change code, so AGENTS.md is not printed; read $R/AGENTS.md if needed.)"; fi
echo; echo "(Team rules and the other sections: factory/PLAYBOOK.md. Read more only when a section above points there.)"
