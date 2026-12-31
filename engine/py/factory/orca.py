"""The Orca command line as the scheduler and setup-bots (`orca automations ...`), `factory start` (`orca worktree
create`), `factory cleanup` (`orca worktree show` and `rm`, `orca agent list`) and the needs-human moves (`orca bot item
...`, the Needs you flag on a bot's card) use it, and so does a run that labels its own workspace (`orca worktree set`, `orca
reference add`).

Tests replace this class with a fake that has the same methods (engine/tests/fakes.py).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from enum import Enum
from typing import Iterator, NamedTuple, NoReturn

from . import host
from .ports import Unverified

CALL_TIMEOUT = 30     # seconds for one Orca call; a hung Orca must not hold up a run (#69)
CREATE_TIMEOUT = 180  # for `orca worktree create`, measured at up to about 30 s (#69)


class Result(NamedTuple):
	ok: bool            # the command exited 0
	id: str | None      # the automation id in its JSON answer, when it has one
	err: str            # what it wrote to stderr


class ChatState(str, Enum):
	"""What Orca says of a chat (`Orca.chat_state`)."""
	LIVE = "live"                  # in a turn, or waiting on a person
	ENDED = "ended"                # its last turn is over
	UNKNOWN_CHAT = "unknown-chat"  # Orca answered that it does not know this chat
	NO_ANSWER = "no-answer"        # the command failed, timed out or answered what cannot be read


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

	def run(self, *args: str, input: str | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
		"""`input` goes to the command's stdin (a `-file -` flag reads it), so free text never passes through a wrapper's
		argument parsing. Past `timeout` (default CALL_TIMEOUT) the command and everything it started are killed and
		subprocess.TimeoutExpired is raised: subprocess.run would kill only the command, then on Windows wait for the pipes
		its children still hold. The exception to `input` is the title in `set_worktree`: `--display-name` has no file form."""
		cmd = [host.orca_program(self.exe), *args]
		with subprocess.Popen(cmd, stdin=subprocess.DEVNULL if input is None else subprocess.PIPE, stdout=subprocess.PIPE,
				stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", start_new_session=not host.WINDOWS) as p:
			try:
				out, err = p.communicate(input, timeout=timeout or CALL_TIMEOUT)
			except BaseException:  # the timeout, and Ctrl-C, which does not reach the command's own session on POSIX
				host.kill_tree(p.pid)
				p.communicate()
				raise
		return subprocess.CompletedProcess(cmd, p.returncode, out, err)

	def _call(self, *args: str) -> subprocess.CompletedProcess:
		"""`run`, with a timeout answered as a failed call, so each method returns what it returns when Orca refuses."""
		try:
			return self.run(*args)
		except subprocess.TimeoutExpired as e:
			return subprocess.CompletedProcess(e.cmd, 1, "", f"orca {' '.join(args[:2])} timed out after {e.timeout:g}s")

	def _json(self, p: subprocess.CompletedProcess):
		try:
			return json.loads(p.stdout)
		except ValueError:
			return None

	def automations(self) -> dict | None:
		"""`orca automations list --json`, or None when it fails or does not answer with a JSON object."""
		p = self._call("automations", "list", "--json")
		d = self._json(p) if p.returncode == 0 else None
		return d if isinstance(d, dict) else None

	def last_run(self, id: str) -> tuple[str, str]:
		"""(status, errorCode) of the automation's latest run; ("", "") when it has none or Orca does not say."""
		p = self._call("automations", "runs", "--id", id, "--limit", "1", "--json")
		try:
			r = self._json(p)["result"]["runs"][0]
			return str(r.get("status") or ""), str(r.get("errorCode") or "")
		except (KeyError, IndexError, TypeError, AttributeError):
			return "", ""

	def create_worktree(self, *, repo: str, base: str, name: str, comment: str) -> tuple[str, str]:
		"""`orca worktree create` (docs/site/content/docs/cli/reference.mdx in github.com/stablyai/orca): (path, "") of the
		new workspace, or ("", why) when Orca refuses. Run from a bot's session, Orca records that bot as its owner. Past
		CREATE_TIMEOUT it raises subprocess.TimeoutExpired; Orca may still make the workspace later (not confirmed in
		Orca's source), and a `factory start` sweep removes it as any other stale one (cleanup.py)."""
		try:
			p = self.run("worktree", "create", "--repo", f"path:{repo}", "--base-branch", base, "--name", name,
				"--comment", comment, "--json", timeout=CREATE_TIMEOUT)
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

	def set_worktree(self, path: str, *, name: str, status: str) -> str:
		"""`orca worktree set` (docs/site/content/docs/cli/reference.mdx in github.com/stablyai/orca) on the workspace at `path`:
		its display name and board status; the comment it was made with stays. "" when Orca took it, else why not."""
		return self._result_of("worktree", "set", "--worktree", f"path:{path}", "--display-name", name,
			"--workspace-status", status)[1]

	def add_references(self, path: str, urls: list[str]) -> str:
		"""`orca reference add` (docs/site/content/docs/cli/reference.mdx in github.com/stablyai/orca): link issues and PRs to
		the workspace at `path` by full web address. Not `worktree set --issue` or `--pr`: a bare number names no repository,
		and in a fork Orca takes the upstream one unless the project's issue source is set to origin (effectiveIssueSource in
		src/renderer/src/components/github/IssueSourceSelector.tsx). Links already there stay (mutateReferences in
		src/cli/references/reference.ts). "" when Orca took them, else why not."""
		return self._result_of("reference", "add", *urls, "--worktree", f"path:{path}")[1]

	def worktree(self, selector: str) -> dict | None:
		"""`orca worktree show --worktree <selector> --json`: Orca's record of a workspace, with its `path` and the ids of
		its worker workspaces in `childWorktreeIds` (src/cli/workspaces/workspace-format.ts in github.com/stablyai/orca);
		None when Orca does not know it, refuses, or answers what cannot be read. Past CALL_TIMEOUT it raises
		subprocess.TimeoutExpired: a caller that deletes on None must not take a hung Orca for that."""
		try:
			p = self.run("worktree", "show", "--worktree", selector, "--json")
			d = self._json(p)
			return d["result"]["worktree"] if p.returncode == 0 and isinstance(d["result"]["worktree"], dict) else None
		except (OSError, KeyError, TypeError):
			return None

	def list_worktrees(self, repo: str) -> list[dict] | None:
		"""`orca worktree list --repo path:<repo> --json`: Orca's record of each workspace of the project at `repo`; None when
		Orca does not answer. A workspace whose delete failed stays listed after git forgot it
		(withUnregisteredRemovalCheckouts in src/main/workspaces/removal/worktree-removal-listing.ts in
		github.com/stablyai/orca); one with `removing` is being deleted now (src/shared/worktree/types.ts)."""
		try:
			p = self._call("worktree", "list", "--repo", f"path:{repo}", "--json")
			return list(self._json(p)["result"]["worktrees"]) if p.returncode == 0 else None
		except (OSError, KeyError, TypeError):
			return None

	def agents(self, path: str) -> list[dict] | None:
		"""`orca agent list --worktree path:<path> --json`: the chat and terminal agents of the workspace at `path`, each
		with its `state`: working, blocked, waiting, or done (finished its turn) (docs/site/content/docs/cli/reference.mdx
		in github.com/stablyai/orca); None when Orca does not answer."""
		try:
			p = self._call("agent", "list", "--worktree", f"path:{path}", "--json")
			return list(self._json(p)["result"]["agents"]) if p.returncode == 0 else None
		except (OSError, KeyError, TypeError):
			return None

	def _result_of(self, *args: str) -> tuple[dict | None, str]:
		"""The `result` of `orca <args> --json`, or (None, why not)."""
		try:
			p = self.run(*args, "--json")
		except (OSError, subprocess.SubprocessError) as e:
			return None, f"could not run {self.exe}: {e}"
		d = self._json(p)
		if p.returncode == 0 and isinstance(d, dict) and isinstance(d.get("result"), dict):
			return d["result"], ""
		try:
			return None, str(d["error"]["message"])
		except (KeyError, TypeError):
			return None, (p.stderr or p.stdout).strip() or f"exit code {p.returncode}"

	def chat(self, session: str) -> tuple[dict | None, str]:
		"""What Orca knows of the chat with this Orca session id: ({state, title, said, updated}, "") or (None, why not).
		`orca agent show` answers with the `places` the chat is open in, each with its `state`, `title`,
		`lastAssistantMessage` and `updatedAt` (epoch ms); the place updated last counts. A chat open nowhere falls back to
		`orca agent read`, whose `state` is that of the latest turn its history records, absent when unknown
		(AgentShowResult, AgentConversationRow and AgentReadResult in
		src/shared/agent-conversations/agent-conversation-contracts.ts in github.com/stablyai/orca)."""
		shown, why = self._result_of("agent", "show", f"orca_session_id:{session}")
		if shown is None:
			return None, f"orca agent show: {why}"
		places = [p for p in shown.get("places") or [] if isinstance(p, dict)]
		if places:
			p = max(places, key=lambda p: p.get("updatedAt") or 0)
			return {"state": str(p.get("state") or "state not given"), "title": str(p.get("title") or ""),
				"said": str(p.get("lastAssistantMessage") or ""), "updated": p.get("updatedAt")}, ""
		read, why = self._result_of("agent", "read", f"orca_session_id:{session}", "--limit", "100")
		if read is None:
			return None, f"open nowhere in Orca, and orca agent read: {why}"
		said = [str(e.get("text") or "") for e in read.get("entries") or []
			if isinstance(e, dict) and e.get("kind") == "message" and e.get("role") == "assistant"]
		return {"state": f"open nowhere; its last turn: {read.get('state') or 'unknown'}", "title": "",
			"said": said[-1] if said else "", "updated": None}, ""

	def _agent(self, command: str, session: str, *args: str) -> dict | ChatState:
		"""The `result` of `orca agent <command>` for a chat, or which of the two answers without one it is. The code
		is one of AGENT_CONVERSATION_REFUSAL_CODES in src/shared/agent-conversations/agent-conversation-contracts.ts in
		github.com/stablyai/orca, v1.4.323."""
		try:
			p = self.run("agent", command, f"orca_session_id:{session}", *args, "--json", timeout=CHAT_TIMEOUT)
			d = self._json(p)
			if p.returncode != 0:
				return ChatState.UNKNOWN_CHAT if d["error"]["code"] == "agent_unknown" else ChatState.NO_ANSWER
			return d["result"] if d["result"]["orcaSessionId"] == session else ChatState.NO_ANSWER
		except (OSError, subprocess.SubprocessError, KeyError, TypeError):
			return ChatState.NO_ANSWER

	def chat_state(self, session: str) -> ChatState:
		"""Whether the chat with this Orca session id is still in a turn. `orca agent read` gives the state of its latest turn;
		it gives none while the chat waits on an approval or a question, and none after a turn that failed or was cut off
		(journalTurnState in src/main/native-chat/agent-session-wire/publication/history/agent-read-journal-page.ts in
		github.com/stablyai/orca, v1.4.323): "Absent means unknown, never done" (AgentReadResult in the contracts file `_agent`
		names). Then `orca agent show` decides, by every place the chat is open in (AgentShowResult there): a chat resumed in
		two places may work in the one updated earlier."""
		read = self._agent("read", session, "--limit", "1")
		if isinstance(read, ChatState):
			return read
		if "state" in read:
			states = {read["state"]}
		else:
			shown = self._agent("show", session)
			if isinstance(shown, ChatState):
				return shown
			try:
				states = {p["state"] for p in shown["places"]}
			except (KeyError, TypeError):
				return ChatState.NO_ANSWER
		if states & {"working", "blocked", "waiting"}:
			return ChatState.LIVE
		return ChatState.ENDED if states <= {"done"} else ChatState.NO_ANSWER

	def chat_idle_since(self, bot: str, session: str) -> float | None:
		"""When `bot`'s chat `session` was last active (epoch seconds), or None unless `chat_state` says it has ended: a chat
		in a turn or waiting on a person is not idle, and no answer is not an end. The last activity is the end of the chat's
		last turn, else its creation (botChatLastActivityAt in src/main/bots/bot-finished-chat-close.ts in
		github.com/stablyai/orca)."""
		if self.chat_state(session) is not ChatState.ENDED:
			return None
		try:
			p = self.run("bot", "chats", "--bot", bot, "--all", "--json", timeout=CHAT_TIMEOUT)
			if p.returncode != 0:
				return None
			return next((c["lastActivityAt"] / 1000 for c in self._json(p)["result"]["chats"] if c["id"] == session), None)
		except (OSError, subprocess.SubprocessError, KeyError, TypeError):
			return None

	def remove_worktree(self, selector: str) -> str:
		"""`orca worktree rm --worktree <selector> --force --json` (docs/site/content/docs/cli/reference.mdx): "" when Orca
		removed it, else why not. --force as `git worktree remove --force` before it: the caller has already checked the
		workspace is clean and pushed, and, for a worker's workspace, that its agent no longer works there. Without --force
		Orca would not spare a live agent either: it closes the workspace's agent sessions and refuses only when it cannot
		confirm they stopped (src/main/runtime/workspaces/removal/worktree-teardown.ts in github.com/stablyai/orca)."""
		try:
			p = self._call("worktree", "rm", "--worktree", selector, "--force", "--json")
		except OSError as e:
			return f"could not run {self.exe}: {e}"
		if p.returncode == 0:
			return ""
		try:
			return str(self._json(p)["error"]["message"])
		except (KeyError, TypeError):
			return (p.stderr or p.stdout).strip() or f"exit code {p.returncode}"

	def remove(self, id: str) -> bool:
		return self._call("automations", "remove", "--id", id, "--json").returncode == 0

	def disable(self, id: str) -> Result:
		return self._result(self._call("automations", "edit", id, "--disabled", "--json"))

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
		return self._result(self._call(*args, "--prompt", prompt, "--json"))

	def edit(self, id: str, *, agent: str, model: str, effort: str, prompt: str, timezone: str,
			trigger: str, precheck: str = "", grace: int | None = None) -> Result:
		args = ["automations", "edit", id, "--prompt", prompt, "--agent", agent, "--model", model, "--effort", effort,
			"--trigger", trigger, "--timezone", timezone, *self._gate(precheck, grace)]
		return self._result(self._call(*args, "--json"))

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

	# A bot's items (`orca bot item <command> --help`; src/cli/specs/bot-items.ts in github.com/stablyai/orca). Run from a
	# bot's chat, an item belongs to that bot; only that bot may change it, any other is refused with "belongs to another
	# bot" (src/main/bots/bot-items-writes.ts), and a caller that is no bot's chat may not write at all
	# (src/main/runtime/rpc/methods/bots-items-caller.ts). Each answers None or False when Orca refuses or does not answer.

	def _answer(self, *args: str, input: str | None = None) -> tuple[dict | None, str]:
		"""(Orca's JSON answer, "") or (None, why there is none)."""
		try:
			p = self.run(*args, "--json", input=input)
		except (OSError, subprocess.SubprocessError) as e:
			return None, f"could not run {self.exe}: {e}"
		d = self._json(p)
		if p.returncode == 0 and isinstance(d, dict):
			return d, ""
		try:
			why = str(d["error"]["message"])
		except (KeyError, TypeError):
			why = (p.stderr or p.stdout).strip() or f"exit code {p.returncode}"
		return None, f"orca {' '.join(a for a in args[:3] if not a.startswith('-'))}: {why}"

	def _item_call(self, *args: str, input: str | None = None) -> dict | None:
		d, why = self._answer(*args, input=input)
		if d is None:
			_say(why)
		return d

	def bots(self) -> list[str] | None:
		"""The names of the bots on this computer (`orca bot list --json`)."""
		d = self._item_call("bot", "list")
		try:
			return [str(b["name"]) for b in (d or {})["result"]["bots"]]
		except (KeyError, TypeError):
			return None

	def items(self, link: str, bot: str = "", closed: bool = False) -> list[dict] | None:
		"""The open items of `bot` (default: the calling bot) that link `link`, with `closed` the closed ones too; with no `link`,
		all its open items."""
		d = self._item_call("bot", "item", "list", *(["--all"] if closed else []), *(["--link", link] if link else []), "--limit", "100", *(["--bot", bot] if bot else []))
		try:
			return [i for i in (d or {})["result"]["items"] if isinstance(i, dict)]
		except (KeyError, TypeError):
			return None

	def add_item(self, title: str, description: str, link: str) -> str | None:
		"""A new item of the calling bot, linking `link`; its number. `add` takes only planned or in-progress, so a Needs
		you item needs a `set_item` after it. The number is the answer's `result.item.number` (`botItemJsonView` in
		src/cli/bots/bot-items.ts)."""
		d = self._item_call("bot", "item", "add", "--title", title, "--description-file", "-", "--link", link, input=description)
		try:
			return str((d or {})["result"]["item"]["number"])
		except (KeyError, TypeError):
			return None

	def add_item_for(self, bot: str, title: str, description: str, link: str) -> str:
		"""A new planned item on `bot`'s card, linking `link`; "" when Orca made it, else why not. The same call sends `bot`
		the request that wakes it; for the calling bot itself it is an ordinary item of its own, and nothing is sent (addItem
		in src/main/runtime/rpc/methods/bots-items-add.ts in github.com/stablyai/orca, v1.4.323). Orca refuses a bot that
		does not exist or is paused, as in `hand_over`."""
		return self._answer("bot", "item", "add", "--for", f"bot:{bot}", "--title", title, "--description-file", "-",
			"--link", link, input=description)[1]

	def set_item(self, number: str, status: str, comment: str, ask: str = "") -> bool:
		"""`ask`: a question under the comment, with a button for each of ANSWERS."""
		question = ["--ask", ask, *(x for a in ANSWERS for x in ("--option", a))] if ask else []
		return self._item_call("bot", "item", "set", number, "--status", status, "--comment-file", "-", *question, input=comment) is not None

	def _item_events(self, number: str) -> list[dict]:
		"""All events of an item, oldest first. Raises Unverified when Orca does not tell them to the end. One answer holds at
		most 50, with a `nextCursor`, the id to read on after, only when there are more (`bots.items.show` in
		src/main/runtime/rpc/methods/bots/items/bots-items.ts in github.com/stablyai/orca, v1.4.326)."""
		events: list[dict] = []
		read_from: list[str] = []
		while True:
			after = ["--after", read_from[-1]] if read_from else []
			d = self._item_call("bot", "item", "show", number, *after) or _untold(f"what happened on item {number}")
			page = d["result"]["events"]
			if not isinstance(page, list):
				_untold(f"what happened on item {number}")
			events += page
			if "nextCursor" not in d["result"]:
				return events
			cursor = d["result"]["nextCursor"]
			if not isinstance(cursor, str) or cursor in read_from:
				_untold(f"how the history of item {number} goes on")
			read_from.append(cursor)

	def owner_answers(self, link: str, ask: str) -> list[str]:
		"""What the owner answered to the question `ask` on any bot's item for `link`, closed items too, oldest first. Raises
		Unverified when Orca does not tell. Orca itself says who made each event: an answer given in its window or on the
		owner's phone is by `owner` (`ownerActor` in src/main/runtime/rpc/methods/bots/items/owner-person.ts), with a `person`
		when it is a teammate's; what the `orca` command writes is by `bot`, and from outside a bot's chat it writes nothing
		(`itemsWriter` in items-caller.ts there, both in github.com/stablyai/orca, v1.4.326)."""
		found: list[tuple[int, str]] = []
		try:
			for bot in self.bots() or _untold("which bots there are"):
				items = self.items(link, bot, closed=True)
				for item in _untold(f"the items of {bot}") if items is None else items:
					found += _owner_answers(self._item_events(str(item["number"])), ask)
		except (AttributeError, KeyError, TypeError) as e:
			raise Unverified(f"unexpected answer from Orca: {type(e).__name__}: {e}") from e
		return [text for _, text in sorted(found)]

	def close_item(self, number: str, reason: str) -> bool:
		"""`done --force`: without it, an item linking a PR that is still open is refused (`orca bot item done --help`), and
		leaving needs-human does not close the PR."""
		return self._item_call("bot", "item", "done", number, "--force", "--reason-file", "-", input=reason) is not None

	def ask_bot(self, bot: str, number: str, subject: str, body: str) -> bool:
		"""A handoff to the chat that owns `bot`'s item `number` (`orca orchestration send --help`)."""
		return self._item_call("orchestration", "send", "--to", f"bot:{bot}", "--item", number, "--type", "handoff",
			"--subject", subject, "--body-file", "-", input=body) is not None

	def hand_over(self, bot: str, subject: str, body: str) -> str:
		"""A handoff to `bot`'s Home Chat; "" when Orca took it, else why not. Orca refuses a bot that does not exist or is
		paused (src/main/bots/requests/bot-request-policy.ts in github.com/stablyai/orca)."""
		return self._answer("orchestration", "send", "--to", f"bot:{bot}", "--type", "handoff", "--subject", subject,
			"--body-file", "-", input=body)[1]


