"""The Needs you flag a move to needs-human puts on a bot's card in Orca, and takes down when the work leaves it (#41),
over a fake `orca` that keeps each bot's items the way Orca does: a bot changes only its own."""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import unittest
from unittest import mock

from factory import notify, orca as orcas, owed
from factory.orca import MARK, Orca
from factory.ports import Unverified
from factorytest import TempRepo

LINK = "https://github.com/acme/app/issues/41"


EVENTS_PAGE = 50  # the most events one `show` gives: BOT_ITEM_LIMITS.eventsPage in src/shared/bots/items/bot-items.ts, Orca v1.4.326


class FakeItems:
	"""`orca bot ...` and `orca orchestration send`, answered from memory, as the bot `me` calls them; None: from no bot's chat."""

	def __init__(self, me: str | None = "Gilfoyle", bots=("Gilfoyle", "Monica")):
		self.me, self.names = me, list(bots)
		self.items: list[dict] = []
		self.calls: list[list[str]] = []
		self.sent: list[dict] = []
		self.ticks = 0
		self.woken: list[str] = []    # the bots an item was added for by another bot: Orca sends them the request
		self.fail: set[str] = set()   # subcommands (add, set, done, list) that fail

	def orca(self) -> Orca:
		o = Orca(exe="orca")
		o.run = self.run
		return o

	def item(self, bot: str, title: str = "x", description: str = MARK, link: str = LINK, status: str = "in-progress") -> dict:
		it = {"number": len(self.items) + 1, "bot": bot, "title": title, "description": description, "links": [link],
			"status": status, "comments": [], "events": []}
		self.items.append(it)
		return it

	def event(self, it: dict, kind: str, **data) -> str:
		self.ticks += 1
		it["events"].append({"id": f"e{self.ticks}", "kind": "commented", "actor": {"kind": kind}, "data": data, "at": self.ticks})
		return it["events"][-1]["id"]

	def press(self, it: dict, text: str, kind: str = "owner", **actor) -> None:
		"""`kind` answers the item's last question."""
		asked = [e["id"] for e in it["events"] if "ask" in e["data"]][-1]
		self.event(it, kind, text=text, answers=asked)
		it["events"][-1]["actor"].update(actor)

	def run(self, *args: str, input: str | None = None, timeout=None) -> subprocess.CompletedProcess:
		args = list(args)
		self.calls.append(args)
		opts = dict(zip(args[::1], args[1::1]))
		text = lambda flag: input if opts.get(flag) == "-" else opts.get(flag.removesuffix("-file"), "")
		cmd = args[2] if args[:2] == ["bot", "item"] else args[1]
		if cmd in self.fail:
			return self._answer(1, error="refused")
		if self.me is None and args[:2] == ["bot", "item"] and "--bot" not in opts and cmd != "show":
			return self._answer(1, error="Only a bot writes items, from one of its own chats.")
		if args[:2] == ["bot", "list"]:
			return self._answer(0, {"bots": [{"name": n} for n in self.names]})
		if args[:2] == ["orchestration", "send"]:
			self.sent.append({"to": opts["--to"], "type": opts["--type"], "subject": opts["--subject"], "item": opts.get("--item"),
				"body": text("--body-file")})
			return self._answer(0, {})
		if cmd == "list":
			bot = opts.get("--bot", self.me)
			found = [i for i in self.items if i["bot"] == bot and opts.get("--link", i["links"][0]) in i["links"]
				and ("--all" in args or i["status"] not in ("done", "canceled"))]
			return self._answer(0, {"items": found})
		if cmd == "add":
			name = opts.get("--for", f"bot:{self.me}").removeprefix("bot:")
			if name not in self.names:
				return self._answer(1, error=f"There is no bot named {name} on this computer")
			if name != self.me:
				self.woken.append(name)
			it = self.item(name, opts["--title"], text("--description-file"), opts["--link"], "planned")
			return self._answer(0, {"item": it})
		it = next(i for i in self.items if str(i["number"]) == args[3])
		if cmd == "show":
			after = int(opts.get("--after", "e0").removeprefix("e"))
			later = [e for e in it["events"] if int(e["id"].removeprefix("e")) > after]
			page = later[:EVENTS_PAGE]
			return self._answer(0, {"item": it, "events": page, **({"nextCursor": page[-1]["id"]} if len(later) > EVENTS_PAGE else {})})
		if it["bot"] != self.me:
			return self._answer(1, error=f"Item {it['number']} belongs to another bot. Read it, or ask its bot.")
		if cmd == "set":
			it["status"] = opts["--status"]
			it["comments"].append(text("--comment-file"))
			if "--ask" in opts:
				options = [{"label": args[i + 1]} for i, a in enumerate(args) if a == "--option"]
				self.event(it, "bot", text=text("--comment-file"), ask={"questions": [{"prompt": opts["--ask"], "options": options}]})
		elif cmd == "done":
			assert "--force" in args, "done without --force is refused while an open PR is linked"
			it["status"] = "done"
			it["comments"].append(text("--reason-file"))
		return self._answer(0, {"item": it})

	@staticmethod
	def _answer(code: int, result=None, error: str = "") -> subprocess.CompletedProcess:
		body = {"ok": True, "result": result} if not code else {"ok": False, "error": {"message": error}}
		return subprocess.CompletedProcess([], code, json.dumps(body), "")

	def open(self) -> list[dict]:
		return [i for i in self.items if i["status"] not in ("done", "canceled")]


