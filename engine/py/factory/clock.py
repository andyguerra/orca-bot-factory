"""The factory's timestamps: ISO 8601 in UTC with a Z, to the second, the form the run log, the marks and GitHub use.
They compare correctly as plain strings."""
from __future__ import annotations

from datetime import datetime, timezone

FORMAT = "%Y-%m-%dT%H:%M:%SZ"
EPOCH = "1970-01-01T00:00:00Z"


def now() -> datetime:
	return datetime.now(timezone.utc)


def stamp(t: datetime | None = None) -> str:
	return (t or now()).astimezone(timezone.utc).strftime(FORMAT)


def parse(text: str) -> datetime:
	"""An ISO 8601 UTC time as GitHub and `stamp` write it; ValueError for anything else."""
	return datetime.strptime(text, FORMAT).replace(tzinfo=timezone.utc)
