"""GitHub as the tracker (issues) and the forge (pull requests): a small REST client and the two adapters behind ports.py.

Everything goes through `Client`, one request at a time, in this process: no `gh` per call. Issues and pull requests share
the /issues/N endpoints for labels and comments. Lists are plain REST reads, never Search, which lags a few seconds
behind a label change. A stage is the label `factory:<stage>` for a stage of FACTORY_STAGES; every other label is a flag.
"""
from __future__ import annotations

import functools
import http.client
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Mapping

from . import host
from .config import Config
from .errors import Die
from .ports import (ITEM_MARK, STAGE_PREFIX, CheckState, ChangeId, Change, Comment, Item, ItemId, MergeResult,
	Refused, Unverified, Priority, dependencies_in, item_in, queue_key)

API = "https://api.github.com"
PRIORITY_LABELS = {"priority:high": Priority.HIGH, "priority:low": Priority.LOW}  # no label: NORMAL; both: the higher; any case

Transport = Callable[[str, str, Mapping[str, str], "bytes | None"], "tuple[int, Mapping[str, str], bytes]"]


class ApiError(Exception):
	"""A request that did not get an answer, or not the one it needed. `status` is the HTTP status, None before there was one."""

	def __init__(self, message: str, status: int | None = None):
		super().__init__(message)
		self.status = status


@dataclass(frozen=True)
class Response:
	status: int
	headers: Mapping[str, str]  # names lower-cased
	body: bytes

	def json(self) -> Any:
		return json.loads(self.body) if self.body else None


def urllib_transport(method: str, url: str, headers: Mapping[str, str], body: bytes | None):
	req = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
	try:
		with urllib.request.urlopen(req, timeout=30) as r:
			return r.status, dict(r.headers), r.read()
	except urllib.error.HTTPError as e:
		return e.code, dict(e.headers), e.read()


_gh_token: list[str] = []  # the answer of `gh auth token`, once per process


def default_token() -> str:
	"""GH_TOKEN or GITHUB_TOKEN, else what `gh auth token` prints (one spawn per process). The token is never written anywhere."""
	for name in ("GH_TOKEN", "GITHUB_TOKEN"):
		if os.environ.get(name):
			return os.environ[name]
	if not _gh_token:
		try:
			r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=30, check=False)
		except (OSError, subprocess.SubprocessError) as e:
			raise ApiError(f"no GitHub token: set GH_TOKEN, or install gh and run `gh auth login` ({e})") from e
		if r.returncode != 0 or not r.stdout.strip():
			raise ApiError("no GitHub token: set GH_TOKEN, or run `gh auth login`")
		_gh_token.append(r.stdout.strip())
	return _gh_token[0]


_NEXT = re.compile(r'<([^>]+)>\s*;\s*rel="next"')