def quietly(fn, *args, **kw) -> str:
	err = io.StringIO()
	with contextlib.redirect_stderr(err):
		fn(*args, **kw)
	return err.getvalue()


class RaiseTest(unittest.TestCase):
	def test_a_move_to_needs_human_makes_one_needs_you_item_linked_to_the_work(self):
		fake = FakeItems()
		orcas.raise_needs_you(fake.orca(), LINK, "#41: needs-you flag", "gate failed 3 times")
		(it,) = fake.items
		self.assertEqual(("Gilfoyle", "#41: needs-you flag", [LINK], "needs-you"), (it["bot"], it["title"], it["links"], it["status"]))
		self.assertTrue(it["description"].startswith("gate failed 3 times\n"))

	def test_a_second_move_updates_the_same_item_with_the_new_reason(self):
		fake = FakeItems()
		orcas.raise_needs_you(fake.orca(), LINK, "#41: t", "first")
		fake.items[0]["status"] = "in-progress"  # the owner answered
		orcas.raise_needs_you(fake.orca(), LINK, "#41: t", "second")
		(it,) = fake.items
		self.assertEqual(("needs-you", ["first", "second"]), (it["status"], it["comments"]))

	def test_a_first_move_that_stopped_after_add_is_finished_by_the_next_without_a_second_item(self):
		fake = FakeItems()
		fake.fail = {"set"}
		quietly(orcas.raise_needs_you, fake.orca(), LINK, "#41: t", "first")
		fake.fail = set()
		orcas.raise_needs_you(fake.orca(), LINK, "#41: t", "second")
		self.assertEqual([("needs-you", ["second"])], [(i["status"], i["comments"]) for i in fake.items])
		self.assertEqual(1, sum(c[:3] == ["bot", "item", "add"] for c in fake.calls))

	def test_a_bots_own_item_about_the_same_work_is_left_alone(self):
		fake = FakeItems()
		own = fake.item("Gilfoyle", "Review of #41", description="my review notes")
		orcas.raise_needs_you(fake.orca(), LINK, "#41: t", "why")
		self.assertEqual(("in-progress", []), (own["status"], own["comments"]))
		self.assertEqual(2, len(fake.open()))


