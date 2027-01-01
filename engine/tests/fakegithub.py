"""An in-memory GitHub REST server for the adapters' tests: issues and pull requests (one number space, like GitHub),
labels, comments, assignees, commit statuses, merges, ref deletes, Project mutations, and Link-header pagination.

`FakeGitHub.transport` is what `factory.github.Client` calls in place of the network, so the real adapters run over it
with no sockets. A request is answered the way GitHub answers it (404 for a label that is not on the item, 409 for a
merge of a stale sha, newest-first lists), so a test that passes here is not leaning on a convenience the real API lacks.
"""
from __future__ import annotations

import dataclasses
import hashlib
import http.client
import json
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable
from unittest import mock

from factory import github, notify
from factory.ports import Unverified
from factorytest import TempRepo

TOKEN = "test-token"
CONFIG = """FACTORY_REPO="acme/app"
FACTORY_OWNER="acme"
FACTORY_STATUS_CONTEXT="factory/checks"
FACTORY_STAGES="idea design arch ready building review rework qa approved needs-human"
FACTORY_PR_CLEAR_OFF_NEEDS_HUMAN="qa:needs-mouse"
FACTORY_WIP_OPUS=1
FACTORY_WIP_SONNET=1
FACTORY_PROJECT_ID=""
FACTORY_STATUS_FIELD_ID=""
FACTORY_DIGEST_ISSUE=""
FACTORY_LIAISON_ISSUE=""
FACTORY_TRACKER=""
"""


def not_json(raw: bytes) -> bytes:
	return b"<html>502</html>"


def no_user(raw: bytes) -> bytes:
	rows = json.loads(raw)
	del rows[-1]["user"]
	return json.dumps(rows).encode()


def cut_off(raw: bytes) -> bytes:
	raise http.client.IncompleteRead(raw[:10], len(raw) - 10)


