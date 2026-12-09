"""factory <command> [arguments]: the commands the scheduler, the station scripts and the bots run."""
from __future__ import annotations

import re
import sys
import traceback
import unittest
from pathlib import Path

from . import cleanup, context, lease, runlog, workspace
from .errors import Die, Usage

FACTORY_DIR = Path(__file__).resolve().parent.parent.parent  # <repo>/factory: py/factory/cli.py → py → factory

USAGE = """usage: factory <command> [arguments]
  cleanup [<worktree>...]                           remove finished bot-* worktrees (none given: sweep the old ones)
  config-set <KEY> <value>                          set a value in factory/config.sh
  lease start|done <key>:<at>                       mark this run's lease started, or release it
  log-run <station> <ref> <result> [rounds] [note]   append one line to the run log
  start <station> [<key>:<at>]                      make this run's worktree; print WORKTREE=<path> and the brief
  test                                              run the factory's Python tests"""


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


def _start(args: list[str]) -> int:
	"""RUN.md step 1: the run's worktree and everything the station must read."""
	if not 1 <= len(args) <= 2:
		raise Usage("start <station> [<key>:<at>]")
	workspace.start(context.load(FACTORY_DIR), args[0], args[1] if len(args) > 1 else None)
	return 0


def _cleanup(args: list[str]) -> int:
	"""RUN.md step 5 (with the run's worktree) and the sweep `start` runs (with none)."""
	return cleanup.run(context.load(FACTORY_DIR), args)


def _test(args: list[str]) -> int:
	suite = unittest.defaultTestLoader.discover(str(FACTORY_DIR / "tests"), pattern=args[0] if args else "test_*.py",
		top_level_dir=str(FACTORY_DIR / "tests"))
	result = unittest.TextTestRunner(verbosity=2).run(suite)
	return 0 if result.wasSuccessful() and result.testsRun > 0 else 1


COMMANDS = {"cleanup": _cleanup, "config-set": _config_set, "lease": _lease, "log-run": _log_run, "start": _start,
	"test": _test}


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
			context.load(FACTORY_DIR).log_error(f"{msg}\n{traceback.format_exc().rstrip()}")
		except Exception:
			pass
		return 1
