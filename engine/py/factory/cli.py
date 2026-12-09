"""factory <command> [arguments]: the commands the scheduler, the station scripts and the bots run."""
from __future__ import annotations

import re
import sys
import traceback
import unittest
from datetime import datetime, timezone
from pathlib import Path

from . import context, lease, runlog

FACTORY_DIR = Path(__file__).resolve().parent.parent.parent  # <repo>/factory: py/factory/cli.py → py → factory

USAGE = """usage: factory <command> [arguments]
  config-set <KEY> <value>                          set a value in factory/config.sh
  lease start|done <key>:<at>                       mark this run's lease started, or release it
  log-run <station> <ref> <result> [rounds] [note]   append one line to the run log
  test                                              run the factory's Python tests"""


class Usage(Exception):
	pass


class Die(Exception):
	"""A refusal the caller should read, not a crash: printed as `factory: <message>`, exit 1, not logged."""


def _log_run(args: list[str]) -> int:
	if len(args) < 3 or not all(args[:3]):
		raise Usage("log-run <station> <ref> <result> [rounds] [note]")
	ctx = context.load(FACTORY_DIR)
	runlog.append(ctx, args[0], args[1], args[2], args[3] if len(args) > 3 else "0", args[4] if len(args) > 4 else "")
	return 0


def _config_set(args: list[str]) -> int:
	"""Replace the value of KEY="..." in factory/config.sh (install.sh fills in a fresh config with it)."""
	if len(args) != 2:
		raise Usage("config-set <KEY> <value>")
	key, value = args
	p = FACTORY_DIR / "config.sh"
	text = p.read_text(encoding="utf-8")
	new, n = re.subn(rf'^{re.escape(key)}="[^"]*"', lambda _: f'{key}="{value}"', text, count=1, flags=re.M)
	if n == 0:
		raise Usage(f'config-set: no line {key}="..." in {p}')
	p.write_text(new, encoding="utf-8", newline="\n")
	return 0


def _lease(args: list[str]) -> int:
	"""lease start <key>:<at> marks this run's lease started; lease done <key>:<at> releases it (RUN.md steps 1 and 5)."""
	if len(args) != 2 or args[0] not in ("start", "done"):
		raise Usage("lease start|done <key>:<at>")
	try:
		tok = lease.Token.parse(args[1])
	except lease.BadToken as e:
		raise Die(str(e)) from e
	state = context.load(FACTORY_DIR).state_dir
	(lease.start if args[0] == "start" else lease.done)(state, tok)
	return 0


def _test(args: list[str]) -> int:
	suite = unittest.defaultTestLoader.discover(str(FACTORY_DIR / "tests"), pattern=args[0] if args else "test_*.py",
		top_level_dir=str(FACTORY_DIR / "tests"))
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return 0 if result.wasSuccessful() and result.testsRun > 0 else 1


COMMANDS = {"config-set": _config_set, "lease": _lease, "log-run": _log_run, "test": _test}


def main(argv: list[str]) -> int:
	if not argv or argv[0] in ("-h", "--help") or argv[0] not in COMMANDS:
		print(USAGE, file=sys.stderr)
		return 2
	try:
		return COMMANDS[argv[0]](argv[1:])
	except Usage as e:
		print(f"usage: factory {e}", file=sys.stderr)
		return 2
	except Die as e:
		print(f"factory: {e}", file=sys.stderr)
		return 1
	except Exception as e:  # the boundary: record it where the Medic looks, then fail
		msg = f"factory: {argv[0]} failed: {type(e).__name__}: {e}"
		print(msg, file=sys.stderr)
		try:
			log = context.load(FACTORY_DIR).logs / "errors.log"
			with open(log, "a", encoding="utf-8") as f:
				f.write(f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} {msg}\n{traceback.format_exc()}")
		except Exception:
			pass
		return 1