class FakeGitHub:
	def __init__(self, repo: str = "acme/app", page_size: int = 100, latency: float = 0.0):
		self.repo = repo
		self.page_size = page_size      # the most items a page holds, whatever per_page asks for
		self.latency = latency          # seconds a list request takes: widens the window two parallel callers race in
		self.token = TOKEN
		self.signed_out = False
		self.actor = "factory-bot"      # who comments and statuses come from
		self.items: dict[int, dict] = {}
		self.statuses: dict[str, list[dict]] = {}
		self.check_runs: dict[str, list[dict]] = {}  # sha -> what the rollup shows of its check runs
		self.protected: list[str] = []  # the names of the checks every branch requires
		self.branches: set[str] = set()
		self.deleted_branches: list[str] = []
		self.graphql: list[dict] = []   # the bodies of /graphql requests
		self.graphql_errors = False
		self.calls: list[tuple[str, str]] = []  # (method, path and query) of every request, in order
		self._rules: list[list] = []
		self._spoiled: dict[tuple[str, str], Callable[[bytes], bytes]] = {}
		self._tick = 0
		self._status_id = 0
		self._lock = threading.RLock()

	# --- building the world ---

	def _now(self) -> str:
		self._tick += 1
		return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(1_700_000_000 + self._tick))

	def _number(self, number: int | None) -> int:
		return number or max(self.items, default=0) + 1

	def add_issue(self, title: str = "", labels=(), body: str = "", author: str | None = "acme", state: str = "open",
			number: int | None = None) -> int:
		with self._lock:
			n = self._number(number)
			self.items[n] = {"number": n, "pr": False, "title": title or f"Task {n}", "body": body, "state": state,
				"labels": list(labels), "user": author, "assignees": [], "comments": [],
				"created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(1_600_000_000 + n * 10))}  # GitHub numbers rise with time
			self.items[n]["updated_at"] = self.items[n]["created_at"]
			return n

	def add_pr(self, title: str = "", labels=(), body: str = "", branch: str | None = None, sha: str | None = None,
			author: str | None = "acme", state: str = "open", number: int | None = None, mergeable: bool = True,
			merged_at: str | None = None, closes=(), files=("work.txt",), base: str = "main") -> int:
		"""`files`: the paths it changes, or GitHub's whole row for one. `closes`: GitHub's list of what the merge closes, whatever the body says: 13, or "acme/other#13" for another repository."""
		with self._lock:
			n = self.add_issue(title, labels, body, author, state, number)
			self.items[n]["title"] = title or f"PR {n}"
			branch = branch or f"factory/{n}-work"
			self.items[n].update(pr=True, base=base, head_ref=branch, head_sha=sha or self.new_sha(n), mergeable=mergeable, merged_at=merged_at,
				closes=list(closes), files=[f if isinstance(f, dict) else {"filename": f, "status": "modified"} for f in files])
			if merged_at:
				self.items[n]["updated_at"] = merged_at  # a merge is the PR's last update
			self.branches.add(branch)
			return n

	def new_sha(self, seed: object = "") -> str:
		self._tick += 1
		return hashlib.sha1(f"{seed}-{self._tick}".encode()).hexdigest()

	def push(self, n: int) -> str:
		"""A new commit on the PR's branch: its HEAD moves."""
		with self._lock:
			self.items[n]["head_sha"] = self.new_sha(n)
			return self.items[n]["head_sha"]

	def labels(self, n: int) -> set[str]:
		return set(self.items[n]["labels"])

	def comments(self, n: int) -> list[str]:
		return [c["body"] for c in self.items[n]["comments"]]

	def add_comment(self, n: int, body: str, author: str | None = "factory-bot") -> None:
		with self._lock:
			self.items[n]["comments"].append({"user": author, "body": body, "created_at": self._now()})

	def add_status(self, sha: str, state: str, context: str = "factory/checks") -> None:
		with self._lock:
			rows = self.statuses.setdefault(sha, [])
			self._status_id += 1
			rows.append({"id": self._status_id, "state": state, "context": context, "description": "",
				"created_at": self._now()})

	def add_check_run(self, sha: str, name: str, conclusion: str | None = "SUCCESS", required: bool = True) -> None:
		"""A check run on the commit, still running when it has no conclusion. `required`: GitHub's own mark on it."""
		with self._lock:
			self.check_runs.setdefault(sha, []).append({"name": name, "status": "COMPLETED" if conclusion else "IN_PROGRESS",
				"conclusion": conclusion, "isRequired": required})

	def fail(self, method: str, contains: str, status: int = 503, times: int | None = None) -> None:
		"""Answer a matching request with `status`, the next `times` of them (None: every one)."""
		self._rules.append([method, contains, status, times])

	def spoil(self, method: str, path: str, how: Callable[[bytes], bytes]) -> None:
		self._spoiled[method, f"/repos/{self.repo}/{path}"] = how

	def called(self, method: str, contains: str = "") -> list[str]:
		return [p for m, p in self.calls if m == method and contains in p]

	# --- the transport ---

	def transport(self, method: str, url: str, headers, body: bytes | None):
		parts = urllib.parse.urlsplit(url)
		query = urllib.parse.parse_qsl(parts.query)
		if self.latency and method == "GET" and re.search(r"/(issues|pulls)$", parts.path):
			time.sleep(self.latency)
		with self._lock:
			self.calls.append((method, parts.path.lstrip("/") + (f"?{parts.query}" if parts.query else "")))
			status, extra, obj = self._answer(method, parts.path, query, headers, json.loads(body) if body else None)
		raw = json.dumps(obj).encode()
		how = self._spoiled.get((method, parts.path))
		return status, {"Content-Type": "application/json", **extra}, how(raw) if how else raw

	def _answer(self, method, path, query, headers, body):
		if self.signed_out or headers.get("Authorization") != f"Bearer {self.token}":
			return 401, {}, {"message": "Bad credentials"}
		for rule in self._rules:
			if rule[0] == method and rule[1] in path and rule[3] != 0:
				if rule[3] is not None:
					rule[3] -= 1
				return rule[2], {}, {"message": "injected failure"}
		segs = [urllib.parse.unquote(s) for s in path.strip("/").split("/")]
		if segs == ["graphql"] and method == "POST":
			return self._graphql(body)
		if segs == ["user"] and method == "GET":
			return 200, {}, {"login": self.actor}
		if segs[:3] != ["repos", *self.repo.split("/")]:
			return 404, {}, {"message": "Not Found"}
		route = segs[3:]
		q = dict(query)
		try:
			return self._route(method, route, q, query, path, body)
		except KeyError:
			return 404, {}, {"message": "Not Found"}

	def _route(self, method, r, q, query, path, body):
		if r == ["issues"] and method == "GET":
			return self._list(self._issues(q), query, path)
		if r == ["pulls"] and method == "GET":
			return self._list(self._pulls(q), query, path)
		if r == ["pulls"] and method == "POST":
			return self._open_pr(body)
		if r == ["issues"] and method == "POST":
			n = self.add_issue(body["title"], body.get("labels", ()), body.get("body", ""), self.actor)
			return 201, {}, self._issue(self.items[n])
		if len(r) >= 2 and r[0] in ("issues", "pulls"):
			it = self.items[int(r[1])]
			if r[0] == "pulls" and not it["pr"]:
				raise KeyError
			rest = r[2:]
			if not rest and method == "GET":
				return 200, {}, self._pull(it) if r[0] == "pulls" else self._issue(it)
			if not rest and method == "PATCH":
				it.update({k: body[k] for k in ("title", "body", "state") if k in body})
				return 200, {}, self._pull(it) if r[0] == "pulls" else self._issue(it)
			if rest == ["labels"] and method == "GET":
				return 200, {}, [{"name": n} for n in it["labels"]]
			if rest == ["labels"] and method == "POST":
				it["labels"] += [n for n in body["labels"] if n not in it["labels"]]
				return 200, {}, [{"name": n} for n in it["labels"]]
			if len(rest) == 2 and rest[0] == "labels" and method == "DELETE":
				if rest[1] not in it["labels"]:
					return 404, {}, {"message": "Label does not exist"}
				it["labels"].remove(rest[1])
				return 200, {}, [{"name": n} for n in it["labels"]]
			if rest == ["comments"] and method == "POST":
				self.add_comment(it["number"], body["body"], self.actor)
				return 201, {}, {"body": body["body"]}
			if rest == ["comments"] and method == "GET":
				since = q.get("since", "")
				rows = [{"user": {"login": c["user"]} if c["user"] else None, "body": c["body"], "created_at": c["created_at"],
					"html_url": f"https://github.com/{self.repo}/issues/{it['number']}#c"}
					for c in it["comments"] if c["created_at"] >= since]
				return self._list(rows, query, path)
			if rest == ["assignees"] and method == "POST":
				it["assignees"] += [a for a in body["assignees"] if a not in it["assignees"]]
				return 201, {}, self._issue(it)
			if rest == ["files"] and method == "GET":
				return self._list(it["files"][:it.get("files_shown")], query, path)
			if rest == ["merge"] and method == "PUT":
				return self._merge(it, body)
		if r[:3] == ["git", "refs", "heads"] and method == "DELETE":
			ref = "/".join(r[3:])
			if ref not in self.branches:
				return 422, {}, {"message": "Reference does not exist"}
			self.branches.discard(ref)
			self.deleted_branches.append(ref)
			return 204, {}, None
		if len(r) == 2 and r[0] == "statuses" and method == "POST":
			if body.get("state") not in ("error", "failure", "pending", "success"):
				return 422, {}, {"message": "Validation Failed"}
			self.add_status(r[1], body["state"], body["context"])
			self.statuses[r[1]][-1]["description"] = body.get("description", "")
			return 201, {}, {"state": body["state"]}
		if len(r) == 2 and r[0] == "branches" and method == "GET":
			return 200, {}, {"name": r[1], "protection": {"enabled": bool(self.protected), "required_status_checks": {
				"enforcement_level": "non_admins" if self.protected else "off", "contexts": self.protected}}}
		if len(r) == 3 and r[0] == "commits" and r[2] == "statuses" and method == "GET":
			return self._list(list(reversed(self.statuses.get(r[1], []))), query, path)
		raise KeyError

	def _issues(self, q):
		want = [x for x in q.get("labels", "").split(",") if x]
		state = q.get("state", "open")
		rows = [self._issue(it) for it in self.items.values()
			if state in ("all", it["state"]) and all(w in it["labels"] for w in want)]
		return sorted(rows, key=lambda j: -j["number"])  # newest first, as GitHub lists them

	def _pulls(self, q):
		state = q.get("state", "open")
		head = q.get("head", "").partition(":")[2]
		its = [it for it in self.items.values() if it["pr"] and state in ("all", it["state"]) and (not head or it["head_ref"] == head)]
		key = (lambda it: it["updated_at"]) if q.get("sort") == "updated" else (lambda it: it["number"])
		return [self._pull(it) for it in sorted(its, key=key, reverse=True)]

	def _list(self, rows, query, path):
		q = dict(query)
		per, page = min(int(q.get("per_page", 30)), self.page_size), int(q.get("page", 1))
		chunk = rows[(page - 1) * per: page * per]
		extra = {}
		if page * per < len(rows):
			nxt = [(k, v) for k, v in query if k != "page"] + [("page", str(page + 1))]
			extra["Link"] = f'<{github.API}{path}?{urllib.parse.urlencode(nxt)}>; rel="next", <{github.API}{path}?page=99>; rel="last"'
		return 200, extra, chunk

	def _issue(self, it):
		j = {"number": it["number"], "title": it["title"], "body": it["body"] or None, "state": it["state"],
			"user": {"login": it["user"]} if it["user"] else None, "labels": [{"name": n} for n in it["labels"]],
			"assignees": [{"login": a} for a in it["assignees"]], "node_id": f"I_{it['number']}",
			"created_at": it["created_at"], "updated_at": it["updated_at"],
			"html_url": f"https://github.com/{self.repo}/{'pull' if it['pr'] else 'issues'}/{it['number']}"}
		if it["pr"]:
			j["pull_request"] = {"merged_at": it["merged_at"]}
		return j

	def _pull(self, it):
		j = self._issue(it)
		j.pop("pull_request")
		j.update(head={"ref": it["head_ref"], "sha": it["head_sha"], "repo": {"full_name": self.repo}},
			base={"ref": it["base"]}, merged_at=it["merged_at"], merged=bool(it["merged_at"]), changed_files=len(it["files"]))
		return j

	def _open_pr(self, body):
		n = self.add_pr(body["title"], (), body["body"], body["head"], base=body["base"])
		return 201, {}, self._pull(self.items[n])

	def _merge(self, it, body):
		if it["state"] != "open" or not it["mergeable"]:
			return 405, {}, {"message": "Pull Request is not mergeable"}
		if body.get("sha") != it["head_sha"]:
			return 409, {}, {"message": "Head branch was modified. Review and try the merge again."}
		it.update(state="closed", merged_at=self._now(), merge_method=body.get("merge_method"))
		it["updated_at"] = it["merged_at"]
		return 200, {}, {"merged": True, "sha": it["head_sha"]}

	def _graphql(self, body):
		self.graphql.append(body)
		if self.graphql_errors:
			return 200, {}, {"errors": [{"message": "Resource not accessible by personal access token"}]}
		if "closingIssuesReferences" in body["query"]:
			pr = self.items.get(body["variables"]["n"])
			if not pr or not pr["pr"]:
				return 200, {}, {"data": {"repository": {"nameWithOwner": self.repo, "pullRequest": None}},
					"errors": [{"type": "NOT_FOUND", "message": "Could not resolve to a PullRequest"}]}
			refs = [str(c).rpartition("#") for c in pr["closes"]]
			return 200, {}, {"data": {"repository": {"nameWithOwner": self.repo, "pullRequest": {"closingIssuesReferences": {
				"nodes": [{"number": int(n), "repository": {"nameWithOwner": repo or self.repo}} for repo, _, n in refs]}}}}}
		if "statusCheckRollup" in body["query"]:
			return 200, {}, {"data": {"repository": {"object": {"statusCheckRollup": self._rollup(**body["variables"])}}}}
		if "addProjectV2ItemById" in body["query"]:
			return 200, {}, {"data": {"addProjectV2ItemById": {"item": {"id": "PVTI_1"}}}}
		return 200, {}, {"data": {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": "PVTI_1"}}}}


	def _rollup(self, c: str, a: str | None, **_):
		newest = {s["context"]: {"context": s["context"], "state": s["state"].upper(), "isRequired": s["context"] in self.protected}
			for s in self.statuses.get(c, [])}
		rows = [*self.check_runs.get(c, []), *newest.values()]
		if not rows:
			return None
		start = int(a or 0)
		end = start + self.page_size
		return {"contexts": {"pageInfo": {"hasNextPage": end < len(rows), "endCursor": str(end)}, "nodes": rows[start:end]}}


class Rig:
	"""A temp install of the factory wired to a fake GitHub: its Context, the real adapters over the fake, and the run log
	to read back. `reset` starts every test from an empty repository and an empty log."""

	def __init__(self, extra_config: str = ""):
		self.repo = TempRepo()
		self.repo.append_config(CONFIG + extra_config)
		self.ctx = self.repo.ctx()
		# The owner's needs-human alerts, as (number, reason), in place of a real toast on the machine running the tests; the
		# Needs you flags each raised, as (link, title), and took down, as (link, stage), in place of items on a real bot's card.
		self.alerts: list[tuple[str, str]] = []
		self.flags: list[tuple[str, str]] = []
		self.lowered: list[tuple[str, str]] = []
		self._alerting = mock.patch.object(notify, "needs_human", self._alert)
		self._alerting.start()
		self._lowering = mock.patch.object(notify, "left_needs_human", lambda ctx, link, stage: self.lowered.append((link, stage)))
		self._lowering.start()
		self.approved: list[tuple[str, str]] = []   # the Approve items taken down by a stage move, as (link, stage)
		self.sweeps: list = []                      # each digest's `decided(link)`, in place of a sweep of real items
		self._approving = mock.patch.object(notify, "left_idea", lambda link, stage: self.approved.append((link, stage)))
		self._approving.start()
		self._sweeping = mock.patch.object(notify, "sweep_approvals", lambda decided: self.sweeps.append(decided))
		self._sweeping.start()
		self.handed: list[tuple[str, str, str]] = []  # the jobs handed to a bot by message, as (bot, subject, body), never to a real one
		self.hand_over_fails = ""                     # why no message can be sent; "" when it can
		self._handing = mock.patch.object(notify, "hand_over", self._hand_over)
		self._handing.start()
		self.asks: list[str] = []                     # the question each alert put to the owner, for the alerts that ask one
		self.answers: dict[str, list[str]] | None = {}  # question -> the owner's answers; None: Orca can't be read
		self._answering = mock.patch.object(notify, "owner_answers", self._owner_answers)
		self._answering.start()
		self.reset()

	def reset(self, **fake) -> None:
		self.gh = FakeGitHub(self.ctx.cfg.get("FACTORY_REPO"), **fake)
		self.settings = github.Settings.from_config(self.ctx.cfg)
		self.tracker, self.forge = github.pair(self.settings, self.gh.transport, lambda: self.gh.token)
		self.ctx.runs.write_text("", encoding="utf-8")
		self.alerts.clear()
		self.flags.clear()
		self.lowered.clear()
		self.approved.clear()
		self.sweeps.clear()
		self.handed.clear()
		self.hand_over_fails = ""
		self.asks.clear()
		self.answers = {}
		for f in self.ctx.state_dir.glob("*.lock"):
			f.unlink()

	def _alert(self, ctx, ref: str, number: str, reason: str, runner=None, *, link: str = "", title: str = "", ask: str = "",
			orca=None) -> None:
		self.alerts.append((number, reason))
		if ask:
			self.asks.append(ask)
		if link:
			self.flags.append((link, title))

	def _owner_answers(self, link: str, question: str, orca=None) -> list[str]:
		if self.answers is None:
			raise Unverified("Orca did not answer")
		return self.answers.get(question, [])

	def _hand_over(self, bot: str, subject: str, body: str, orca=None) -> str:
		if not self.hand_over_fails:
			self.handed.append((bot, subject, body))
		return self.hand_over_fails

	def use_settings(self, **changes) -> None:
		"""Rebuild the adapters over the same fake with some of their settings changed (the standing threads, for one)."""
		self.settings = dataclasses.replace(self.settings, **changes)
		self.tracker, self.forge = github.pair(self.settings, self.gh.transport, lambda: self.gh.token)

	def runs(self) -> list[dict]:
		return [json.loads(x) for x in self.ctx.runs.read_text(encoding="utf-8").splitlines() if x]

	def lock_path(self, lane: str) -> Path:
		return self.ctx.state_dir / f"claim-{lane}.lock"

	def close(self) -> None:
		self._alerting.stop()
		self._lowering.stop()
		self._approving.stop()
		self._sweeping.stop()
		self._handing.stop()
		self._answering.stop()
		self.repo.close()
