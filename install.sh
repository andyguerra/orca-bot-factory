#!/usr/bin/env bash
# Installs the factory engine and one line into a git repository, as <repo>/factory/.
#   install.sh [--line <name>] [--force] <path to your repo>
# The program (factory/bin, factory/py, factory/tests, factory/RUN.md and factory/defaults) is always replaced by this version.
# The line's PLAYBOOK.md, brief.tsv, RUN-line.md... are copied when missing, so your edits survive an update; --force replaces them.
# A new project gets .factory/config.sh for its own settings, and `factory settings init` writes yours on this PC
# (~/.orca-bot-factory/projects/<name>/), with the addresses filled in from the repo. An update changes neither.
# A project that still has the old files (factory/config.sh, stations.tsv, project.env, roles/) keeps them, also with --force.
# A line's issue-template.md becomes the repo's .github/ISSUE_TEMPLATE/factory.md when missing; --force keeps yours too.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd -P)"
line=dev force=0 dest=""
while [ $# -gt 0 ]; do
	case "$1" in
	--line) line="${2:?--line needs a name}"; shift 2 ;;
	--force) force=1; shift ;;
	-h | --help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
	-*) echo "install.sh: unknown option $1" >&2; exit 2 ;;
	*) dest="$1"; shift ;;
	esac
done
[ -n "$dest" ] || { echo "usage: install.sh [--line <name>] [--force] <path to your repo>" >&2; exit 2; }
src="$here/lines/$line"
[ -d "$src" ] || { echo "install.sh: no line '$line' (have: $(ls "$here/lines" | tr '\n' ' '))" >&2; exit 2; }
dest="$(cd "$dest" && pwd -P)"
git -C "$dest" rev-parse --git-dir >/dev/null 2>&1 || { echo "install.sh: $dest is not a git repository" >&2; exit 2; }
f="$dest/factory"

old=0; [ ! -f "$f/config.sh" ] || old=1
new=0; [ -e "$f/.factory-version" ] || new=1

# 0. An install from before the Python port names bash scripts that this version no longer ships. Its stations.tsv, which is
# never replaced, would still call them, so stop before changing anything.
if [ -f "$f/stations.tsv" ]; then
	stale="$(awk -F'\t' '!/^#/ && NF >= 8 { split($8, w, " "); if (w[1] ~ /\.sh$/) print w[1] }' "$f/stations.tsv" | sort -u |
		while read -r s; do [ -e "$here/engine/bin/$s" ] || [ -e "$src/bin/$s" ] || printf '%s ' "$s"; done)"
	if [ -n "$stale" ]; then
		echo "install.sh: factory/stations.tsv runs scripts this version replaced with factory commands: $stale" >&2
		echo "Write the new commands in its precheck column ($src/stations.tsv has them), then rerun with --force, which also replaces PLAYBOOK.md (note your edits to it first)." >&2
		exit 2
	fi
fi

