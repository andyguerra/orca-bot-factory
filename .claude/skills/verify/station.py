"""The GitHub side of a station's run, over a fake GitHub: verify.sh's `station` step.
  python -I station.py <installed factory/ dir>
Runs the installed copy's commands through `factory.cli.main`, the entry the launcher calls, in the order a builder and a
reviewer run them, with the tracker and the forge served by the install's own tests/fakegithub.py. Nothing reaches the
network: there is no command-line seam for GitHub, so the adapters are swapped in-process. One line per command:
`ok <command>` or `FAIL <command>: <what was expected>`; exit 1 on the first failure."""
import contextlib
import io
import sys
from pathlib import Path
from unittest import mock

factory_dir = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(factory_dir / "py"), str(factory_dir / "tests")]
sys.dont_write_bytecode = True  # as run.py: no __pycache__ in factory/

from factory import cli, github, notify, trackers  # noqa: E402
from factory.config import Config  # noqa: E402
from fakegithub import FakeGitHub  # noqa: E402

cfg = Config.load(factory_dir)
gh = FakeGitHub(cfg.get("FACTORY_REPO"))
owner = cfg.get("FACTORY_OWNER")


def command(args: str, code: int, *expect: str) -> str:
	"""Run `factory <args>`; fail unless it exits `code` and its stdout holds every `expect`."""
	out, err = io.StringIO(), io.StringIO()
	with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
		got = cli.main(args.split())
	print(f"$ factory {args}\n{out.getvalue()}{err.getvalue()}exit {got}", file=sys.stderr)
	missing = [e for e in expect if e not in out.getvalue()]
	if got != code or missing:
		print(f"FAIL factory {args}: expected exit {code}{' and ' + ', '.join(missing) if missing else ''}, got exit {got}")
		sys.exit(1)
	print(f"ok   factory {args}")
	return out.getvalue()


def labels(n: int, has: str, lacks: str) -> None:
	if has not in gh.labels(n) or lacks in gh.labels(n):
		print(f"FAIL #{n} should carry {has} and not {lacks}; it has {sorted(gh.labels(n))}")
		sys.exit(1)


fake = lambda ctx: github.pair(github.Settings.from_config(ctx.cfg), gh.transport, lambda: gh.token)  # noqa: E731
with mock.patch.object(trackers, "load", fake), mock.patch.object(notify, "needs_human", lambda *a, **k: None), \
		mock.patch.object(notify, "left_needs_human", lambda *a, **k: None), \
		mock.patch.object(notify, "left_idea", lambda *a, **k: None), \
		mock.patch.object(notify, "hand_over", lambda *a, **k: ""), \
		mock.patch.object(notify, "sweep_approvals", lambda *a, **k: None):
	issue = gh.add_issue("verify: a ready task", ["factory:ready", "builder:opus", "size:M"], author=owner)
	command("has-work opus", 0)
	command("claim opus", 0, "MODE=new", f"ISSUE={issue}", "BRANCH=")
	labels(issue, "factory:building", "factory:ready")
	pr = gh.add_pr("verify: a change in review", ["factory:review"], author=owner)
	command("next-pr review", 0, str(pr))
	command(f"still-mine {pr} review review", 0)
	command(f"stage pr {pr} rework verify-sends-it-back", 0)
	labels(pr, "factory:rework", "factory:review")
	command(f"still-mine {pr} review review", 1)
if not gh.calls:
	print("FAIL no request reached the fake GitHub: the commands did not go through trackers.load")
	sys.exit(1)