class OwnerAnswerTest(unittest.TestCase):
	"""What tells the owner's approval from a bot's (#160): Orca's own record of who answered."""
	ASK = "May PR #7 be merged?"

	def setUp(self):
		self.fake = FakeItems()
		orcas.raise_needs_you(self.fake.orca(), LINK, "PR #7: t", "why", self.ASK)
		(self.item,) = self.fake.items

	def answers(self, ask: str = ASK, me: str | None = None) -> list[str]:
		self.fake.me = me
		return self.fake.orca().owner_answers(LINK, ask)

	def test_the_owner_s_answers_are_read_outside_a_chat_oldest_first_also_from_a_closed_item(self):
		self.fake.press(self.item, "Send it back")
		self.fake.press(self.item, "Approve")
		self.item["status"] = "done"
		self.assertEqual(["Send it back", "Approve"], self.answers())

	def test_the_question_has_a_button_for_each_answer(self):
		(question,) = self.item["events"][0]["data"]["ask"]["questions"]
		self.assertEqual([{"label": a} for a in orcas.ANSWERS], question["options"])

	def test_an_answer_that_is_not_the_owner_s_own_does_not_count(self):
		self.fake.press(self.item, "Approve", "bot")
		self.fake.press(self.item, "Approve", person={"accountId": "a1", "name": "A teammate"})
		self.fake.event(self.item, "owner", text="Approve")  # a remark, which answers no question
		self.assertEqual([], self.answers())

	def test_an_answer_to_another_question_does_not_count(self):
		orcas.raise_needs_you(self.fake.orca(), LINK, "PR #7: t", "why", "May PR #7 be closed?")
		self.fake.press(self.item, "Approve")
		self.assertEqual([], self.answers())
		self.assertEqual(["Approve"], self.answers("May PR #7 be closed?"))

	def test_orca_not_telling_is_never_no_answer(self):
		for cmd in ("list", "show"):
			with self.subTest(cmd):
				self.fake.fail = {cmd}
				with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(Unverified):
					self.answers()

	def remarks(self, count: int) -> None:
		for _ in range(count):
			self.fake.event(self.item, "bot", text="a remark")

	def shows(self) -> list[list[str]]:
		return [c for c in self.fake.calls if c[:3] == ["bot", "item", "show"]]

	def test_an_answer_past_the_first_page_counts_after_the_ones_before_it(self):
		self.fake.press(self.item, "Approve")
		self.remarks(2 * EVENTS_PAGE)
		self.fake.press(self.item, "Send it back")
		self.assertEqual(["Approve", "Send it back"], self.answers())

	def test_an_item_that_fits_one_page_is_asked_for_once(self):
		self.fake.press(self.item, "Approve")
		self.remarks(EVENTS_PAGE - len(self.item["events"]))
		self.assertEqual(["Approve"], self.answers())
		self.assertEqual(1, len(self.shows()))

	def test_a_later_page_that_cannot_be_read_hides_the_answers_before_it(self):
		self.fake.press(self.item, "Approve")
		self.remarks(EVENTS_PAGE)
		real = self.fake.run
		pages = {
			"refused": self.fake._answer(1, error="refused"),
			"no events": self.fake._answer(0, {"item": self.item}),
			"a cursor that is no event id": self.fake._answer(0, {"events": [], "nextCursor": None}),
			"a cursor that does not move on": self.fake._answer(0, {"events": [], "nextCursor": f"e{EVENTS_PAGE}"}),
		}
		for name, page in pages.items():
			with self.subTest(name):
				# A third page would end the history: only the check on the second one can raise.
				later = iter([page, self.fake._answer(0, {"events": []})])
				self.fake.run = lambda *a, **kw: next(later) if "--after" in a else real(*a, **kw)
				with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(Unverified):
					self.answers()