def _untold(what: str) -> NoReturn:
	raise Unverified(f"Orca did not say {what}")


def _owner_answers(events: list[dict], ask: str) -> list[tuple[int, str]]:
	"""(when, text) of each answer the owner gave to the question `ask` among one item's events."""
	asked = {e["id"] for e in events if any(q["prompt"] == ask for q in (e["data"].get("ask") or {}).get("questions", ()))}
	return [(e["at"], e["data"]["text"]) for e in events
		if e["actor"]["kind"] == "owner" and not e["actor"].get("person") and e["data"].get("answers") in asked]


APPROVE = "Approve"
ANSWERS = (APPROVE, "Send it back")
CHAT_TIMEOUT = 15  # seconds for each read of a chat's state, inside the tick's budget
MARK = "Raised by the factory on a move to needs-human; it closes when the work leaves needs-human."


def _say(why: str) -> None:
	print(f"factory: needs-you: {why}", file=sys.stderr)


def raise_needs_you(orca: Orca, link: str, title: str, reason: str, ask: str = "") -> bool:
	"""Put the Needs you flag on the calling bot's card for the work at `link`; False when Orca did not take it. The
	factory's own open item for it (its description ends with MARK) is reused, so a second move, or one after a half-done
	first, leaves one item. A bot's other items about the same work are left alone: the factory closes what it raises, and
	must never close a bot's own work."""
	found = orca.items(link)
	if found is None:
		return False
	mine = [str(i["number"]) for i in found if MARK in str(i.get("description") or "") and "number" in i]
	number: str | None
	if mine:
		number = mine[0]
	else:
		description = f"{reason}\n\nDecide on {link}, then move it out of needs-human (`factory stage`).\n\n{MARK}"
		number = orca.add_item(title, description, link)
		if number is None:
			return False
	return orca.set_item(number, "needs-you", reason, ask)