class Client:
	"""REST calls with the token, JSON in and out, and Link-header pagination."""

	def __init__(self, token: Callable[[], str] = default_token, transport: Transport = urllib_transport, api: str = API):
		self._token, self._transport, self.api = token, transport, api
		self.last_request = ""

	def call(self, method: str, path: str, body: Any = None) -> Response:
		"""One request; any HTTP status comes back as a Response. A missing token or a dead network raises ApiError."""
		self.last_request = f"{method} {path}"
		url = path if path.startswith("http") else f"{self.api}/{path}"
		headers = {"Authorization": f"Bearer {self._token()}", "Accept": "application/vnd.github+json",
			"X-GitHub-Api-Version": "2022-11-28", "User-Agent": "orca-bot-factory"}
		data = None
		if body is not None:
			data = json.dumps(body).encode("utf-8")
			headers["Content-Type"] = "application/json"
		try:
			status, got, raw = self._transport(method, url, headers, data)
		except OSError as e:
			raise ApiError(f"{method} {path}: {e}") from e
		return Response(status, {k.lower(): v for k, v in got.items()}, raw)

	def json(self, method: str, path: str, body: Any = None) -> Any:
		"""The parsed answer of a request that succeeded (2xx); ApiError otherwise."""
		r = self.call(method, path, body)
		if not 200 <= r.status < 300:
			raise ApiError(f"{method} {path}: HTTP {r.status} {_reason(r)}", r.status)
		return r.json()

	def pages(self, path: str) -> Iterator[list]:
		"""The pages of a list, following `Link: <...>; rel="next"`. It never follows a link off the API host."""
		url = path
		while url:
			if url.startswith("http") and not url.startswith(self.api):
				raise ApiError(f"GET {path}: next page is on another host: {url}")
			r = self.call("GET", url)
			if r.status != 200:
				raise ApiError(f"GET {path}: HTTP {r.status} {_reason(r)}", r.status)
			yield r.json()
			m = _NEXT.search(r.headers.get("link", ""))
			url = m.group(1) if m else ""

	def all(self, path: str) -> list:
		return [x for page in self.pages(path) for x in page]

	@functools.cached_property
	def login(self) -> str:
		"""The account the token belongs to, asked once; a failure is not kept, so the next read asks again."""
		try:
			login = self.json("GET", "user").get("login")
		except ApiError as e:
			raise ApiError(f"could not read the account the factory runs as: {e}", e.status) from e
		if not login:
			raise ApiError("could not read the account the factory runs as: GET user names no login")
		return login


def _reason(r: Response) -> str:
	try:
		return str(r.json().get("message", ""))[:200]
	except (ValueError, AttributeError):
		return ""


# What an answer that is cut off, is not JSON or lacks a field raises while it is read.
_NOT_UNDERSTOOD = (http.client.HTTPException, ValueError, LookupError, TypeError, AttributeError)


def _guard(raises: type[Exception], unclear: tuple[type[Exception], ...] = ()):
	def deco(fn):
		@functools.wraps(fn)
		def inner(self, *a, **kw):
			try:
				return fn(self, *a, **kw)
			except ApiError as e:
				raise raises(str(e)) from e
			except unclear as e:
				raise raises(f"{self.c.last_request}: could not understand the answer: {type(e).__name__}: {' '.join(str(e).split())}") from e
		return inner
	return deco


reads = _guard(Unverified, _NOT_UNDERSTOOD)  # an adapter method that reads: whatever the API fails at, the answer is unknown
writes = _guard(Refused)    # one that changes something: whatever it fails at, assume nothing changed
merges = _guard(Unverified)  # a write that may have happened when it fails; an answer it can't understand is left alone, as in `writes`


@dataclass(frozen=True)
class Board:
	"""The GitHub Project whose Status column mirrors an issue's stage (optional)."""
	project_id: str
	status_field_id: str
	options: Mapping[str, str]  # stage -> the Status option id


@dataclass(frozen=True)
class Settings:
	repo: str                              # owner/name
	owner: str                             # whose items the factory trusts
	stages: tuple[str, ...]
	pr_clear_off_needs_human: tuple[str, ...]  # labels a change loses when it leaves needs-human
	status_context: str                    # the commit status the gate writes
	board: Board | None
	threads: Mapping[str, str]             # standing items saved in config: name -> number

	@classmethod
	def from_config(cls, cfg: Config) -> "Settings":
		repo, owner = cfg.get("FACTORY_REPO"), cfg.get("FACTORY_OWNER")
		if "/" not in repo:
			raise Die("FACTORY_REPO must look like owner/name")
		stages = tuple(cfg.get("FACTORY_STAGES").split())
		board = None
		if cfg.get("FACTORY_PROJECT_ID") and cfg.get("FACTORY_STATUS_FIELD_ID"):
			options = {s: cfg.get("FACTORY_OPT_" + s.upper().replace("-", "_")) for s in stages}
			board = Board(cfg.get("FACTORY_PROJECT_ID"), cfg.get("FACTORY_STATUS_FIELD_ID"), {s: o for s, o in options.items() if o})
		return cls(repo, owner, stages, tuple(cfg.get("FACTORY_PR_CLEAR_OFF_NEEDS_HUMAN").split()),
			cfg.get("FACTORY_STATUS_CONTEXT"), board,
			{"digest": cfg.get("FACTORY_DIGEST_ISSUE"), "liaison": cfg.get("FACTORY_LIAISON_ISSUE")})


