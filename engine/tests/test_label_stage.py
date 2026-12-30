"""label and stage (the books of the stage labels, by hand or from an agent) over the GitHub fake. Ported from the label and
stage scripts, which had no test of their own; each test names the behavior it keeps."""
from __future__ import annotations

import contextlib
import functools
import io
import unittest
from unittest import mock

from factory import label, notify, stage
from factory.errors import Die, Usage
from factory.orca import Orca
from factorytest import TempRepo
from fakegithub import Rig

REAL_NEEDS_HUMAN = notify.needs_human  # taken before a Rig replaces it with its recorder


RUN_APP = 'FACTORY_RUN_APP="./run-the-app.sh"\n'  # with the shipped table's qa-batch row, what +qa:batch needs (#376)


class LabelStageCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig(RUN_APP)

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh

	def label(self, *args: str) -> int:
		return label.run(self.rig.ctx, self.rig.tracker, self.rig.forge, list(args))

	def stage(self, *args: str) -> int:
		return stage.run(self.rig.ctx, self.rig.tracker, self.rig.forge, list(args))


class LabelTest(LabelStageCase):
	def test_labels_are_added_and_removed_on_an_issue(self):
		n = self.gh.add_issue(labels=["factory:ready", "size:S"])
		self.assertEqual(0, self.label(str(n), "+needs:arch", "-size:S", "+from:marketing"))
		self.assertEqual({"factory:ready", "needs:arch", "from:marketing"}, self.gh.labels(n))

	def test_a_PR_is_labeled_through_the_forge_with_pr(self):
		"""label <number> on a pull request (the QA batch queue)"""
		n = self.gh.add_pr(labels=["factory:qa"])
		self.assertEqual(0, self.label("pr", str(n), "+qa:batch"))
		self.assertEqual({"factory:qa", "qa:batch"}, self.gh.labels(n))

	def test_pr_goes_to_the_forge_and_without_it_to_the_tracker(self):
		"""a change may live on another system than the items, so `pr` names the forge"""
		with mock.patch.object(self.rig.forge, "set_flags") as on_forge, mock.patch.object(self.rig.tracker, "set_flags") as on_tracker:
			self.label("pr", "5", "+a")
			on_forge.assert_called_once_with("5", ["a"], [])
			on_tracker.assert_not_called()
			self.label("ABC-5", "+b", "-c")
			on_tracker.assert_called_once_with("ABC-5", ["b"], ["c"])

	def test_a_PR_number_works_without_pr_too_on_GitHub(self):
		n = self.gh.add_pr(labels=[])
		self.label(str(n), "+qa:batch")
		self.assertEqual({"qa:batch"}, self.gh.labels(n))

	def test_a_label_already_there_or_already_gone_is_not_an_error(self):
		n = self.gh.add_issue(labels=["size:S"])
		self.assertEqual(0, self.label(str(n), "+size:S", "-qa:batch"))
		self.assertEqual({"size:S"}, self.gh.labels(n))

	def test_an_argument_without_plus_or_minus_is_refused_before_any_write(self):
		n = self.gh.add_issue()
		for bad in ("size:S", "+", "-", ""):
			with self.assertRaises(Die) as e:
				self.label(str(n), "+ok", bad)
			self.assertIn(f"argument '{bad}' must start with + or -", str(e.exception))
		self.assertEqual([], [m for m, _ in self.gh.calls if m != "GET"])

	def test_an_id_and_at_least_one_edit_are_needed(self):
		for args in ((), ("5",), ("pr",), ("pr", "5")):
			with self.assertRaises(Usage):
				self.label(*args)

	def test_a_write_the_forge_refuses_is_a_clean_failure(self):
		n = self.gh.add_issue()
		self.gh.fail("POST", "labels", 500)
		with self.assertRaises(Die) as e:
			self.label(str(n), "+size:S")
		self.assertIn(f"could not change the labels on #{n}", str(e.exception))