mkdir -p "$f/bin" "$f/tests"
rm -f "$f"/bin/*.sh "$f"/bin/*.ps1 "$f"/tests/*.sh "$f"/tests/*.py   # code: a script this version no longer ships must not linger

# 1. Code: engine first, then the line (a line may replace an engine script on purpose).
cp "$here"/engine/bin/*.sh "$here"/engine/bin/*.ps1 "$here/engine/bin/factory" "$here/engine/bin/factory.cmd" "$f/bin/"
rm -rf "$f/py" && cp -R "$here/engine/py" "$f/py"
[ ! -d "$src/py" ] || cp -R "$src"/py/. "$f/py/"   # the line's Python commands: factory/py/line/
find "$f" -name __pycache__ -prune -exec rm -rf {} +   # also what an older engine left in tests/
[ ! -d "$src/bin" ] || cp "$src"/bin/*.sh "$f/bin/"
chmod +x "$f"/bin/*.sh "$f/bin/factory"
cp "$here/engine/RUN.md" "$f/RUN.md"
# Line endings inside factory/, whatever the project's core.autocrlf: every worktree a run checks out must get LF bash and
# Python (bash fails on CRLF) and CRLF batch files (cmd.exe misreads some LF ones).
cat >"$f/.gitattributes" <<'EOF'
*.sh text eol=lf
*.py text eol=lf
bin/factory text eol=lf
*.cmd text eol=crlf
EOF
mkdir -p "$f/spec" && cp "$here"/engine/spec/* "$f/spec/"
cp "$here"/engine/tests/*.sh "$here"/engine/tests/*.py "$f/tests/" 2>/dev/null || true
[ ! -d "$src/tests" ] || cp "$src"/tests/*.sh "$src"/tests/*.py "$f/tests/" 2>/dev/null || true
# The line's shipped copies, for the tests: they must never read the owner's edited ones (#9).
for name in config.sh stations.tsv issue-template.md; do [ ! -f "$src/$name" ] || cp "$src/$name" "$f/tests/shipped-$name"; done

rm -rf "$f/defaults" && mkdir "$f/defaults"
for name in config.sh stations.tsv roles; do [ ! -e "$src/$name" ] || cp -R "$src/$name" "$f/defaults/"; done

# 2. The line's texts.
for item in "$src"/*; do
	name="$(basename "$item")"
	case "$name" in bin | py | tests | issue-template.md | config.sh | stations.tsv | roles) continue ;; esac
	if [ ! -e "$f/$name" ] || [ "$force" = 1 ]; then rm -rf "${f:?}/$name"; cp -R "$item" "$f/$name"; fi
done

rev="$(git -C "$here" rev-parse --short HEAD 2>/dev/null || echo unknown)"
printf 'engine %s\nline %s\n' "$rev" "$line" >"$f/.factory-version"

template="$dest/.github/ISSUE_TEMPLATE/factory.md"
if [ -f "$src/issue-template.md" ] && [ ! -e "$template" ]; then
	mkdir -p "$(dirname "$template")"
	cp "$src/issue-template.md" "$template"
	echo "Created .github/ISSUE_TEMPLATE/factory.md: commit it with factory/."
fi

# 3. The settings: the project's in the repo, the owner's on this PC.
if [ "$new" = 1 ] && [ ! -e "$dest/.factory" ]; then
	mkdir "$dest/.factory"
	cat >"$dest/.factory/config.sh" <<'EOF'
# This project's own settings: lines NAME="value", only where they differ from the program's (factory/defaults/config.sh lists
# them all). They count once they are on the main branch. What is one person's choice (hours, models, time zone) is not here.
# FACTORY_PROJECT_TITLE="My app · Factory"   # the GitHub board and the digest issue
# FACTORY_RUN_APP=""                         # the command that starts the app for QA and review
# FACTORY_RELEASE=""                         # the command that builds and installs a release
EOF
fi

echo "Installed the factory engine ($rev) and the '$line' line into $f"
if [ "$old" = 1 ]; then
	echo "This project still has its settings in factory/ (config.sh, stations.tsv, project.env, roles/). They were left alone and still count."
	echo "To move them to .factory/ and to this PC: docs/INSTALL.md, \"Move an existing project\"."
	exit 0
fi
said="$("$f/bin/factory" settings init)" || { echo "install.sh: the program is installed, but this project is not set up on this PC yet (see above)" >&2; exit 1; }
echo "$said"
case "$said" in *"already, nothing changed"*) exit 0 ;; esac
cat <<EOF
Next:
  1. Your settings on this PC, in the folder above: config.sh (FACTORY_TZ, FACTORY_CHAT_LANGUAGE...) and stations.tsv (bots, models, schedule).
     The project's: .factory/config.sh. factory/bin/factory settings shows them all.
  2. factory/bin/factory test            # the Python tests; then bash factory/tests/<name>-test.sh, each should print PASS
  3. factory/bin/setup-github.sh         # labels (and, for the dev line, the board and digest issue)
     Dev line: then factory/bin/factory setup-gitleaks   # the secret scanner the gate needs, once per clone
  4. Create the bots in Orca and copy their souls from bots/ (docs/INSTALL.md, step 4)
  5. Commit factory/ and .factory/ (dev line: also .github/ISSUE_TEMPLATE/factory.md and tools/dev/verify.sh), then factory/bin/factory setup-bots   # one Nhịp automation, every 5 minutes
     (Windows: Git for Windows and Python 3, then: py -3 -m pip install tzdata; from cmd or PowerShell run factory\bin\factory.cmd)
EOF
