"""The Orca command line as the scheduler and setup-bots (`orca automations ...`), `factory start` (`orca worktree
create`) and `factory cleanup` (`orca worktree show` and `rm`) use it.

Tests replace this class with a fake that has the same methods (engine/tests/fakes.py).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Iterator, NamedTuple

from . import host


class Result(NamedTuple):
	ok: bool            # the command exited 0
	id: str | None      # the automation id in its JSON answer, when it has one
	err: str            # what it wrote to stderr


def walk(o) -> Iterator[dict]:
	"""Every object in a JSON document, outer ones first (jq's `.. | objects`)."""
	if isinstance(o, dict):
		yield o
		for v in o.values():
			yield from walk(v)
	elif isinstance(o, list):
		for v in o:
			yield from walk(v)


def find_id(listing: dict, name: str) -> str:
	"""The id of the first automation called `name` in an `automations list --json` answer, or ""."""
	for o in walk(listing):
		if o.get("name") == name and o.get("id") is not None:
			return str(o["id"])
	return ""


def last_run_at(listing: dict) -> dict[str, str] | None:
	"""id -> lastRunAt ("" when it never ran) for each automation of a list answer; None when it has another shape."""
	try:
		return {str(a["id"]): a.get("lastRunAt") or "" for a in listing["result"]["automations"]}
	except (KeyError, TypeError):
		return None


class Orca:
	def __init__(self, exe: str | None = None):
		self.exe = exe or host.find_orca()

	def run(self, *args: str) -> subprocess.CompletedProcess:
		return subprocess.run([self.exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
			stdin=subprocess.DEVNULL)

	def _json(self, p: subprocess.CompletedProcess):
		try:
			return json.loads(p.stdout)
		except ValueError:
			return None

	def automations(self) -> dict | None:
		"""`orca automations list --json`, or None when it fails or does not answer with a JSON object."""
		p = self.run("automations", "list", "--json")
		d = self._json(p) if p.returncode == 0 else None
		return d if isinstance(d, dict) else None

	def last_run(self, id: str) -> tuple[str, str]:
		"""(status, errorCode) of the automation's latest run; ("", "") when it has none or Orca does not say."""
		p = self.run("automations", "runs", "--id", id, "--limit", "1", "--json")
		try:
			r = self._json(p)["result"]["runs"][0]
			return str(r.get("status") or ""), str(r.get("errorCode") or "")
		except (KeyError, IndexError, TypeError, AttributeError):
			return "", ""

	def create_worktree(self, *, repo: str, base: str, name: str, comment: str) -> tuple[str, str]:
		"""`orca worktree create` (docs/site/content/docs/cli/reference.mdx in github.com/stablyai/orca): (path, "") of the
		new workspace, or ("", why) when Orca refuses. Run from a bot's session, Orca records that bot as its owner."""
		try:
			p = self.run("worktree", "create", "--repo", f"path:{repo}", "--base-branch", base, "--name", name,
				"--comment", comment, "--json")
		except OSError as e:
			return "", f"could not run {self.exe}: {e}"
		d = self._json(p)
		try:
			if p.returncode == 0:
				return str(d["result"]["worktree"]["path"]), ""
		except (KeyError, TypeError):
			pass
		try:
			return "", str(d["error"]["message"])
		except (KeyError, TypeError):
			return "", (p.stderr or p.stdout).strip() or f"exit code {p.returncode}"

	def worktree(self, selector: str) -> dict | None:
		"""`orca worktree show --worktree <selector> --json`: Orca's record of a workspace, with its `path` and the ids of
		its worker workspaces in `childWorktreeIds` (src/cli/workspaces/workspace-format.ts in github.com/stablyai/orca);
		None when Orca does not know it or does not answer."""
		try:
			p = self.run("worktree", "show", "--worktree", selector, "--json")
			d = self._json(p)
			return d["result"]["worktree"] if p.returncode == 0 and isinstance(d["result"]["worktree"], dict) else None
		except (OSError, KeyError, TypeError):
			return None

	def agents(self, path: str) -> list[dict] | None:
		"""The agents `orca worktree ps --json` shows open in the workspace at `path`, each with its `state`; None when
		Orca does not answer or does not list that workspace."""
		try:
			p = self.run("worktree", "ps", "--limit", "500", "--json")
			rows = self._json(p)["result"]["worktrees"] if p.returncode == 0 else []
			want = Path(host.native_path(path))
			for row in rows:
				if Path(host.native_path(row["path"])) == want:
					return list(row.get("agents") or [])
		except (OSError, KeyError, TypeError):
			pass
		return None

	def remove_worktree(self, selector: str) -> str:
		"""`orca worktree rm --worktree <selector> --force --json` (docs/site/content/docs/cli/reference.mdx): "" when Orca
		removed it, else why not. --force as `git worktree remove --force` before it: the caller has already checked the
		workspace is clean and pushed, and, for a worker's workspace, that its agent no longer works there. Without --force
		Orca would not spare a live agent either: it closes the workspace's agent sessions and refuses only when it cannot confirm they stopped
		(src/main/runtime/workspaces/removal/worktree-teardown.ts in github.com/stablyai/orca)."""
		try:
			p = self.run("worktree", "rm", "--worktree", selector, "--force", "--json")
		except OSError as e:
			return f"could not run {self.exe}: {e}"
		if p.returncode == 0:
			return ""
		try:
			return str(self._json(p)["error"]["message"])
		except (KeyError, TypeError):
			return (p.stderr or p.stdout).strip() or f"exit code {p.returncode}"

	def remove(self, id: str) -> bool:
		return self.run("automations", "remove", "--id", id, "--json").returncode == 0

	def disable(self, id: str) -> Result:
		return self._result(self.run("automations", "edit", id, "--disabled", "--json"))

	def create(self, *, bot: str, name: str, agent: str, model: str, effort: str, prompt: str, timezone: str,
			by: str = "", trigger: str = "", precheck: str = "", grace: int | None = None) -> Result:
		"""Create an automation. With `by` it is a one-off run that must start before that time; with `trigger` (a cron
		expression) it is a scheduled one, enabled at once. A `precheck` command gets Orca's 120 seconds."""
		args = ["automations", "create", "--bot", bot, "--name", name, "--agent", agent, "--model", model, "--effort", effort,
			"--runs-in", "new", "--results-to", "chat"]
		args += ["--once", "--by", by] if by else ["--trigger", trigger]
		args += ["--timezone", timezone, *self._gate(precheck, grace)]
		if not by:
			args.append("--enabled")
		return self._result(self.run(*args, "--prompt", prompt, "--json"))

	def edit(self, id: str, *, agent: str, model: str, effort: str, prompt: str, timezone: str,
			trigger: str, precheck: str = "", grace: int | None = None) -> Result:
		args = ["automations", "edit", id, "--prompt", prompt, "--agent", agent, "--model", model, "--effort", effort,
			"--trigger", trigger, "--timezone", timezone, *self._gate(precheck, grace)]
		return self._result(self.run(*args, "--json"))

	@staticmethod
	def _gate(precheck: str, grace: int | None) -> list[str]:
		out = ["--precheck", precheck, "--precheck-timeout", "120"] if precheck else []
		return out + (["--missed-run-grace-minutes", str(grace)] if grace is not None else [])

	def _result(self, p: subprocess.CompletedProcess) -> Result:
		try:
			id = self._json(p)["result"]["automation"]["id"]
		except (KeyError, TypeError):
			id = None
		return Result(p.returncode == 0, None if id is None else str(id), p.stderr or "")