class BatchLabelTest(LabelStageCase):
	"""#376: +qa:batch promises a later batch run, so it is refused where none can happen"""

	def setUp(self):
		super().setUp()
		self.repo = TempRepo()
		self.addCleanup(self.repo.close)
		self.table = self.repo.factory / "stations.tsv"
		self.with_row = self.table.read_text(encoding="utf-8")
		self.without_row = "".join(x for x in self.with_row.splitlines(True) if "factory has-qa-batch" not in x)
		self.assertNotEqual(self.with_row, self.without_row)
		self.pr = self.gh.add_pr(labels=["factory:qa"])

	def label_here(self, *args: str) -> int:
		return label.run(self.repo.ctx(), self.rig.tracker, self.rig.forge, ["pr", str(self.pr), *args])

	def refused(self, *args: str) -> str:
		with self.assertRaises(Die) as e:
			self.label_here(*args)
		self.assertEqual({"factory:qa"}, self.gh.labels(self.pr))
		self.assertEqual([], [m for m, _ in self.gh.calls if m != "GET"])
		return str(e.exception)

	def test_without_the_station_no_label_changes_and_the_message_names_it(self):
		self.table.write_text(self.without_row, encoding="utf-8")
		self.repo.append_config(RUN_APP)
		why = self.refused("+size:S", "+qa:batch", "-factory:qa")
		self.assertIn("`factory has-qa-batch`", why)
		self.assertNotIn("FACTORY_RUN_APP", why)
		self.assertIn("check the change now", why)

	def test_without_a_command_that_starts_the_app_the_message_names_the_setting(self):
		why = self.refused("+qa:batch")
		self.assertIn("FACTORY_RUN_APP is empty", why)
		self.assertNotIn("has-qa-batch", why)

	def test_the_table_on_the_PC_counts_not_the_checkouts(self):
		self.repo.append_config(RUN_APP)
		self.table.write_text(self.without_row, encoding="utf-8")
		entry = self.repo.add_entry(stations=self.with_row)
		self.assertEqual(0, self.label_here("+qa:batch"))
		self.assertEqual({"factory:qa", "qa:batch"}, self.gh.labels(self.pr))
		self.label_here("-qa:batch")
		self.gh.calls.clear()
		self.table.write_text(self.with_row, encoding="utf-8")
		(entry / "stations.tsv").write_text(self.without_row, encoding="utf-8")
		self.assertIn("`factory has-qa-batch`", self.refused("+qa:batch"))

	def test_a_table_that_cannot_be_read_refuses_only_this_label(self):
		self.repo.append_config(RUN_APP)
		self.table.write_text("not a station row\n", encoding="utf-8")
		self.assertIn("a station row needs at least 6", self.refused("+qa:batch"))
		self.table.unlink()
		self.assertIn("stations.tsv", self.refused("+qa:batch"))
		self.assertEqual(0, self.label_here("+qa:batch-done", "-qa:batch"))
		self.assertEqual({"factory:qa", "qa:batch-done"}, self.gh.labels(self.pr))