def _label(name: str) -> str:
	return urllib.parse.quote(name, safe="")


def _author(row: dict) -> str:
	"""The login an issue, a pull request or a comment names, "" for none: GitHub's schema lets `user` be null."""
	return (row["user"] or {}).get("login", "")


class _Repo:
	"""What the tracker and the forge share: one repository, and labels, which issues and pull requests keep alike."""

	def __init__(self, client: Client, settings: Settings):
		self.c, self.s = client, settings
		self.base = f"repos/{settings.repo}"

	def _split(self, issue: dict) -> tuple[frozenset[str], frozenset[str]]:
		"""(stages, flags) from a JSON object's labels."""
		stages, flags = set(), set()
		for lab in issue.get("labels", []):
			name = lab["name"]
			if name.startswith(STAGE_PREFIX) and name[len(STAGE_PREFIX):] in self.s.stages:
				stages.add(name[len(STAGE_PREFIX):])
			else:
				flags.add(name)
		return frozenset(stages), frozenset(flags)

	def _names(self, number: str) -> tuple[dict, set[str]]:
		issue = self.c.json("GET", f"{self.base}/issues/{number}")
		return issue, {lab["name"] for lab in issue["labels"]}

	def _add(self, number: str, names: Iterable[str]) -> None:
		names = list(names)
		if names:
			self.c.json("POST", f"{self.base}/issues/{number}/labels", {"labels": names})

	def _remove(self, number: str, names: Iterable[str]) -> None:
		for n in names:
			r = self.c.call("DELETE", f"{self.base}/issues/{number}/labels/{_label(n)}")
			if r.status not in (200, 204, 404):  # 404: someone else removed it first
				raise ApiError(f"DELETE label {n}: HTTP {r.status} {_reason(r)}", r.status)

	def _move(self, number: str, stage: str, drop: Iterable[str]) -> dict:
		"""Add the stage's label, then remove every other stage's and each of `drop`. Adding first, so the item is never without a stage."""
		if stage not in self.s.stages:
			raise ValueError(f"unknown stage {stage!r} (FACTORY_STAGES: {' '.join(self.s.stages)})")
		issue, have = self._names(number)
		want = STAGE_PREFIX + stage
		if want not in have:
			self._add(number, [want])
		self._remove(number, [n for n in [*(STAGE_PREFIX + s for s in self.s.stages if s != stage), *drop] if n in have])
		return issue

	@writes
	def set_flags(self, id, add: Iterable[str] = (), remove: Iterable[str] = ()) -> None:
		_, have = self._names(id)
		self._add(id, [n for n in add if n not in have])
		self._remove(id, [n for n in remove if n in have])

	@writes
	def comment(self, id, markdown: str) -> None:
		self.c.json("POST", f"{self.base}/issues/{id}/comments", {"body": markdown})

	@reads
	def comments(self, id, since: str | None = None) -> list[Comment]:
		q = "?per_page=100" + (f"&since={urllib.parse.quote(since)}" if since else "")
		trusted = {self.c.login.lower(), self.s.owner.lower()}
		rows = self.c.all(f"{self.base}/issues/{id}/comments{q}")
		authors = [_author(c) for c in rows]
		return [Comment(who, c["body"] or "", c["created_at"], c["html_url"], bool(who) and who.lower() in trusted) for who, c in zip(authors, rows)]