def _hand_down(orca: Orca, bot: str, number: str, link: str, reason: str, ask: str) -> None:
	"""Close the item, or, when Orca lets only its own bot close it, ask that bot to."""
	if not orca.close_item(number, reason):
		orca.ask_bot(bot, number, f"Close item {number}: {ask}",
			f"{link}: {reason} Close your item: `orca bot item done {number} --force --reason '{reason}'`")


def _take_down(orca: Orca, link: str, mark: str, reason: str, ask: str) -> None:
	"""Close, with `reason`, every bot's open item for `link` that carries `mark` in its description."""
	if not link:  # `items` without a link lists every item
		return
	for bot in orca.bots() or []:
		for item in orca.items(link, bot) or []:
			number = str(item.get("number", ""))
			if number and mark in str(item.get("description") or ""):
				_hand_down(orca, bot, number, link, reason, ask)


def close_needs_you(orca: Orca, link: str, where: str) -> None:
	"""Take the flag down when the work at `link` leaves needs-human. The bot that raised it is usually not the one moving the
	work on (Monica answers what Gilfoyle raised), and Orca lets only an item's own bot close it: so every bot's factory
	items for `link` are looked up, the caller's own are closed, and any other bot is asked to close its own. Item numbers
	are one series per computer (src/main/bots/bot-item-numbers.ts), so a number read from another bot's list names that
	item and no other."""
	_take_down(orca, link, MARK, f"Left needs-human: moved to {where}.", "its work left needs-human")