class StageTest(LabelStageCase):
	def test_an_issue_moves_to_the_stage_and_loses_the_others(self):
		n = self.gh.add_issue(labels=["factory:ready", "builder:opus"])
		self.assertEqual(0, self.stage("issue", str(n), "arch"))
		self.assertEqual({"factory:arch", "builder:opus"}, self.gh.labels(n))

	def test_a_PR_moves_too_and_leaving_needs_human_clears_the_mouse_mark(self):
		n = self.gh.add_pr(labels=["factory:needs-human", "qa:needs-mouse"])
		self.stage("pr", str(n), "qa")
		self.assertEqual({"factory:qa"}, self.gh.labels(n))

	def test_the_reason_is_commented_and_logged(self):
		n = self.gh.add_issue(labels=["factory:building"])
		self.stage("issue", str(n), "needs-human", "gate failed 3 times: lint")
		self.assertEqual(["→ **needs-human**: gate failed 3 times: lint"], self.gh.comments(n))
		(line,) = self.rig.runs()
		self.assertEqual(("stage", f"issue#{n}", "needs-human", "gate failed 3 times: lint", "board", "needs-human"),
			(line["station"], line["ref"], line["result"], line["note"], line["role"], line["outcome"]))

	def test_needs_human_alerts_the_owner_once_with_the_number_and_the_reason(self):
		"""#30: the engine sends the alert itself"""
		n = self.gh.add_issue(labels=["factory:building"])
		self.stage("issue", str(n), "needs-human", "gate failed 3 times: lint")
		self.assertEqual([(str(n), "gate failed 3 times: lint")], self.rig.alerts)

	def test_a_move_to_any_other_stage_sends_no_alert(self):
		n = self.gh.add_pr(labels=["factory:review"])
		self.stage("pr", str(n), "rework", "see the review")
		self.assertEqual([], self.rig.alerts)

	def test_an_alert_that_cannot_be_shown_does_not_fail_the_move(self):
		n = self.gh.add_issue(labels=["factory:building"])
		def raises(*a, **kw):
			raise OSError("no powershell here")
		unreachable = Orca(exe="orca")
		unreachable.run = raises
		err = io.StringIO()
		with mock.patch.object(notify, "needs_human", functools.partial(REAL_NEEDS_HUMAN, runner=raises, orca=unreachable)), \
				contextlib.redirect_stderr(err):
			self.assertEqual(0, self.stage("issue", str(n), "needs-human", "why"))
		self.assertEqual({"factory:needs-human"}, self.gh.labels(n))
		self.assertIn("factory: needs-you: could not run orca: no powershell here", err.getvalue())

	def test_needs_human_flags_the_work_on_the_bots_card(self):
		"""#41: the Needs you flag, keyed on the issue, so its PR's moves find the same one"""
		n = self.gh.add_issue(title="Pick a plan", labels=["factory:building"])
		p = self.gh.add_pr(labels=["factory:review"], body=f"<!-- factory:item={n} -->", branch=f"factory/{n}-work")
		self.stage("issue", str(n), "needs-human", "why")
		self.stage("pr", str(p), "needs-human", "why")
		link = f"https://github.com/{self.rig.settings.repo}/issues/{n}"
		self.assertEqual([(link, f"#{n}: Pick a plan")] * 2, self.rig.flags)

	def test_a_PR_that_names_no_item_is_flagged_on_its_own_link(self):
		p = self.gh.add_pr(title="Tidy up", labels=["factory:review"], body="Tidies up.", branch="tidy-up")
		self.stage("pr", str(p), "needs-human", "why")
		self.stage("pr", str(p), "rework", "answered")
		link = f"https://github.com/{self.rig.settings.repo}/pull/{p}"
		self.assertEqual([(link, f"PR #{p}: Tidy up")], self.rig.flags)
		self.assertEqual([(link, "rework")], self.rig.lowered)

	def test_moving_a_PR_out_of_needs_human_lowers_its_branchs_item_not_its_marks(self):
		"""#118: PR on factory/<a>-work marked for item b; only a's flag and the PR's come down"""
		a = self.gh.add_issue(labels=["factory:needs-human"])
		b = self.gh.add_issue(labels=["factory:needs-human"])
		p = self.gh.add_pr(labels=["factory:needs-human"], body=f"<!-- factory:item={b} -->", branch=f"factory/{a}-work")
		self.stage("pr", str(p), "rework", "answered")
		repo = f"https://github.com/{self.rig.settings.repo}"
		self.assertEqual({f"{repo}/issues/{a}", f"{repo}/pull/{p}"}, {link for link, _ in self.rig.lowered})

	def test_leaving_needs_human_takes_the_flag_down_and_other_moves_do_not(self):
		n = self.gh.add_issue(labels=["factory:needs-human", "size:S"])
		self.stage("issue", str(n), "ready", "answered")
		self.stage("issue", str(n), "building")
		self.assertEqual([(f"https://github.com/{self.rig.settings.repo}/issues/{n}", "ready")], self.rig.lowered)

	def test_an_issue_leaving_idea_takes_its_approve_item_down_and_other_moves_do_not(self):
		"""#125"""
		n = self.gh.add_issue(labels=["factory:idea", "size:S"])
		m = self.gh.add_issue(labels=["factory:building"])
		p = self.gh.add_pr(labels=["factory:review"])
		self.stage("issue", str(n), "idea")
		self.stage("issue", str(m), "review")
		self.stage("pr", str(p), "qa")
		self.assertEqual([], self.rig.approved)
		self.stage("issue", str(n), "ready")
		self.assertEqual([(f"https://github.com/{self.rig.settings.repo}/issues/{n}", "ready")], self.rig.approved)

	def test_a_PR_reason_is_commented_on_the_PR(self):
		n = self.gh.add_pr(labels=["factory:review"])
		self.stage("pr", str(n), "rework", "see the review")
		self.assertEqual(["→ **rework**: see the review"], self.gh.comments(n))

	def test_without_a_reason_there_is_no_comment_and_the_log_has_an_empty_note(self):
		n = self.gh.add_issue(labels=["factory:ready"])
		self.stage("issue", str(n), "building")
		self.assertEqual([], self.gh.comments(n))
		self.assertEqual(("building", ""), (self.rig.runs()[0]["result"], self.rig.runs()[0]["note"]))

	def test_a_stage_the_line_does_not_have_is_refused_and_nothing_changes(self):
		"""the script added factory:<anything> and removed the real stage; now it stops"""
		n = self.gh.add_issue(labels=["factory:ready"])
		with self.assertRaises(Die) as e:
			self.stage("issue", str(n), "shipping")
		self.assertIn("unknown stage 'shipping'", str(e.exception))
		self.assertEqual({"factory:ready"}, self.gh.labels(n))
		self.assertEqual([], self.rig.runs())

	def test_an_issue_moves_to_ready_only_with_exactly_one_size(self):
		"""#139: nobody guesses the size, so the move is refused and nothing changes"""
		for sizes in ((), ("size:S", "size:M")):
			with self.subTest(sizes=sizes):
				n = self.gh.add_issue(labels=["factory:idea", "ui", *sizes])
				with self.assertRaises(Die) as e:
					self.stage("issue", str(n), "ready", "approved")
				self.assertIn("size:S", str(e.exception))
				self.assertIn("size:M", str(e.exception))
				self.assertEqual({"factory:idea", "ui", *sizes}, self.gh.labels(n))
				self.assertEqual(([], []), (self.gh.comments(n), self.rig.runs()))
		n = self.gh.add_issue(labels=["factory:idea", "size:M"])
		self.assertEqual(0, self.stage("issue", str(n), "ready"))
		self.assertEqual({"factory:ready", "size:M"}, self.gh.labels(n))

	def test_an_issue_that_cannot_be_read_does_not_move_to_ready(self):
		n = self.gh.add_issue(labels=["factory:idea", "size:S"])
		self.gh.fail("GET", f"issues/{n}", 503)
		with self.assertRaises(Die):
			self.stage("issue", str(n), "ready")
		self.assertEqual({"factory:idea", "size:S"}, self.gh.labels(n))

	def test_the_other_stages_need_no_size(self):
		n = self.gh.add_issue(labels=["factory:idea"])
		for stage_name in ("design", "arch", "building", "needs-human", "idea"):
			self.assertEqual(0, self.stage("issue", str(n), stage_name))
			self.assertEqual({f"factory:{stage_name}"}, self.gh.labels(n))

	def test_a_write_the_tracker_refuses_is_a_clean_failure_and_not_logged(self):
		n = self.gh.add_issue(labels=["factory:ready"])
		self.gh.fail("POST", "labels", 500)
		with self.assertRaises(Die):
			self.stage("issue", str(n), "building")
		self.assertEqual([], self.rig.runs())

	def test_the_kind_must_be_issue_or_pr_and_the_stage_is_needed(self):
		for args in (("item", "1", "ready"), ("issue", "1"), ("issue",), (), ("pr", "1", "ready", "why", "extra")):
			with self.assertRaises(Usage):
				self.stage(*args)


if __name__ == "__main__":
	unittest.main()