class GitHubTracker(_Repo):
	"""Tracker: the repository's issues."""

	def _item(self, i: dict) -> Item:
		stages, flags = self._split(i)
		who = _author(i)
		return Item(ItemId(str(i["number"])), i["title"], i.get("body") or "", stages, flags,
			bool(who) and who.lower() == self.s.owner.lower(), i["state"] == "open", i["html_url"], i["created_at"],
			min((PRIORITY_LABELS[f.lower()] for f in flags if f.lower() in PRIORITY_LABELS), default=Priority.NORMAL),
			"pull_request" in i)

	@reads
	def get(self, id) -> Item:
		return self._item(self.c.json("GET", f"{self.base}/issues/{id}"))

	@reads
	def query(self, stage: str | None = None, flags: Iterable[str] = (), trusted_only: bool = True) -> list[Item]:
		labels = ([STAGE_PREFIX + stage] if stage else []) + list(flags)
		q = "state=open&per_page=100" + (f"&labels={','.join(_label(n) for n in labels)}" if labels else "")
		items = [self._item(i) for i in self.c.all(f"{self.base}/issues?{q}") if "pull_request" not in i]
		return sorted((i for i in items if i.trusted or not trusted_only), key=queue_key)

	@writes
	def set_stage(self, id, stage: str) -> None:
		issue = self._move(id, stage, ())
		self._mirror(issue, stage)

	def _mirror(self, issue: dict, stage: str) -> None:
		"""The Project's Status column follows the stage. Optional, so a failure here never fails the stage change."""
		b = self.s.board
		option = b.options.get(stage) if b else None
		if not b or not option or not issue.get("node_id"):
			return
		add = "mutation($p:ID!,$c:ID!){addProjectV2ItemById(input:{projectId:$p,contentId:$c}){item{id}}}"
		edit = ("mutation($p:ID!,$i:ID!,$f:ID!,$o:String!){updateProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,"
			"fieldId:$f,value:{singleSelectOptionId:$o}}){projectV2Item{id}}}")
		try:
			got = self.c.json("POST", "graphql", {"query": add, "variables": {"p": b.project_id, "c": issue["node_id"]}})
			item = got["data"]["addProjectV2ItemById"]["item"]["id"]
			self.c.json("POST", "graphql", {"query": edit, "variables": {"p": b.project_id, "i": item, "f": b.status_field_id, "o": option}})
		except (ApiError, KeyError, TypeError):
			pass

	@writes
	def create(self, title: str, body: str, flags: Iterable[str]) -> ItemId:
		made = self.c.json("POST", f"{self.base}/issues", {"title": title, "body": body, "labels": list(flags)})
		return ItemId(str(made["number"]))

	@writes
	def assign_owner(self, id) -> None:
		self.c.json("POST", f"{self.base}/issues/{id}/assignees", {"assignees": [self.s.owner]})

	@writes
	def close(self, id) -> None:
		"""Close the issue as completed, unless it is closed already (a merge with `Closes #N` closes it first)."""
		if self.c.json("GET", f"{self.base}/issues/{id}")["state"] == "open":
			self.c.json("PATCH", f"{self.base}/issues/{id}", {"state": "closed", "state_reason": "completed"})

	@reads
	def open_dependencies(self, id) -> list[ItemId]:
		try:
			body = self.c.json("GET", f"{self.base}/issues/{id}").get("body") or ""
		except ApiError as e:
			raise Unverified(f"could not read #{id} to check dependencies: {e}") from e
		waits = []
		for d in dependencies_in(body, str(id)):
			if not d.isdigit():  # a key of another tracker is not an issue of this repository
				continue
			try:
				state = self.c.json("GET", f"{self.base}/issues/{d}")["state"]  # a pull request counts too: closed once merged
			except ApiError as e:
				raise Unverified(f"could not read the state of #{d} (dependency of #{id}): {e}") from e
			if state != "closed":
				waits.append(ItemId(d))
		return waits

	@reads
	def thread(self, name: str) -> ItemId | None:
		"""The saved issue (FACTORY_<NAME>_ISSUE) while it is open, else the oldest open issue labeled factory:<name>
		(priority means nothing for a thread, so it is ignored here)."""
		saved = self.s.threads.get(name, "")
		if saved:
			r = self.c.call("GET", f"{self.base}/issues/{saved}")
			if r.status == 200 and r.json()["state"] == "open":
				return ItemId(saved)
			if r.status not in (200, 404):
				raise ApiError(f"GET issue {saved}: HTTP {r.status} {_reason(r)}", r.status)
		found = self.query(flags=[f"{STAGE_PREFIX}{name}"], trusted_only=False)
		return min(found, key=lambda i: (i.created_at, len(i.id), i.id)).id if found else None


