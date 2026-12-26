#!/usr/bin/env bash
# Installs the factory engine and one line into a git repository, as <repo>/factory/.
#   install.sh [--line <name>] [--force] <path to your repo>
# Code (factory/bin, factory/py, factory/tests, factory/RUN.md) and the line's defaults (factory/defaults) are always replaced by this version.
# The line's own files (config.sh, stations.tsv, PLAYBOOK.md, roles/, brief.tsv, RUN-line.md...) are copied only when
# missing, so your edits survive an update; --force replaces them too, except config.sh, which is never overwritten.
# A fresh config.sh gets FACTORY_REPO, FACTORY_OWNER, FACTORY_BASE and FACTORY_MAIN_CHECKOUT filled in from the repo.
# A line's issue-template.md becomes the repo's .github/ISSUE_TEMPLATE/factory.md when missing; --force keeps yours too.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd -P)"
line=dev force=0 dest=""
while [ $# -gt 0 ]; do
	case "$1" in
	--line) line="${2:?--line needs a name}"; shift 2 ;;
	--force) force=1; shift ;;
	-h | --help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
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

# 0. An install from before the Python port names bash scripts that this version no longer ships. Its stations.tsv,
# PLAYBOOK.md and roles/ (owner files, kept on update) would still call them, so stop before changing anything.
if [ "$force" != 1 ] && [ -f "$f/stations.tsv" ]; then
	stale="$(awk -F'\t' '!/^#/ && NF >= 8 { split($8, w, " "); if (w[1] ~ /\.sh$/) print w[1] }' "$f/stations.tsv" | sort -u |
		while read -r s; do [ -e "$here/engine/bin/$s" ] || [ -e "$src/bin/$s" ] || printf '%s ' "$s"; done)"
	if [ -n "$stale" ]; then
		echo "install.sh: factory/stations.tsv runs scripts this version replaced with factory commands: $stale" >&2
		echo "Rerun with --force to replace stations.tsv, PLAYBOOK.md and roles/ with the line's (config.sh is kept; note your edits to the others first)." >&2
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

# The program's layer of the settings (docs/adr/0002): the line's defaults, never the owner's files.
rm -rf "$f/defaults" && mkdir "$f/defaults"
for name in config.sh stations.tsv roles; do [ ! -e "$src/$name" ] || cp -R "$src/$name" "$f/defaults/"; done

# 2. The line's own files.
fresh_config=0
for item in "$src"/*; do
	name="$(basename "$item")"
	case "$name" in bin | py | tests | issue-template.md) continue ;; esac
	if [ "$name" = config.sh ]; then
		[ -e "$f/config.sh" ] || { cp "$item" "$f/config.sh"; fresh_config=1; }
		continue
	fi
	if [ ! -e "$f/$name" ] || [ "$force" = 1 ]; then rm -rf "${f:?}/$name"; cp -R "$item" "$f/$name"; fi
done

# 3. A fresh config.sh points at this repo.
if [ "$fresh_config" = 1 ]; then
	url="$(git -C "$dest" remote get-url origin 2>/dev/null || true)"
	slug="$(sed -E 's#^(git@github\.com:|https://github\.com/)##; s#\.git$##' <<<"$url")"
	base="$(git -C "$dest" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null | sed 's#^origin/##' || true)"
	set_cfg() { "$f/bin/factory" config-set "$1" "$2"; } # key value
	case "$slug" in */*) set_cfg FACTORY_REPO "$slug"; set_cfg FACTORY_OWNER "${slug%%/*}" ;; esac
	set_cfg FACTORY_BASE "${base:-main}"
	set_cfg FACTORY_MAIN_CHECKOUT "$dest"
fi

rev="$(git -C "$here" rev-parse --short HEAD 2>/dev/null || echo unknown)"
printf 'engine %s\nline %s\n' "$rev" "$line" >"$f/.factory-version"

template="$dest/.github/ISSUE_TEMPLATE/factory.md"
if [ -f "$src/issue-template.md" ] && [ ! -e "$template" ]; then
	mkdir -p "$(dirname "$template")"
	cp "$src/issue-template.md" "$template"
	echo "Created .github/ISSUE_TEMPLATE/factory.md: commit it with factory/."
fi

echo "Installed the factory engine ($rev) and the '$line' line into $f"
[ "$fresh_config" = 1 ] && echo "New factory/config.sh: check every value (FACTORY_REPO, FACTORY_TZ, FACTORY_CHAT_LANGUAGE...)."
cat <<EOF
Next:
  1. Edit factory/config.sh and factory/stations.tsv (bots, models, schedule).
  2. factory/bin/factory test            # the Python tests; then bash factory/tests/<name>-test.sh, each should print PASS
  3. factory/bin/setup-github.sh         # labels (and, for the dev line, the board and digest issue)
     Dev line: then factory/bin/factory setup-gitleaks   # the secret scanner the gate needs, once per clone
  4. Create the bots in Orca and copy their souls from bots/ (docs/INSTALL.md, step 4)
  5. Commit factory/ (dev line: also .github/ISSUE_TEMPLATE/factory.md), then factory/bin/factory setup-bots   # one Nhịp automation, every 5 minutes
     (Windows: Git for Windows and Python 3, then: py -3 -m pip install tzdata; from cmd or PowerShell run factory\bin\factory.cmd)
EOF