class CloseTest(unittest.TestCase):
	def test_a_move_out_of_needs_human_closes_the_item_saying_where_it_went(self):
		fake = FakeItems()
		orcas.raise_needs_you(fake.orca(), LINK, "#41: t", "why")
		quietly(orcas.close_needs_you, fake.orca(), LINK, "ready")
		self.assertEqual([], fake.open())
		self.assertEqual("Left needs-human: moved to ready.", fake.items[0]["comments"][-1])

	def test_another_bots_item_is_handed_to_that_bot_to_close(self):
		fake = FakeItems(me="Monica")
		theirs = fake.item("Gilfoyle", status="needs-you")
		quietly(orcas.close_needs_you, fake.orca(), LINK, "ready")
		self.assertEqual("needs-you", theirs["status"])
		(sent,) = fake.sent
		self.assertEqual(("bot:Gilfoyle", "1"), (sent["to"], sent["item"]))
		self.assertIn(LINK, sent["body"])
		self.assertIn("orca bot item done 1 --force", sent["body"])

	def test_without_a_link_no_item_is_taken_down(self):
		fake = FakeItems()
		flag = fake.item("Gilfoyle", status="needs-you")
		orcas.close_needs_you(fake.orca(), "", "ready")
		self.assertEqual("needs-you", flag["status"])

	def test_items_the_factory_did_not_raise_stay_open(self):
		fake = FakeItems()
		own = fake.item("Gilfoyle", description="my review notes")
		quietly(orcas.close_needs_you, fake.orca(), LINK, "ready")
		self.assertEqual(("in-progress", []), (own["status"], fake.sent))


APPROVE = orcas.approve_description(LINK, "Approve it.")


class ApproveTest(unittest.TestCase):
	"""#125: the Approve item is open exactly while its issue is open at factory:idea."""

	def test_a_move_out_of_idea_closes_the_item_saying_where_the_issue_went(self):
		fake = FakeItems(me="Laurie", bots=("Laurie",))
		it = fake.item("Laurie", "Approve: t", APPROVE, status="needs-you")
		orcas.close_approvals(fake.orca(), LINK, "Decided: the issue moved to ready.")
		self.assertEqual(("done", ["Decided: the issue moved to ready."]), (it["status"], it["comments"]))

	def test_another_bots_item_is_handed_to_that_bot_to_close(self):
		fake = FakeItems(me="Monica", bots=("Monica", "Laurie"))
		theirs = fake.item("Laurie", "Approve: t", APPROVE, status="needs-you")
		quietly(orcas.close_approvals, fake.orca(), LINK, "Decided: the issue moved to ready.")
		self.assertEqual("needs-you", theirs["status"])
		(sent,) = fake.sent
		self.assertEqual(("bot:Laurie", "1"), (sent["to"], sent["item"]))
		self.assertIn("orca bot item done 1 --force", sent["body"])

	def test_a_bots_own_item_and_a_needs_human_flag_for_the_same_issue_stay_open(self):
		fake = FakeItems(me="Laurie", bots=("Laurie",))
		own = fake.item("Laurie", "Review of #41", description="my notes")
		flag = fake.item("Laurie", "#41: t", description=MARK, status="needs-you")
		orcas.close_approvals(fake.orca(), LINK, "Decided: the issue moved to ready.")
		self.assertEqual([("in-progress", []), ("needs-you", [])], [(i["status"], i["comments"]) for i in (own, flag)])

	def sweep(self, fake: FakeItems, decided) -> list[str]:
		asked = []
		quietly(orcas.sweep_approvals, fake.orca(), lambda link: asked.append(link) or decided(link))
		return asked

	def test_the_sweep_closes_an_item_whose_issue_was_decided_and_keeps_one_still_at_idea(self):
		fake = FakeItems(me="Laurie", bots=("Laurie",))
		other = "https://github.com/acme/app/issues/42"
		done = fake.item("Laurie", "Approve: a", APPROVE, status="needs-you")
		waiting = fake.item("Laurie", "Approve: b", APPROVE.replace(LINK, other), link=other, status="needs-you")
		asked = self.sweep(fake, lambda link: "Decided: the issue was closed." if link == LINK else None)
		self.assertEqual({LINK, other}, set(asked))
		self.assertEqual([("done", ["Decided: the issue was closed."]), ("needs-you", [])],
			[(i["status"], i["comments"]) for i in (done, waiting)])

	def test_the_sweep_leaves_other_items_alone_and_does_not_ask_about_them(self):
		fake = FakeItems(me="Laurie", bots=("Laurie",))
		fake.item("Laurie", "Review of #41", description="my notes")
		fake.item("Laurie", "#41: t", description=MARK, status="needs-you")
		self.assertEqual([], self.sweep(fake, lambda link: "Decided"))
		self.assertEqual(2, len(fake.open()))

	def test_the_sweep_hands_another_bots_item_to_that_bot(self):
		fake = FakeItems(me="Monica", bots=("Monica", "Laurie"))
		fake.item("Laurie", "Approve: t", APPROVE, status="needs-you")
		self.sweep(fake, lambda link: "Decided: the issue was closed.")
		self.assertEqual(["bot:Laurie"], [s["to"] for s in fake.sent])

	def test_when_orca_refuses_the_sweep_logs_why_and_raises_nothing(self):
		fake = FakeItems(me="Laurie", bots=("Laurie",))
		it = fake.item("Laurie", "Approve: t", APPROVE, status="needs-you")
		fake.fail = {"done", "send"}
		err = quietly(orcas.sweep_approvals, fake.orca(), lambda link: "Decided: closed.")
		self.assertEqual("needs-you", it["status"])
		self.assertIn("orca bot item done: refused", err)


