"""propose (the one way the Improver, the codebase health check and the Medic file an issue, #51) over the GitHub fake."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from factory import orca as orcas
from factory.config import Config
from factory.errors import Die, Usage
from fakegithub import Rig
from line import propose
from test_needs_you import FakeItems, quietly

BODY = "## Root cause\nThe lease outlived the run.\n\nNeeds: retrospective → by hand\n"


class ProposeTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()
		cls.tmp = tempfile.TemporaryDirectory()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()
		cls.tmp.cleanup()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh
		self.ctx = self.rig.ctx
		self.cards = FakeItems(me="Laurie", bots=("Laurie", "Monica"))

	def propose(self, *args: str) -> str:
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			self.assertEqual(0, propose.run(self.ctx, self.rig.tracker, self.rig.forge, list(args), orca=self.cards.orca()))
		return out.getvalue()

	def body_file(self, text: str) -> str:
		p = Path(self.tmp.name) / "body.md"
		p.write_text(text, encoding="utf-8")
		return str(p)

	def test_it_creates_one_issue_at_idea_with_no_builder_or_size_label(self):
		out = self.propose("Check the lease first", self.body_file(BODY))
		issues = [it for it in self.gh.items.values() if not it["pr"]]
		self.assertEqual(1, len(issues))
		self.assertEqual(["factory:idea"], issues[0]["labels"])
		self.assertEqual(("Check the lease first", BODY.rstrip("\n")), (issues[0]["title"], issues[0]["body"]))
		self.assertEqual(f"ISSUE={issues[0]['number']}\n", out)

	def test_the_run_log_records_proposed(self):
		self.propose("Check the lease first", self.body_file(BODY))
		n = next(iter(self.gh.items))
		self.assertEqual([(f"issue#{n}", "proposed", "opened")], [(r["ref"], r["result"], r["outcome"]) for r in self.rig.runs()])

	def navigator(self, name: str) -> None:
		self.ctx = dataclasses.replace(self.ctx, cfg=Config({"FACTORY_REPO": self.rig.settings.repo, "FACTORY_NAVIGATOR_BOT": name}, {}))

	def card(self) -> tuple:
		"""(bot, title, status) of the one item there is, which links the filed issue."""
		(it,) = self.cards.items
		self.assertEqual([f"https://github.com/{self.rig.settings.repo}/issues/{next(iter(self.gh.items))}"], it["links"])
		return it["bot"], it["title"], it["status"]

	def test_the_Navigators_card_gets_a_planned_item_and_nothing_asks_the_owner(self):
		"""#291"""
		self.propose("Check the lease first", self.body_file(BODY))
		self.assertEqual(("Monica", "Proposal: Check the lease first", "planned"), self.card())
		self.assertEqual((["Monica"], []), (self.cards.woken, self.cards.sent))
		self.assertEqual([""], [r["note"] for r in self.rig.runs()])

	def test_the_Navigator_is_FACTORY_NAVIGATOR_BOT(self):
		self.navigator("Ada")
		self.cards.names.append("Ada")
		self.propose("Check the lease first", self.body_file(BODY))
		self.assertEqual("Ada", self.card()[0])

	def test_the_Navigators_own_proposal_is_a_planned_item_on_its_own_card(self):
		self.cards.me = "Monica"
		self.propose("Check the lease first", self.body_file(BODY))
		self.assertEqual(("Monica", "Proposal: Check the lease first", "planned"), self.card())

	def test_without_a_Navigator_bot_the_filing_bots_card_asks_the_owner_and_the_run_log_says_why(self):
		self.navigator("Nobody")
		quietly(self.propose, "Check the lease first", self.body_file(BODY))
		self.assertEqual(("Laurie", "Approve: Check the lease first", "needs-you"), self.card())
		(line,) = self.rig.runs()
		self.assertIn("could not give it to Nobody: orca bot item add: There is no bot named Nobody", line["note"])

	def test_the_sweep_finds_the_issue_in_the_item_propose_writes(self):
		self.propose("Check the lease first", self.body_file(BODY))
		(it,) = self.cards.items
		asked = []
		quietly(orcas.sweep_approvals, self.cards.orca(), lambda link: asked.append(link) or "Decided: the issue was closed.")
		self.assertEqual((it["links"], [("bot:Monica", "1")]), (asked, [(m["to"], m["item"]) for m in self.cards.sent]))

	def test_a_move_by_the_Navigator_closes_the_item_that_now_asks_the_owner(self):
		self.propose("Check the lease first", self.body_file(BODY))
		(it,) = self.cards.items
		it["status"] = "needs-you"
		self.cards.me = "Monica"
		orcas.close_approvals(self.cards.orca(), it["links"][0], "Decided: the issue moved to ready.")
		self.assertEqual("done", it["status"])

	def test_the_issue_is_filed_when_orca_refuses_the_item(self):
		self.cards.fail = {"add"}
		out = []
		err = quietly(lambda: out.append(self.propose("Check the lease first", self.body_file(BODY))))
		self.assertEqual([f"ISSUE={next(iter(self.gh.items))}\n"], out)
		self.assertEqual([], self.cards.items)
		self.assertIn("orca bot item add: refused", err)
		(line,) = self.rig.runs()
		self.assertEqual("proposed", line["result"])
		self.assertIn("no item on the filing bot's card either", line["note"])

	def test_a_filed_issue_that_cannot_be_read_is_handed_in_all_the_same(self):
		"""#278: the read gives only the link, which the project's address and the number give too."""
		self.gh.fail("GET", "/issues/")
		self.propose("Check the lease first", self.body_file(BODY))
		self.assertEqual(("Monica", "Proposal: Check the lease first", "planned"), self.card())
		self.assertEqual([""], [r["note"] for r in self.rig.runs()])

	def test_the_run_log_says_when_the_item_did_not_get_its_flag(self):
		"""#278: the filing bot's item stayed planned, so nobody was asked, and nothing said so."""
		self.navigator("Nobody")
		self.cards.fail = {"set"}
		quietly(self.propose, "Check the lease first", self.body_file(BODY))
		self.assertEqual(("Laurie", "Approve: Check the lease first", "planned"), self.card())
		(line,) = self.rig.runs()
		self.assertIn("; item 1 on the filing bot's card stays planned: Orca did not take its Needs you flag", line["note"])

	def test_a_failed_print_still_leaves_the_run_log_line(self):
		with mock.patch("builtins.print", side_effect=OSError("closed")), self.assertRaises(OSError):
			propose.run(self.ctx, self.rig.tracker, self.rig.forge, ["Check the lease first", self.body_file(BODY)], orca=self.cards.orca())
		self.assertEqual(["proposed"], [r["result"] for r in self.rig.runs()])

	def test_a_propose_stopped_after_filing_still_leaves_its_run_log_line(self):
		def stop(*args, **kwargs):
			raise KeyboardInterrupt
		orca = self.cards.orca()
		orca.run = stop
		with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
			propose.run(self.ctx, self.rig.tracker, self.rig.forge, ["Check the lease first", self.body_file(BODY)], orca=orca)
		self.assertEqual([(f"issue#{next(iter(self.gh.items))}", "proposed", "propose stopped before the hand-in finished")],
			[(r["ref"], r["result"], r["note"]) for r in self.rig.runs()])

	def test_a_body_without_a_needs_line_is_refused_and_files_nothing(self):
		with self.assertRaises(Die) as e:
			self.propose("Check the lease first", self.body_file("## Root cause\nThe lease outlived the run.\n"))
		self.assertIn("Needs:", str(e.exception))
		self.assertEqual({}, self.gh.items)
		self.assertEqual([], self.rig.runs())
		self.assertEqual([], self.cards.calls)

	def test_a_missing_body_file_is_refused(self):
		with self.assertRaises(Die):
			self.propose("Check the lease first", str(Path(self.tmp.name) / "missing.md"))
		self.assertEqual({}, self.gh.items)

	def test_wrong_arguments_are_a_usage_error(self):
		for args in ((), ("Only a title",), ("", self.body_file(BODY)), ("Title", self.body_file(BODY), "factory:ready")):
			with self.subTest(args=args), self.assertRaises(Usage):
				self.propose(*args)


if __name__ == "__main__":
	unittest.main()