_STATUS = {"success": CheckState.SUCCESS, "failure": CheckState.FAILURE, "error": CheckState.FAILURE, "pending": CheckState.PENDING}


def _check_state(check: dict) -> CheckState:
	"""A check run's or a commit status's place in GitHub's rollup."""
	if "context" in check:
		return {"SUCCESS": CheckState.SUCCESS, "PENDING": CheckState.PENDING, "EXPECTED": CheckState.PENDING}.get(check["state"], CheckState.FAILURE)
	if check["status"] != "COMPLETED":
		return CheckState.PENDING
	return CheckState.SUCCESS if check["conclusion"] in ("SUCCESS", "NEUTRAL", "SKIPPED") else CheckState.FAILURE


class GitHubForge(_Repo):
	"""Forge: the repository's pull requests."""

	def sign_in_error(self, limit: float) -> str | None:
		"""`rate_limit` needs a valid token and costs no request."""
		try:
			p = host.run_limited(["gh", "api", "rate_limit", "--silent"], limit, env={**os.environ, "GH_PROMPT_DISABLED": "1"})
		except subprocess.TimeoutExpired:
			return f"no answer after {limit:g} seconds"
		except OSError as e:
			return f"could not run gh: {e}"
		return p.stderr if p.returncode else None

	def _change(self, p: dict) -> Change:
		stages, flags = self._split(p)
		body = p.get("body") or ""
		state = "merged" if p.get("merged_at") else p["state"]
		return Change(ChangeId(str(p["number"])), p["title"], body, p["head"]["ref"], p["base"]["ref"], p["head"]["sha"], stages, flags,
			item_in(body), state, p["created_at"], p.get("merged_at"), p["html_url"])

	@reads
	def get(self, id) -> Change:
		return self._change(self.c.json("GET", f"{self.base}/pulls/{id}"))

	@reads
	def query(self, stage: str | None = None, flags: Iterable[str] = ()) -> list[Change]:
		need = ([STAGE_PREFIX + stage] if stage else []) + list(flags)
		out = []
		for p in self.c.all(f"{self.base}/pulls?state=open&per_page=100"):
			if all(n in {lab["name"] for lab in p["labels"]} for n in need):
				out.append(self._change(p))
		return sorted(out, key=lambda c: (c.created_at, int(c.id)))

	@reads
	def find_open(self, branch: str) -> Change | None:
		head = urllib.parse.quote(f"{self.s.repo.split('/')[0]}:{branch}", safe="")
		found = self.c.json("GET", f"{self.base}/pulls?state=open&head={head}&per_page=100")
		return self._change(found[0]) if found else None

	@reads
	def closes(self, id) -> list[str]:
		"""GitHub's own list: the issues its body's closing words name and those linked in its sidebar. An answer without the
		list is never an empty one. A linked issue of another repository is left out; the repository's name comes from the
		same answer, so a renamed one still matches."""
		owner, name = self.s.repo.split("/")
		query = ("query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){nameWithOwner pullRequest(number:$n){"
			"closingIssuesReferences(first:100){nodes{number repository{nameWithOwner}}}}}}")
		got = self.c.json("POST", "graphql", {"query": query, "variables": {"o": owner, "r": name, "n": int(id)}})
		try:
			if got.get("errors"):
				raise ApiError(f"could not read the issues #{id} closes: {got['errors'][0]['message']}")
			repo = got["data"]["repository"]
			return [str(i["number"]) for i in repo["pullRequest"]["closingIssuesReferences"]["nodes"]
				if i["repository"]["nameWithOwner"] == repo["nameWithOwner"]]
		except (AttributeError, KeyError, TypeError) as e:
			raise ApiError(f"could not read the issues #{id} closes: unexpected answer") from e

	@reads
	def files(self, id, sha: str) -> list[str]:
		"""GitHub lists at most 3000 files and says nothing when there are more, so the list has to be as long as the pull request says.
		That is read after the list: a HEAD that is still `sha` then was `sha` for the list too."""
		rows = self.c.all(f"{self.base}/pulls/{id}/files?per_page=100")
		p = self.c.json("GET", f"{self.base}/pulls/{id}")
		if p["head"]["sha"] != sha:
			raise ApiError(f"the HEAD of #{id} moved while its files were read")
		if len(rows) != p["changed_files"]:
			raise ApiError(f"GitHub listed {len(rows)} of the {p['changed_files']} files #{id} changes")
		return [name for r in rows for name in (r.get("previous_filename"), r["filename"]) if name]

	@reads
	def merged_since(self, since: str) -> list[Change]:
		"""Merged after `since` (ISO 8601 UTC). Closed changes come newest-updated first, so the walk stops at the first older page."""
		out = []
		for page in self.c.pages(f"{self.base}/pulls?state=closed&sort=updated&direction=desc&per_page=100"):
			out += [self._change(p) for p in page if (p.get("merged_at") or "") >= since]
			if page and page[-1]["updated_at"] < since:
				break
		return sorted(out, key=lambda c: int(c.id))

	@reads
	def with_flag(self, flag: str) -> list[Change]:
		numbers = [i["number"] for i in self.c.all(f"{self.base}/issues?state=all&per_page=100&labels={_label(flag)}")
			if "pull_request" in i]
		got = [self._change(self.c.json("GET", f"{self.base}/pulls/{n}")) for n in sorted(numbers)]
		return [c for c in got if c.state != "closed"]

	@writes
	def open(self, branch: str, base: str, title: str, body: str, item: ItemId, flags: Iterable[str]) -> ChangeId:
		made = self.c.json("POST", f"{self.base}/pulls", {"title": title, "head": branch, "base": base, "body": _naming(body, item)})
		self._add(str(made["number"]), flags)
		return ChangeId(str(made["number"]))

	@writes
	def update_body(self, id, body: str, item: ItemId) -> None:
		self.c.json("PATCH", f"{self.base}/pulls/{id}", {"body": _naming(body, item)})

	@writes
	def set_stage(self, id, stage: str) -> None:
		self._move(id, stage, self.s.pr_clear_off_needs_human if stage != "needs-human" else ())

	@writes
	def take_flag(self, id, flag: str) -> bool:
		"""Remove the label with one DELETE. GitHub answers 404 when it is already gone, so of two callers only one gets True."""
		r = self.c.call("DELETE", f"{self.base}/issues/{id}/labels/{_label(flag)}")
		if r.status == 404:
			return False
		if r.status not in (200, 204):
			raise ApiError(f"DELETE label {flag}: HTTP {r.status} {_reason(r)}", r.status)
		return True

	@writes
	def set_check(self, sha: str, state: CheckState, description: str) -> None:
		if state not in (CheckState.SUCCESS, CheckState.FAILURE, CheckState.PENDING):
			raise ValueError(f"cannot set a commit status to {state}")
		self.c.json("POST", f"{self.base}/statuses/{sha}",
			{"state": state.value, "description": description[:140], "context": self.s.status_context})

	@reads
	def check(self, sha: str) -> CheckState:
		"""The newest status of the gate's context on the commit."""
		mine = [s for s in self.c.json("GET", f"{self.base}/commits/{sha}/statuses?per_page=100")
			if s["context"] == self.s.status_context]
		if not mine:
			return CheckState.NONE
		return _STATUS.get(max(mine, key=lambda s: (s["created_at"], s["id"]))["state"], CheckState.NONE)

	@reads
	def required_checks(self, id, sha: str, base: str) -> Mapping[str, CheckState]:
		"""The names come from the base branch, which any reader may see, and from GitHub's own mark on the commit's checks (a
		ruleset's checks have only that). A name that reported more than once counts by its worst result."""
		protection = self.c.json("GET", f"{self.base}/branches/{urllib.parse.quote(base, safe='')}").get("protection") or {}
		names = (protection.get("required_status_checks") or {}).get("contexts") or []
		results: dict[str, list[CheckState]] = {n: [] for n in names}
		for check in self._rollup(id, sha):
			name = check.get("name") or check["context"]
			if name in results or check["isRequired"]:
				results.setdefault(name, []).append(_check_state(check))
		worst = (CheckState.FAILURE, CheckState.PENDING, CheckState.SUCCESS)
		return {name: min(got, key=worst.index, default=CheckState.PENDING) for name, got in results.items()}

	def _rollup(self, id, sha: str) -> Iterator[dict]:
		"""Every check run and status GitHub shows on the commit."""
		owner, name = self.s.repo.split("/")
		query = ("query($o:String!,$r:String!,$n:Int!,$c:GitObjectID!,$a:String){repository(owner:$o,name:$r){object(oid:$c){"
			"... on Commit{statusCheckRollup{contexts(first:100,after:$a){pageInfo{hasNextPage endCursor} nodes{"
			"... on CheckRun{name status conclusion isRequired(pullRequestNumber:$n)} "
			"... on StatusContext{context state isRequired(pullRequestNumber:$n)}}}}}}}}")
		after = None
		while True:
			got = self.c.json("POST", "graphql", {"query": query, "variables": {"o": owner, "r": name, "n": int(id), "c": sha, "a": after}})
			try:
				if got.get("errors"):
					raise ApiError(f"could not read the checks of #{id}: {got['errors'][0]['message']}")
				rollup = got["data"]["repository"]["object"]["statusCheckRollup"]
				if rollup is None:  # nothing has reported yet
					return
				page = rollup["contexts"]
				yield from page["nodes"]
				if not page["pageInfo"]["hasNextPage"]:
					return
				after = page["pageInfo"]["endCursor"]
			except (AttributeError, KeyError, TypeError) as e:
				raise ApiError(f"could not read the checks of #{id}: unexpected answer") from e

	@merges
	def merge(self, id, expected_sha: str, base: str) -> MergeResult:
		"""Squash-merge only `expected_sha`, and only into `base`, which GitHub cannot check itself: it answers 409 when the head moved and 405 when it cannot merge it. Then delete the branch."""
		pr = self.c.json("GET", f"{self.base}/pulls/{id}")
		if pr["base"]["ref"] != base:
			return MergeResult.REFUSED
		r = self.c.call("PUT", f"{self.base}/pulls/{id}/merge", {"merge_method": "squash", "sha": expected_sha})
		if r.status == 409:
			return MergeResult.HEAD_MOVED
		if r.status in (403, 404, 405, 422):
			return MergeResult.REFUSED
		if r.status != 200:
			raise ApiError(f"PUT merge of #{id}: HTTP {r.status} {_reason(r)}; it may or may not have merged", r.status)
		if pr["head"]["repo"] and pr["head"]["repo"]["full_name"] == self.s.repo:
			self.c.call("DELETE", f"{self.base}/git/refs/heads/{urllib.parse.quote(pr['head']['ref'], safe='/')}")
		return MergeResult.MERGED

	def fetch_ref(self, id) -> str:
		return f"pull/{id}/head"


def _naming(body: str, item: ItemId) -> str:
	"""The body names the item twice: the mark, which `item_in` reads, and `Closes #N`, which closes the issue on merge.
	A mark the summary quotes does not count: the body's last mark is always this item's."""
	if str(item).isdigit() and not re.search(rf"\bcloses\s+#{item}\b", body, re.IGNORECASE):
		body = f"Closes #{item}\n\n{body}"
	marks = ITEM_MARK.findall(body)
	if not marks or marks[-1] != str(item):
		body = f"{body}\n\n<!-- factory:item={item} -->"
	return body


def pair(settings: Settings, transport: Transport = urllib_transport, token: Callable[[], str] = default_token):
	"""The tracker and the forge over one client."""
	client = Client(token, transport)
	return GitHubTracker(client, settings), GitHubForge(client, settings)
