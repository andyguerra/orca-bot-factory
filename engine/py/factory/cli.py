"""factory <command> [arguments]: the commands the scheduler, the station scripts and the bots run."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
from pathlib import Path

from . import cleanup, context, has_improve, has_orca_news, host, improver_mark, label, lease, limits, notify, runlog, settings, setup_bots, stage, status, tick, workspace
from .config import ConfigError
from .errors import Die, Usage
from .orca import Orca

FACTORY_DIR = Path(__file__).resolve().parent.parent.parent  # <repo>/factory: py/factory/cli.py → py → factory

USAGE = """usage: factory <command> [arguments]
  cleanup [<worktree>...]                           remove finished bot-* worktrees (none given: sweep the old ones)
  config-set <KEY> <value>                          set a value in factory/config.sh
  has-improve                                       exit 0 when the Improver has feedback or an incident to look at (its precheck)
  has-orca-news                                     exit 0 when Orca has a new desktop release or new upstream commits (the weekly Improver's precheck)
  improver-mark [begin]                             begin: record the Improver run's start; without it: make that the mark has-improve reads
  label [pr] <id> +label -label ...                 add and remove labels on an item (pr: on a change); stage changes go through stage
  lane <chain> <model> [precheck command...]        run the precheck when it is this model's turn along the chain (exit 1: not its turn)
  lease start|done <key>:<at>                       mark this run's lease started, or release it
  limited codex|fable                               exit 0 when that model is out of limit
  log-error <message>                               append one line to errors.log, where the Medic looks
  log-run <station> <ref> <result> [rounds] [note]   append one line to the run log
  notify "<title>" "<text>"                         a desktop alert with sound for the owner (never fails the caller)
  pause                                             pause the Nhịp scheduler; resume undoes it
  resume                                            resume the Nhịp scheduler after pause
  settings [<project>] [--json|--shell]             each setting's value and where it comes from; --shell: lines a script can eval
  settings check <file>                             check a config.sh: exit 1 with one "line N: problem" per line
  setup-bots                                        create or update the Orca automation that runs the scheduler (FACTORY_SCHEDULER)
  stage issue|pr <id> <stage> [reason]              move an item or a change to a stage; the reason is commented and logged
  start <station> [<key>:<at>]                      make this run's worktree; print WORKTREE=<path> and the brief
  stations check <file>                             check a station table: exit 1 with one "line N: problem" per line
  status --json                                     the line, scheduler, its automations, pause, last tick and stations as JSON
  test                                              run the factory's Python tests
  tick [--seed]                                     one scheduler tick: exit 1 normal, 0 alarm; --seed only records the current slots"""


def _line():
	"""The installed line's own commands: its `line` package (factory/py/line), or None when the line ships no Python."""
	return importlib.import_module("line") if importlib.util.find_spec("line") else None


def _find(name: str):
	"""A command of the engine, else of the line."""
	if name in COMMANDS:
		return COMMANDS[name]
	line = _line()
	return line.COMMANDS.get(name) if line else None


def usage() -> str:
	line = _line()
	return USAGE + (f"\n{line.USAGE}" if line else "")


def _log_error(args: list[str]) -> int:
	if len(args) != 1 or not args[0]:
		raise Usage("log-error <message>")
	context.place(FACTORY_DIR).log_error(args[0])
	return 0


def _log_run(args: list[str]) -> int:
	if len(args) < 3 or not all(args[:3]):
		raise Usage("log-run <station> <ref> <result> [rounds] [note]")
	runlog.append(context.place(FACTORY_DIR), args[0], args[1], args[2], args[3] if len(args) > 3 else "0", args[4] if len(args) > 4 else "")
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
	state = context.place(FACTORY_DIR).state_dir
	if args[0] == "start":
		lease.start(state, tok, session=os.environ.get(lease.SESSION_ENV, ""))
	else:
		lease.done(state, tok)
	return 0


def _tick(args: list[str]) -> int:
	"""One tick of the scheduler. The automation's precheck treats exit 1 as normal and 0 as an alarm. Settings that cannot
	be used alarm once per reason (tick.settings_broken). A failure before the tick has a state folder (no git repo) alarms at
	most once an hour: its hour is kept in the temp folder, one stamp per factory folder."""
	if args not in ([], ["--seed"]):
		raise Usage("tick [--seed]")
	try:
		at = context.place(FACTORY_DIR)
		try:
			ctx = context.with_settings(at)
			ctx.cfg.require_addresses()
		except ConfigError as e:
			print(f"factory: nothing starts: {e}", file=sys.stderr)
			return tick.settings_broken(at, str(e))
		tick.settings_read(at)
		return tick.Tick(ctx, tick.real_deps(ctx)).run(seed=bool(args))
	except Exception as e:
		print(f"factory: tick failed: {type(e).__name__}: {e}", file=sys.stderr)
		now = int(os.environ.get("TICK_NOW") or time.time())
		key = hashlib.sha1(str(FACTORY_DIR).encode()).hexdigest()[:12]
		stamp = Path(tempfile.gettempdir()) / f"factory-tick-alarm-{key}"
		try:
			if now - int(stamp.read_text()) < 3600:
				return 1
		except (OSError, ValueError):
			pass
		host.write_atomic(stamp, str(now))
		return 0


def _probe_min() -> int:
	return context.load(FACTORY_DIR).cfg.int("FACTORY_CODEX_PROBE_MIN")


def _limited(args: list[str]) -> int:
	"""Exit 0 when the model is out of limit, 1 when usable; the reason goes to stderr."""
	if len(args) != 1 or args[0] not in limits.CHECKS:
		raise Usage("limited codex|fable")
	limited, why = limits.CHECKS[args[0]](_probe_min())
	print(why, file=sys.stderr)
	return 0 if limited else 1


def _lane(args: list[str]) -> int:
	"""A station's precheck on one model of a fallback chain. Exit 1: not this model's turn, 2: it is not in the chain,
	else the exit code of the precheck command (a .sh script runs with Git's bash)."""
	if len(args) < 2:
		raise Usage("lane <chain> <model> [precheck command...]")
	chain, mine, *cmd = args
	probe = _probe_min()
	rc = limits.lane_turn(chain, mine, lambda label: label in limits.CHECKS and limits.CHECKS[label](probe)[0])
	if rc or not cmd:
		return rc
	if cmd[0].endswith(".sh"):
		cmd = [host.find_bash(), *cmd]
	return subprocess.run(cmd).returncode


def _setup_bots(args: list[str]) -> int:
	if args:
		raise Usage("setup-bots")
	ctx = context.load(FACTORY_DIR)
	try:
		setup_bots.run(ctx, Orca(), tick.Tick(ctx, tick.real_deps(ctx)).seed)
	except (setup_bots.SetupError, tick.TickError) as e:
		raise Die(str(e)) from e
	return 0


def _status(args: list[str]) -> int:
	if args != ["--json"]:
		raise Usage("status --json")
	print(json.dumps(status.status(context.load(FACTORY_DIR), Orca())))
	return 0


def _pause(resume: bool):
	def command(args: list[str]) -> int:
		if args:
			raise Usage("resume" if resume else "pause")
		(status.resume if resume else status.pause)(context.place(FACTORY_DIR))
		return 0
	return command


def _stations(args: list[str]) -> int:
	if len(args) != 2 or args[0] != "check":
		raise Usage("stations check <file>")
	try:
		problems = status.check_stations(Path(args[1]), FACTORY_DIR / "bin", _find)
	except OSError as e:
		raise Die(f"cannot read {args[1]}: {e.strerror}") from e
	for p in problems:
		print(p)
	return 1 if problems else 0


def _settings(args: list[str]) -> int:
	return settings.run(FACTORY_DIR, args)


def _start(args: list[str]) -> int:
	"""RUN.md step 1: the run's worktree and everything the station must read."""
	if not 1 <= len(args) <= 2:
		raise Usage("start <station> [<key>:<at>]")
	workspace.start(context.load(FACTORY_DIR), args[0], args[1] if len(args) > 1 else None)
	return 0


def _cleanup(args: list[str]) -> int:
	"""RUN.md step 5 (with the run's worktree) and the sweep `start` runs (with none)."""
	return cleanup.run(context.load(FACTORY_DIR), args)


def _ported(module):
	"""A command that talks to the tracker and the forge: `module.run(ctx, tracker, forge, args)`."""
	def command(args: list[str]) -> int:
		from . import trackers
		ctx = context.load(FACTORY_DIR)
		tracker, forge = trackers.load(ctx)
		return module.run(ctx, tracker, forge, args)
	return command


def _has_orca_news(args: list[str]) -> int:
	from . import github
	return has_orca_news.run(context.load(FACTORY_DIR), github.Client(), args)


def _improver_mark(args: list[str]) -> int:
	return improver_mark.run(context.load(FACTORY_DIR), args)


def run_tests(tests: Path, pattern: str, stream=None) -> int:
	"""Runs the tests; the last line names every failed one, so a caller keeping only the tail still knows which (#16)."""
	stream = stream or sys.stderr
	stdout = sys.stdout
	from unittest import mock  # here: it is slow to import, and every command imports this module
	with tempfile.TemporaryDirectory(prefix="factory-home-") as empty, mock.patch.dict(os.environ, {"FACTORY_HOME": empty}):  # never the owner's folder
		suite = unittest.defaultTestLoader.discover(str(tests), pattern=pattern, top_level_dir=str(tests))
		result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
	failed = [t.id() for t, _ in result.failures + result.errors]
	if sys.stdout is not stdout:  # a redirect left behind, as #55's racing threads did, would swallow later output
		sys.stdout = stdout
		failed.append("a test left sys.stdout replaced")
	if failed:
		print(f"factory test: {len(failed)} failed: {', '.join(failed)}", file=stream)
	return 0 if not failed and result.wasSuccessful() and result.testsRun > 0 else 1


def _test(args: list[str]) -> int:
	return run_tests(FACTORY_DIR / "tests", args[0] if args else "test_*.py")


COMMANDS = {"cleanup": _cleanup, "config-set": _config_set, "has-improve": _ported(has_improve),
	"has-orca-news": _has_orca_news, "improver-mark": _improver_mark, "label": _ported(label), "lane": _lane, "lease": _lease, "limited": _limited,
	"log-error": _log_error, "log-run": _log_run, "notify": notify.run, "pause": _pause(False), "resume": _pause(True), "settings": _settings, "setup-bots": _setup_bots,
	"stage": _ported(stage), "start": _start, "stations": _stations, "status": _status, "test": _test, "tick": _tick}


def main(argv: list[str]) -> int:
	command = _find(argv[0]) if argv else None
	if command is None:
		print(usage(), file=sys.stderr)
		return 2
	try:
		return command(argv[1:])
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
			context.place(FACTORY_DIR).log_error(f"{msg}\n{traceback.format_exc().rstrip()}")
		except Exception:
			pass
		return 1