APPROVE_MARK = "Raised by `factory propose`; it closes when its issue is no longer open at factory:idea."
APPROVE_LINK = re.compile(r"A bot proposes (\S+?)\. ")


def approve_description(link: str, ask: str) -> str:
	"""The description of the Approve item for the proposal at `link`, which `sweep_approvals` reads the link back from."""
	return f"A bot proposes {link}. {ask}\n\n{APPROVE_MARK}"


def close_approvals(orca: Orca, link: str, reason: str) -> None:
	"""The proposal at `link` was decided: take down its Approve item, whichever bot's card it is on (as close_needs_you).
	A bot's own item about the same issue, or a needs-human flag for it, has another mark and stays."""
	_take_down(orca, link, APPROVE_MARK, reason, "its proposal was decided")


def sweep_approvals(orca: Orca, decided) -> None:
	"""Take down every open Approve item whose proposal `decided(issue link)` answers with a reason (None: still waiting, or
	not known). This catches a decision made on GitHub, where `factory stage` never runs."""
	for bot in orca.bots() or []:
		for item in orca.items("", bot) or []:
			desc = str(item.get("description") or "")
			found = APPROVE_LINK.search(desc)
			if found and APPROVE_MARK in desc and "number" in item and (reason := decided(found.group(1))):
				_hand_down(orca, bot, str(item["number"]), found.group(1), reason, "its proposal was decided")