class HandOverTest(unittest.TestCase):
	"""#236: a job handed to a bot by message, about none of its items."""

	def test_the_bot_gets_a_handoff_and_no_reason_comes_back(self):
		fake = FakeItems()
		self.assertEqual("", notify.hand_over("Monica", "PR 7 came back 2 times", "Read \"both\" reports.\n", orca=fake.orca()))
		self.assertEqual([{"to": "bot:Monica", "type": "handoff", "subject": "PR 7 came back 2 times", "item": None,
			"body": "Read \"both\" reports.\n"}], fake.sent)

	def test_a_refusal_comes_back_as_orcas_reason(self):
		fake = FakeItems()
		fake.fail = {"send"}
		self.assertEqual("orca orchestration send: refused", notify.hand_over("Nobody", "s", "b", orca=fake.orca()))

	def test_an_orca_that_is_missing_or_hangs_comes_back_as_a_reason(self):
		for error in (FileNotFoundError("no orca here"), subprocess.TimeoutExpired("orca", 30)):
			o = Orca(exe="orca")
			o.run = mock.Mock(side_effect=error)
			with self.subTest(error=error):
				self.assertEqual(f"could not run orca: {error}", notify.hand_over("Monica", "s", "b", orca=o))


class UnreachableTest(unittest.TestCase):
	def ctx(self):
		repo = TempRepo()
		self.addCleanup(repo.close)
		return repo.ctx()

	def orca(self, error: Exception) -> Orca:
		o = Orca(exe="orca")
		def run(*a, **kw):
			raise error
		o.run = run
		return o

	def test_needs_human_still_alerts_and_logs_why_there_is_no_flag(self):
		alerts = []
		ctx = self.ctx()
		err = quietly(notify.needs_human, ctx, "issue#41", "41", "why", lambda cmd, **kw: alerts.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""),
			link=LINK, title="#41: t", orca=self.orca(FileNotFoundError("no orca here")))
		self.assertEqual(1, len(alerts))
		self.assertIn("factory: needs-you: could not run orca: no orca here", err)
		self.assertEqual([("issue#41", LINK, "why")], [(f["ref"], f["link"], f["reason"]) for f in owed.flags(ctx)])

	def test_a_hung_orca_is_logged_not_raised(self):
		err = quietly(notify.left_needs_human, self.ctx(), LINK, "ready", orca=self.orca(subprocess.TimeoutExpired("orca", 30)))
		self.assertIn("factory: needs-you: could not run orca", err)

	def test_a_refusal_is_logged_with_orcas_reason(self):
		fake = FakeItems()
		fake.fail = {"list"}
		err = quietly(orcas.raise_needs_you, fake.orca(), LINK, "#41: t", "why")
		self.assertEqual([], fake.items)
		self.assertIn("factory: needs-you: orca bot item list: refused", err)


if __name__ == "__main__":
	unittest.main()
