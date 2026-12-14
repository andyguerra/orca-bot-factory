"""has-orca-news: the weekly Improver's precheck (#46). Exit 0 when Orca has a desktop release newer than
$STATE/orca-last-version (no mark: one published in the last 4 weeks), or when upstream/<base> has commits origin/<base>
lacks and its head is not $STATE/upstream-last-sha; else exit 1. The weekly run writes both marks (PLAYBOOK §Improver).
A project with no `upstream` remote has no upstream news. A failed API call or fetch raises: exit 1, logged for the Medic."""
from __future__ import annotations

import os
import re
import subprocess
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from . import clock, host
from .context import Context
from .errors import Usage

if TYPE_CHECKING:
	from .github import Client

ORCA = "stablyai/orca"
DESKTOP = re.compile(r"v(\d+)\.(\d+)\.(\d+)")  # desktop tags; android-v* and anything else are not
LOOKBACK = timedelta(weeks=4)


def version(tag: str) -> tuple[int, ...] | None:
	m = DESKTOP.fullmatch(tag.strip())
	return tuple(int(x) for x in m.groups()) if m else None


def read_mark(ctx: Context, name: str) -> str:
	"""A mark the run wrote, or "" when there is none. PowerShell 5's `>` writes UTF-16 with a BOM, so that is read too."""
	try:
		raw = (ctx.state_dir / name).read_bytes()
	except FileNotFoundError:
		return ""
	return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig").strip()


def orca_news(client: Client, mark: str, now: datetime) -> bool:
	"""The newest page of releases is enough: Orca ships about daily, so the last mark or 4 weeks back is on it."""
	seen = version(mark) if mark else None
	for r in client.json("GET", f"repos/{ORCA}/releases?per_page=100"):
		v = version(str(r.get("tag_name", "")))
		if v is None or r.get("draft") or not r.get("published_at"):
			continue
		if (v > seen) if seen else (clock.parse(r["published_at"]) > now - LOOKBACK):
			return True
	return False


def upstream_news(ctx: Context, mark: str) -> bool:
	root, base = ctx.repo_root, ctx.cfg.get("FACTORY_BASE") or "main"
	if "upstream" not in host.git(root, "remote").stdout.split():
		return False
	subprocess.run(["git", "-C", str(root), "fetch", "-q", "upstream", base], capture_output=True, check=True, timeout=30,
		env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
	head = host.git(root, "rev-parse", f"upstream/{base}", check=True).stdout.strip()
	return head != mark and host.git(root, "merge-base", "--is-ancestor", head, f"origin/{base}").returncode != 0


def run(ctx: Context, client: Client, args: list[str], now: datetime | None = None) -> int:
	if args:
		raise Usage("has-orca-news")
	if orca_news(client, read_mark(ctx, "orca-last-version"), now or clock.now()):
		return 0
	return 0 if upstream_news(ctx, read_mark(ctx, "upstream-last-sha")) else 1
