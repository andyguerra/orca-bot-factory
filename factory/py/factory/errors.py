"""What a command raises to refuse politely: cli.main turns each into a message and an exit code."""
from __future__ import annotations


class Usage(Exception):
	"""The command line is wrong: printed as `usage: factory <message>`, exit 2."""


class Die(Exception):
	"""A refusal the caller should read, not a crash: printed as `factory: <message>`, exit 1, not logged."""
