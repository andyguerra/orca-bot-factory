"""Which tracker and forge a factory install uses: FACTORY_TRACKER in factory/config.sh (default github)."""
from __future__ import annotations

from . import github
from .context import Context
from .errors import Die
from .ports import Forge, Tracker


def load(ctx: Context) -> tuple[Tracker, Forge]:
	name = ctx.cfg.get("FACTORY_TRACKER") or "github"
	if name == "github":
		return github.pair(github.Settings.from_config(ctx.cfg))
	raise Die(f"FACTORY_TRACKER must be github, not {name!r}")
