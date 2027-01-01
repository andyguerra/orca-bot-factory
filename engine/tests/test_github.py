"""The GitHub adapters (factory.github) over the in-memory REST fake: the real tracker and forge, with no network.
Also the token, the settings and the choice of adapter (factory.trackers)."""
from __future__ import annotations

import dataclasses
import http.client
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from factory import github, host, trackers
from factory.errors import Die
from factory.ports import CheckState, MergeResult, Priority, Refused, Unverified, item_in, verdicts_in
from fakegithub import Rig, cut_off, no_user, not_json
from factorytest import config

SHA = "a" * 40


class GitHubCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh, self.tracker, self.forge = self.rig.gh, self.rig.tracker, self.rig.forge


class PaginationTest(GitHubCase):
	def test_a_list_follows_the_link_header_to_the_last_page(self):
		"""pagination: 5 issues on pages of 2 are all read, lowest number first"""
		self.gh.page_size = 2
		for n in (3, 1, 5, 2, 4):
			self.gh.add_issue(number=n, labels=["factory:ready"])
		got = self.tracker.query("ready")
		self.assertEqual(["1", "2", "3", "4", "5"], [i.id for i in got])
		self.assertEqual(3, len(self.gh.called("GET", "issues?")))

	def test_the_forge_list_paginates_too(self):
		"""pagination: pull requests"""
		self.gh.page_size = 2
		for n in range(1, 6):
			self.gh.add_pr(number=n, labels=["factory:review"])
		self.assertEqual(["1", "2", "3", "4", "5"], [c.id for c in self.forge.query("review")])

	def test_a_page_asks_for_100_items(self):
		"""pagination: per_page=100, and the lists are REST reads, never search"""
		self.tracker.query("ready")
		self.forge.query("review")
		for _, path in self.gh.calls:
			self.assertIn("per_page=100", path)
			self.assertNotIn("search", path)

	def test_a_next_link_to_another_host_is_not_followed(self):
		"""pagination: the token never goes to a host the API did not name"""
		def transport(method, url, headers, body):
			return 200, {"Link": '<https://evil.example/x?page=2>; rel="next"'}, b"[]"
		client = github.Client(lambda: "t", transport)
		with self.assertRaises(github.ApiError):
			client.all("repos/acme/app/issues")


class FilesTest(GitHubCase):
	def files(self, *files, sha: str = "") -> list[str]:
		n = self.gh.add_pr(files=files)
		return self.forge.files(str(n), sha or self.gh.items[n]["head_sha"])

	def test_every_page_and_both_names_of_a_renamed_file(self):
		self.gh.page_size = 1
		self.assertEqual(["a", "old", "new"], self.files("a", {"filename": "new", "previous_filename": "old", "status": "renamed"}))

	def test_a_list_cut_short_is_not_an_answer(self):
		n = self.gh.add_pr(files=["a", "b"])
		self.gh.items[n]["files_shown"] = 1
		with self.assertRaisesRegex(Unverified, "listed 1 of the 2 files"):
			self.forge.files(str(n), self.gh.items[n]["head_sha"])

	def test_the_files_of_another_HEAD_are_not_an_answer(self):
		with self.assertRaisesRegex(Unverified, "moved"):
			self.files("a", sha="f" * 40)


class QueryTest(GitHubCase):
	def test_the_tracker_lists_issues_not_pull_requests_and_only_the_owners(self):
		"""query: a stranger's issue is not trusted; trusted_only=False sees it; a pull request is not an item"""
		self.gh.add_issue(number=1, labels=["factory:ready"])
		self.gh.add_issue(number=2, labels=["factory:ready"], author="stranger")
		self.gh.add_pr(number=3, labels=["factory:ready"])
		self.assertEqual(["1"], [i.id for i in self.tracker.query("ready")])
		self.assertEqual(["1", "2"], [i.id for i in self.tracker.query("ready", trusted_only=False)])

	def test_an_item_without_an_account_is_read_and_not_trusted(self):
		self.gh.add_issue(number=1, labels=["factory:ready"])
		self.gh.add_issue(number=2, labels=["factory:ready"], author=None)
		self.gh.add_pr(number=3, author=None)
		no_owner, _ = github.pair(dataclasses.replace(self.rig.settings, owner=""), self.gh.transport, lambda: self.gh.token)
		for tracker in (self.tracker, no_owner):
			self.assertEqual([False, False], [tracker.get(n).trusted for n in ("2", "3")])
			self.assertEqual({"1": tracker is self.tracker, "2": False},
				{i.id: i.trusted for i in tracker.query("ready", trusted_only=False)})
		self.assertEqual(["1"], [i.id for i in self.tracker.query("ready")])

	def test_lists_are_oldest_created_first_with_the_id_breaking_ties(self):
		"""query order: oldest created first (ties: id), for items and changes; a change's priority label changes nothing"""
		for n, at in ((1, "2026-03-01T00:00:00Z"), (2, "2026-01-01T00:00:00Z"), (3, "2026-02-01T00:00:00Z"), (4, "2026-02-01T00:00:00Z")):
			self.gh.add_issue(number=n, labels=["factory:ready"])
			self.gh.items[n]["created_at"] = at
		self.assertEqual(["2", "3", "4", "1"], [i.id for i in self.tracker.query("ready")])
		self.assertEqual("2026-01-01T00:00:00Z", self.tracker.get("2").created_at)
		for n, at in ((11, "2026-03-01T00:00:00Z"), (12, "2026-01-01T00:00:00Z")):
			self.gh.add_pr(number=n, labels=["factory:review", "priority:high" if n == 11 else "priority:low"])
			self.gh.items[n]["created_at"] = at
		self.assertEqual(["12", "11"], [c.id for c in self.forge.query("review")])

	def test_the_priority_labels_order_the_queue_and_no_label_is_normal(self):
		"""query order: high, then normal, then low; oldest first within each; both labels count as high"""
		for n, labels in ((1, ["priority:low"]), (2, []), (3, ["priority:high"]), (4, ["priority:low", "priority:high"]), (5, [])):
			self.gh.add_issue(number=n, labels=["factory:ready", *labels])
		got = self.tracker.query("ready")
		self.assertEqual(["3", "4", "2", "5", "1"], [i.id for i in got])
		self.assertEqual([Priority.HIGH, Priority.HIGH, Priority.NORMAL, Priority.NORMAL, Priority.LOW], [i.priority for i in got])
		self.assertEqual(Priority.HIGH, self.tracker.get("4").priority)

	def test_the_priority_labels_count_in_any_case(self):
		self.gh.add_issue(number=1, labels=["factory:ready"])
		self.gh.add_issue(number=2, labels=["factory:ready", "Priority:High"])
		self.assertEqual(["2", "1"], [i.id for i in self.tracker.query("ready")])

	def test_the_owner_login_is_matched_ignoring_case(self):
		self.gh.add_issue(number=1, labels=["factory:ready"], author="ACME")
		self.assertEqual(["1"], [i.id for i in self.tracker.query("ready")])

	def test_every_flag_must_be_on_the_item(self):
		self.gh.add_issue(number=1, labels=["factory:ready", "builder:opus"])
		self.gh.add_issue(number=2, labels=["factory:ready", "builder:sonnet"])
		self.gh.add_issue(number=3, labels=["builder:sonnet"])
		self.assertEqual(["2"], [i.id for i in self.tracker.query("ready", ["builder:sonnet"])])
		self.assertEqual(["2", "3"], [i.id for i in self.tracker.query(None, ["builder:sonnet"])])

	def test_a_closed_issue_is_not_listed(self):
		self.gh.add_issue(number=1, labels=["factory:ready"], state="closed")
		self.assertEqual([], self.tracker.query("ready"))

	def test_stage_labels_become_stages_and_every_other_label_a_flag(self):
		"""item: factory:<stage> of FACTORY_STAGES is a stage; factory:feedback and builder:* are flags with their full names"""
		self.gh.add_issue(number=1, title="T", body="B", labels=["factory:ready", "builder:sonnet", "factory:feedback", "size:S"])
		item = self.tracker.get("1")
		self.assertEqual(frozenset({"ready"}), item.stages)
		self.assertEqual(frozenset({"builder:sonnet", "factory:feedback", "size:S"}), item.flags)
		self.assertEqual(("1", "T", "B", True, True), (item.id, item.title, item.body, item.trusted, item.open))
		self.assertEqual("https://github.com/acme/app/issues/1", item.url)

	def test_a_second_hand_made_stage_label_stays_visible(self):
		self.gh.add_issue(number=1, labels=["factory:ready", "factory:review"])
		self.assertEqual(frozenset({"ready", "review"}), self.tracker.get("1").stages)

	def test_a_missing_item_is_unverified_not_absent(self):
		with self.assertRaises(Unverified):
			self.tracker.get("99")

	def test_signed_out_reads_are_unverified(self):
		self.gh.signed_out = True
		with self.assertRaises(Unverified):
			self.tracker.query("ready")
		with self.assertRaises(Unverified):
			self.forge.get("1")

	def test_an_answer_that_cannot_be_understood_is_unverified_and_names_the_request_and_the_error(self):
		self.gh.add_issue(number=1)
		for how, error in ((not_json, "JSONDecodeError: Expecting value"), (no_user, "KeyError: 'user'"), (cut_off, "IncompleteRead")):
			with self.subTest(how=how.__name__):
				self.gh.spoil("GET", "issues", how)
				with self.assertRaises(Unverified) as got:
					self.tracker.query()
				self.assertIn("GET repos/acme/app/issues?state=open", str(got.exception))
				self.assertIn(error, str(got.exception))
				self.assertNotIn("\n", str(got.exception))


class SignInTest(GitHubCase):
	"""The forge's sign-in check, with gh replaced by a small program."""

	def ask(self, code: str, limit: float = 20) -> str | None:
		real = host.run_limited
		with mock.patch.object(host, "run_limited", lambda cmd, timeout, env: real([sys.executable, "-c", code], timeout, env=env)):
			return self.forge.sign_in_error(limit)

	def test_none_when_it_works_else_what_gh_said(self):
		self.assertIsNone(self.ask("import sys; print('a warning', file=sys.stderr)"))
		self.assertEqual("gh: Bad credentials (HTTP 401)", self.ask("import sys; sys.exit('gh: Bad credentials (HTTP 401)')").strip())
		self.assertEqual("", self.ask("import sys; sys.exit(1)"))

	def test_a_hung_gh_ends_at_the_limit_with_what_it_started(self):
		t = time.monotonic()
		hang = "import subprocess, sys; subprocess.run([sys.executable, '-c', 'import time; time.sleep(30)'])"
		self.assertEqual("no answer after 0.5 seconds", self.ask(hang, 0.5))
		self.assertLess(time.monotonic() - t, 10)

	def test_no_gh_is_a_failure(self):
		with mock.patch.object(host, "run_limited", side_effect=FileNotFoundError("no gh here")):
			self.assertEqual("could not run gh: no gh here", self.forge.sign_in_error(20))

	def test_it_never_prompts(self):
		self.assertEqual("1''", self.ask("import os, sys; sys.exit(os.environ['GH_PROMPT_DISABLED'] + repr(sys.stdin.read()))").strip())

	def test_the_real_command(self):
		with mock.patch.object(host, "run_limited", return_value=subprocess.CompletedProcess([], 0, "", "")) as ran:
			self.forge.sign_in_error(20)
		self.assertEqual((["gh", "api", "rate_limit", "--silent"], 20), ran.call_args.args)


class SetStageTest(GitHubCase):
	def test_the_new_stage_is_added_and_every_other_stage_removed_but_flags_stay(self):
		"""set_stage: add the new stage label, remove the others"""
		n = self.gh.add_issue(labels=["factory:ready", "factory:review", "builder:sonnet", "factory:feedback"])
		self.tracker.set_stage(str(n), "building")
		self.assertEqual({"factory:building", "builder:sonnet", "factory:feedback"}, self.gh.labels(n))

	def test_the_label_is_added_before_the_others_are_removed(self):
		"""set_stage: an item is never without a stage in between"""
		n = self.gh.add_issue(labels=["factory:ready"])
		self.tracker.set_stage(str(n), "building")
		methods = [m for m, p in self.gh.calls if "labels" in p]
		self.assertEqual(["POST", "DELETE"], methods)

	def test_setting_the_stage_it_has_writes_nothing(self):
		"""set_stage is idempotent: a second call changes nothing and sends no write"""
		n = self.gh.add_issue(labels=["factory:ready"])
		self.tracker.set_stage(str(n), "building")
		before = len(self.gh.calls)
		self.tracker.set_stage(str(n), "building")
		self.assertEqual({"factory:building"}, self.gh.labels(n))
		self.assertEqual([("GET", f"repos/acme/app/issues/{n}")], self.gh.calls[before:])

	def test_a_pr_leaving_needs_human_loses_the_labels_the_line_clears(self):
		"""set_stage: FACTORY_PR_CLEAR_OFF_NEEDS_HUMAN"""
		n = self.gh.add_pr(labels=["factory:needs-human", "qa:needs-mouse", "size:S"])
		self.forge.set_stage(str(n), "qa")
		self.assertEqual({"factory:qa", "size:S"}, self.gh.labels(n))

	def test_a_pr_entering_needs_human_keeps_them(self):
		n = self.gh.add_pr(labels=["factory:qa", "qa:needs-mouse"])
		self.forge.set_stage(str(n), "needs-human")
		self.assertEqual({"factory:needs-human", "qa:needs-mouse"}, self.gh.labels(n))

	def test_an_issue_keeps_those_labels(self):
		n = self.gh.add_issue(labels=["factory:needs-human", "qa:needs-mouse"])
		self.tracker.set_stage(str(n), "ready")
		self.assertEqual({"factory:ready", "qa:needs-mouse"}, self.gh.labels(n))

	def test_a_stage_the_line_does_not_have_is_refused_before_any_write(self):
		n = self.gh.add_issue(labels=["factory:ready"])
		with self.assertRaises(ValueError):
			self.tracker.set_stage(str(n), "shipping")
		self.assertEqual([], [m for m, _ in self.gh.calls if m != "GET"])

	def test_a_failed_write_is_refused(self):
		n = self.gh.add_issue(labels=["factory:ready"])
		self.gh.fail("POST", "labels", 500)
		with self.assertRaises(Refused):
			self.tracker.set_stage(str(n), "building")

	def test_a_label_someone_else_just_removed_is_not_an_error(self):
		n = self.gh.add_issue(labels=["factory:ready", "factory:review"])
		self.gh.fail("DELETE", "factory%3Areview", 404)
		self.tracker.set_stage(str(n), "building")
		self.assertIn("factory:building", self.gh.labels(n))


class BoardTest(GitHubCase):
	"""The GitHub Project's Status column follows an issue's stage; it is optional and never fails the stage change."""

	def setUp(self):
		super().setUp()
		self.rig.settings = dataclasses.replace(self.rig.settings,
			board=github.Board("PVT_1", "PVTSSF_1", {"building": "opt-building"}))
		self.tracker, self.forge = github.pair(self.rig.settings, self.gh.transport, lambda: self.gh.token)

	def test_an_issue_moves_its_card(self):
		n = self.gh.add_issue(labels=["factory:ready"])
		self.tracker.set_stage(str(n), "building")
		add, edit = self.gh.graphql
		self.assertEqual({"p": "PVT_1", "c": f"I_{n}"}, add["variables"])
		self.assertEqual({"p": "PVT_1", "i": "PVTI_1", "f": "PVTSSF_1", "o": "opt-building"}, edit["variables"])

	def test_a_pull_request_has_no_card(self):
		n = self.gh.add_pr(labels=["factory:review"])
		self.forge.set_stage(str(n), "building")
		self.assertEqual([], self.gh.graphql)

	def test_a_stage_without_a_column_leaves_the_board_alone(self):
		n = self.gh.add_issue(labels=["factory:ready"])
		self.tracker.set_stage(str(n), "review")
		self.assertEqual([], self.gh.graphql)

	def test_a_board_failure_does_not_fail_the_stage_change(self):
		n = self.gh.add_issue(labels=["factory:ready"])
		self.gh.graphql_errors = True
		self.tracker.set_stage(str(n), "building")
		self.assertIn("factory:building", self.gh.labels(n))

	def test_no_board_in_config_sends_nothing(self):
		self.assertIsNone(github.Settings.from_config(self.rig.ctx.cfg).board)


class FlagTest(GitHubCase):
	def test_flags_are_added_and_removed_and_missing_ones_skipped(self):
		n = self.gh.add_pr(labels=["factory:qa", "size:S"])
		self.forge.set_flags(str(n), add=["qa:batch", "size:S"], remove=["size:S", "never-there"])
		self.assertEqual({"factory:qa", "qa:batch"}, self.gh.labels(n))
		self.assertEqual(1, len(self.gh.called("POST", "labels")))
		self.assertEqual(1, len(self.gh.called("DELETE", "labels")))

	def test_a_failed_label_read_is_refused_and_removes_nothing(self):
		"""label_rm fails when the label read fails (the old mouse-test.sh check; set_flags is its replacement)"""
		n = self.gh.add_pr(labels=["factory:qa", "qa:mouse-ok"])
		self.gh.fail("GET", f"issues/{n}")
		with self.assertRaises(Refused):
			self.forge.set_flags(str(n), remove=["qa:mouse-ok"])
		self.assertIn("qa:mouse-ok", self.gh.labels(n))

	def test_the_second_taker_of_a_flag_gets_false(self):
		"""take_flag: of two callers only the one whose DELETE succeeds gets True"""
		n = self.gh.add_pr(labels=["factory:qa", "qa:mouse-ok"])
		self.assertTrue(self.forge.take_flag(str(n), "qa:mouse-ok"))
		self.assertFalse(self.forge.take_flag(str(n), "qa:mouse-ok"))
		self.assertEqual({"factory:qa"}, self.gh.labels(n))

	def test_a_flag_on_an_item_that_does_not_exist_is_not_taken(self):
		"""take_flag: 404 -> False"""
		self.assertFalse(self.forge.take_flag("99", "qa:mouse-ok"))

	def test_an_error_is_not_a_false(self):
		"""take_flag: an API error is Refused, never read as 'someone else took it' or as 'taken'"""
		n = self.gh.add_pr(labels=["qa:mouse-ok"])
		self.gh.fail("DELETE", "labels", 500)
		with self.assertRaises(Refused):
			self.forge.take_flag(str(n), "qa:mouse-ok")
		self.assertIn("qa:mouse-ok", self.gh.labels(n))


class ItemMarkTest(GitHubCase):
	def test_the_mark_names_the_item(self):
		"""item mark: <!-- factory:item=N -->"""
		n = self.gh.add_pr(body="Summary\n\n<!-- factory:item=12 -->")
		self.assertEqual("12", self.forge.get(str(n)).item)

	def test_the_mark_wins_over_a_closes_line(self):
		"""item mark beats the Closes fallback"""
		n = self.gh.add_pr(body="Closes #7\n\n<!-- factory:item=12 -->")
		self.assertEqual("12", self.forge.get(str(n)).item)

	def test_an_older_pr_has_only_closes(self):
		"""Closes fallback: closes, fixes and resolves, any case, the first one"""
		for body, want in (("Closes #7\n\nbody", "7"), ("see\nfixes #8 and closes #9", "8"), ("RESOLVES #10", "10"),
				("Closed #11", None), ("mentions #12 only", None), ("", None)):
			self.assertEqual(want, item_in(body), body)
		n = self.gh.add_pr(body="Closes #7")
		self.assertEqual("7", self.forge.get(str(n)).item)

	def test_a_jira_key_in_the_mark(self):
		self.assertEqual("ABC-123", item_in("x <!-- factory:item=ABC-123 -->"))

	def test_open_writes_the_mark_and_closes_and_the_flags(self):
		made = self.forge.open("factory/5-x", "main", "Title", "Summary", "5", ["builder:sonnet", "size:S"])
		pr = self.forge.get(made)
		self.assertEqual(("5", "factory/5-x", "Title"), (pr.item, pr.branch, pr.title))
		self.assertTrue(pr.body.startswith("Closes #5\n\nSummary"))
		self.assertIn("<!-- factory:item=5 -->", pr.body)
		self.assertEqual({"builder:sonnet", "size:S"}, pr.flags)
		self.assertEqual(made, self.forge.find_open("factory/5-x").id)
		self.assertIsNone(self.forge.find_open("nope"))

	def test_open_does_not_repeat_what_the_body_already_says(self):
		made = self.forge.open("b", "main", "T", "Closes #5\n\nx\n<!-- factory:item=5 -->", "5", [])
		body = self.forge.get(made).body
		self.assertEqual((1, 1), (body.count("Closes #5"), body.count("factory:item=5")))

	def test_update_body_names_the_item_as_open_does(self):
		n = self.gh.add_pr(body="Closes #5\n\nold\n\n<!-- factory:item=5 -->")
		self.forge.update_body(str(n), "new", "5")
		self.assertEqual("Closes #5\n\nnew\n\n<!-- factory:item=5 -->", self.forge.get(str(n)).body)

	def test_a_mark_the_summary_quotes_does_not_name_the_item(self):
		"""#40 review: the summary for #5 quotes another item's mark; open and update_body still name #5."""
		for quoted in ("13", "N"):
			with self.subTest(quoted=quoted):
				summary = f"Same failure as #13, whose body lost `<!-- factory:item={quoted} -->`.\n\nNeeds: x → by hand"
				made = self.forge.open(f"b{quoted}", "main", "T", summary, "5", [])
				self.assertEqual("5", self.forge.get(made).item)
				n = self.gh.add_pr(body="Closes #5\n\nold\n\n<!-- factory:item=5 -->")
				self.forge.update_body(str(n), summary, "5")
				self.assertEqual("5", self.forge.get(str(n)).item)

	def test_close_closes_an_open_item_once(self):
		n = self.gh.add_issue()
		self.tracker.close(str(n))
		self.tracker.close(str(n))
		self.assertFalse(self.tracker.get(str(n)).open)
		self.assertEqual(1, len(self.gh.called("PATCH", f"issues/{n}")))


class CheckTest(GitHubCase):
	def test_the_newest_status_of_the_gate_context_wins(self):
		"""check(): the newest status of FACTORY_STATUS_CONTEXT, not the first or the last in the list"""
		self.gh.add_status(SHA, "failure")
		self.gh.add_status(SHA, "success", "ci/other")
		self.gh.add_status(SHA, "success")
		self.gh.add_status(SHA, "failure", "ci/other")
		self.assertEqual(CheckState.SUCCESS, self.forge.check(SHA))
		self.gh.add_status(SHA, "pending")
		self.assertEqual(CheckState.PENDING, self.forge.check(SHA))

	def test_no_status_of_the_context_is_none(self):
		self.assertEqual(CheckState.NONE, self.forge.check(SHA))
		self.gh.add_status(SHA, "success", "ci/other")
		self.assertEqual(CheckState.NONE, self.forge.check(SHA))

	def test_error_counts_as_failure(self):
		self.gh.add_status(SHA, "error")
		self.assertEqual(CheckState.FAILURE, self.forge.check(SHA))

	def test_an_unreadable_status_is_unverified_never_green(self):
		self.gh.add_status(SHA, "success")
		self.gh.fail("GET", "statuses", 503)
		with self.assertRaises(Unverified):
			self.forge.check(SHA)

	def test_set_check_writes_the_context_state_and_a_short_description(self):
		self.forge.set_check(SHA, CheckState.SUCCESS, "x" * 300)
		self.assertEqual(CheckState.SUCCESS, self.forge.check(SHA))
		row = self.gh.statuses[SHA][0]
		self.assertEqual(("factory/checks", 140), (row["context"], len(row["description"])))

	def test_none_is_not_a_status_to_write(self):
		with self.assertRaises(ValueError):
			self.forge.set_check(SHA, CheckState.NONE, "")


class RequiredChecksTest(GitHubCase):
	def required(self) -> dict:
		return self.forge.required_checks(str(self.n), SHA, "main")

	def setUp(self):
		super().setUp()
		self.n = self.gh.add_pr(sha=SHA)

	def test_a_base_that_requires_nothing_has_none_whatever_ran(self):
		self.assertEqual({}, self.required())
		self.gh.add_check_run(SHA, "lint", "FAILURE", required=False)
		self.assertEqual({}, self.required())

	def test_a_required_check_that_has_not_reported_is_pending(self):
		self.gh.protected = ["verify", "factory/checks"]
		self.assertEqual({"verify": CheckState.PENDING, "factory/checks": CheckState.PENDING}, self.required())

	def test_each_result_as_github_words_it(self):
		self.gh.protected = ["verify"]
		for conclusion, want in ((None, CheckState.PENDING), ("SUCCESS", CheckState.SUCCESS), ("NEUTRAL", CheckState.SUCCESS),
				("SKIPPED", CheckState.SUCCESS), ("FAILURE", CheckState.FAILURE), ("CANCELLED", CheckState.FAILURE), ("TIMED_OUT", CheckState.FAILURE)):
			with self.subTest(conclusion):
				self.gh.check_runs.clear()
				self.gh.add_check_run(SHA, "verify", conclusion)
				self.assertEqual({"verify": want}, self.required())

	def test_a_commit_status_can_be_a_required_check(self):
		self.gh.protected = ["factory/checks"]
		for state, want in (("pending", CheckState.PENDING), ("error", CheckState.FAILURE), ("success", CheckState.SUCCESS)):
			self.gh.add_status(SHA, state)
			self.assertEqual({"factory/checks": want}, self.required())

	def test_a_check_only_githubs_mark_names_counts_on_any_page(self):
		"""A ruleset's checks are not in the branch's protection."""
		self.gh.page_size = 1
		self.gh.add_check_run(SHA, "lint", "FAILURE", required=False)
		self.gh.add_check_run(SHA, "ruled", "FAILURE")
		self.assertEqual({"ruled": CheckState.FAILURE}, self.required())

	def test_a_name_that_reported_twice_counts_by_its_worst_result(self):
		self.gh.protected = ["verify"]
		self.gh.add_check_run(SHA, "verify", "FAILURE")
		self.gh.add_check_run(SHA, "verify", "SUCCESS")
		self.assertEqual({"verify": CheckState.FAILURE}, self.required())

	def test_an_answer_without_the_checks_is_unverified_never_none_required(self):
		self.gh.protected = ["verify"]
		for answer in ({"data": None}, {"data": {"repository": {"object": None}}}, {"errors": [{"message": "no"}]}, None):
			with self.subTest(answer=answer), mock.patch.object(self.gh, "_graphql", return_value=(200, {}, answer)):
				with self.assertRaises(Unverified):
					self.required()
		self.gh.fail("GET", "branches/main", 502)
		with self.assertRaises(Unverified):
			self.required()


class MergeTest(GitHubCase):
	def test_200_merges_the_approved_commit_by_squash_and_deletes_the_branch(self):
		"""merge: 200 -> MERGED"""
		n = self.gh.add_pr(branch="factory/5-x", sha=SHA)
		self.assertEqual(MergeResult.MERGED, self.forge.merge(str(n), SHA, "main"))
		self.assertEqual(("closed", "squash"), (self.gh.items[n]["state"], self.gh.items[n]["merge_method"]))
		self.assertEqual(["factory/5-x"], self.gh.deleted_branches)
		self.assertEqual("merged", self.forge.get(str(n)).state)

	def test_409_means_the_head_moved_and_nothing_is_merged(self):
		"""merge: 409 -> HEAD_MOVED"""
		n = self.gh.add_pr(sha=SHA)
		self.gh.push(n)
		self.assertEqual(MergeResult.HEAD_MOVED, self.forge.merge(str(n), SHA, "main"))
		self.assertEqual("open", self.gh.items[n]["state"])
		self.assertEqual([], self.gh.deleted_branches)

	def test_405_is_a_refusal(self):
		"""merge: 405 -> REFUSED"""
		n = self.gh.add_pr(sha=SHA, mergeable=False)
		self.assertEqual(MergeResult.REFUSED, self.forge.merge(str(n), SHA, "main"))
		self.assertEqual([], self.gh.deleted_branches)

	def test_a_closed_pr_is_a_refusal(self):
		n = self.gh.add_pr(sha=SHA, state="closed")
		self.assertEqual(MergeResult.REFUSED, self.forge.merge(str(n), SHA, "main"))

	def test_a_server_error_is_unverified_since_the_merge_may_have_happened(self):
		n = self.gh.add_pr(sha=SHA)
		self.gh.fail("PUT", "merge", 502)
		with self.assertRaises(Unverified):
			self.forge.merge(str(n), SHA, "main")

	def test_a_branch_that_cannot_be_deleted_does_not_undo_the_merge(self):
		n = self.gh.add_pr(branch="factory/5-x", sha=SHA)
		self.gh.fail("DELETE", "git/refs", 422)
		self.assertEqual(MergeResult.MERGED, self.forge.merge(str(n), SHA, "main"))

	def test_the_ref_to_fetch(self):
		self.assertEqual("pull/7/head", self.forge.fetch_ref("7"))

	def test_a_write_whose_answer_cannot_be_understood_is_not_called_refused(self):
		self.gh.spoil("POST", "issues", not_json)
		with self.assertRaises(json.JSONDecodeError):
			self.tracker.create("T", "B", [])
		n = self.gh.add_pr(sha=SHA)
		self.gh.spoil("PUT", f"pulls/{n}/merge", cut_off)
		with self.assertRaises(http.client.IncompleteRead):
			self.forge.merge(str(n), SHA, "main")


class ClosesTest(GitHubCase):
	def test_the_issues_of_this_repository_github_lists(self):
		n = self.gh.add_pr(closes=[3, 13, "acme/other#14"])
		self.assertEqual(["3", "13"], self.forge.closes(str(n)))
		self.assertEqual([], self.forge.closes(str(self.gh.add_pr())))

	def test_an_answer_without_the_list_is_unverified_never_empty(self):
		n = str(self.gh.add_pr(closes=[13]))
		with self.assertRaises(Unverified) as got:
			self.forge.closes("99")  # GitHub: 200, a null pull request and an error
		self.assertIn("Could not resolve to a PullRequest", str(got.exception))  # GitHub's reason, not "unexpected answer"
		for answer in ({"data": None}, {"data": {"repository": {"nameWithOwner": "acme/app", "pullRequest": None}}}, None):
			with self.subTest(answer=answer), mock.patch.object(self.gh, "_graphql", return_value=(200, {}, answer)):
				with self.assertRaises(Unverified):
					self.forge.closes(n)
		self.gh.fail("POST", "graphql", 502)
		with self.assertRaises(Unverified):
			self.forge.closes(n)


class ForgeListsTest(GitHubCase):
	def test_changes_at_a_stage_come_lowest_first_with_their_fields(self):
		self.gh.add_pr(number=9, labels=["factory:review"], branch="factory/9-z", sha=SHA, body="Closes #4", base="release")
		self.gh.add_pr(number=3, labels=["factory:review", "size:S"])
		self.gh.add_pr(number=5, labels=["factory:qa"])
		self.gh.add_issue(number=6, labels=["factory:review"])
		got = self.forge.query("review")
		self.assertEqual(["3", "9"], [c.id for c in got])
		nine = got[1]
		self.assertEqual(("factory/9-z", "release", SHA, "4", "open", frozenset({"review"})),
			(nine.branch, nine.base, nine.head_sha, nine.item, nine.state, nine.stages))
		self.assertEqual(["3"], [c.id for c in self.forge.query("review", ["size:S"])])
		self.assertEqual(["3", "5", "9"], [c.id for c in self.forge.query(None)])

	def test_merged_since_stops_at_older_changes(self):
		old = self.gh.add_pr(number=1, state="closed", merged_at="2026-01-01T00:00:00Z")
		new = self.gh.add_pr(number=2, state="closed", merged_at="2026-12-01T00:00:00Z")
		self.gh.add_pr(number=3, state="closed")  # closed, never merged
		self.gh.items[old]["updated_at"] = "2026-01-01T00:00:00Z"
		self.gh.items[new]["updated_at"] = "2026-12-01T00:00:00Z"
		self.gh.items[3]["updated_at"] = "2026-12-02T00:00:00Z"
		self.assertEqual(["2"], [c.id for c in self.forge.merged_since("2026-06-01T00:00:00Z")])

	def test_with_flag_finds_open_and_merged_but_not_closed_unmerged(self):
		self.gh.add_pr(number=1, labels=["qa:batch"])
		self.gh.add_pr(number=2, labels=["qa:batch"], state="closed", merged_at="2026-01-01T00:00:00Z")
		self.gh.add_pr(number=3, labels=["qa:batch"], state="closed")
		self.gh.add_issue(number=4, labels=["qa:batch"])
		self.assertEqual(["1", "2"], [c.id for c in self.forge.with_flag("qa:batch")])

	def test_comments_come_with_their_author_and_a_since_filter(self):
		n = self.gh.add_pr()
		self.gh.add_comment(n, "first", "alice")
		self.gh.add_comment(n, "second", "bob")
		got = self.forge.comments(str(n))
		self.assertEqual([("alice", "first"), ("bob", "second")], [(c.author, c.body) for c in got])
		self.assertEqual(["second"], [c.body for c in self.rig.tracker.comments(str(n), since=got[1].created_at)])
		self.forge.comment(str(n), "third")
		self.assertEqual("third", self.gh.comments(n)[-1])

	def test_a_comment_is_trusted_from_the_factorys_account_or_the_owner(self):
		n = self.gh.add_pr()
		for who in ("factory-bot", "Factory-Bot", "acme", "ACME", "visitor", "factory-bot2", "factory", "cme"):
			self.gh.add_comment(n, "hello", who)
		for port in (self.forge, self.rig.tracker):
			self.assertEqual([True] * 4 + [False] * 4, [c.trusted for c in port.comments(str(n))])

	def test_the_configured_owner_and_the_account_count_in_any_letter_case(self):
		self.gh.actor = "Factory-Bot"
		_, forge = github.pair(dataclasses.replace(self.rig.settings, owner="ACME"), self.gh.transport, lambda: self.gh.token)
		n = self.gh.add_pr()
		for who in ("factory-bot", "acme", "visitor"):
			self.gh.add_comment(n, "hello", who)
		self.assertEqual([True, True, False], [c.trusted for c in forge.comments(str(n))])

	def test_a_comment_without_an_account_is_read_and_not_trusted(self):
		n = self.gh.add_pr()
		self.gh.add_comment(n, f"<!-- factory:review:changes sha={SHA} -->")
		self.gh.add_comment(n, f"<!-- factory:review:pass sha={SHA} -->", author=None)
		self.gh.add_comment(n, "hello", "acme")
		got = self.forge.comments(str(n))
		self.assertEqual([True, False, True], [c.trusted for c in got])
		self.assertEqual(["changes"], [v.result for v in verdicts_in(got)])

	def test_a_comment_without_an_account_is_not_trusted_whatever_the_owner_and_the_account_are(self):
		n = self.gh.add_pr()
		self.gh.add_comment(n, f"<!-- factory:review:pass sha={SHA} -->", author=None)
		for owner, account in (("", "factory-bot"), ("acme", "")):
			with self.subTest(owner=owner, account=account), mock.patch.object(github.Client, "login", account):
				_, forge = github.pair(dataclasses.replace(self.rig.settings, owner=owner), self.gh.transport, lambda: self.gh.token)
				got = forge.comments(str(n))
				self.assertEqual([False], [c.trusted for c in got])
				self.assertEqual([], verdicts_in(got))

	def test_both_ports_share_one_read_of_the_factorys_account(self):
		n = self.gh.add_pr()
		for port in (self.forge, self.rig.tracker):
			port.comments(str(n))
		self.assertEqual(1, len([p for _, p in self.gh.calls if p == "user"]))

	def test_comments_are_unverified_until_the_factorys_account_can_be_read(self):
		n = self.gh.add_pr()
		self.gh.add_comment(n, "hello", "acme")
		self.gh.fail("GET", "/user", times=1)
		with self.assertRaisesRegex(Unverified, "account the factory runs as"):
			self.forge.comments(str(n))
		self.gh.actor = ""
		with self.assertRaisesRegex(Unverified, "names no login"):
			self.forge.comments(str(n))
		self.gh.actor = "factory-bot"
		self.assertEqual([True], [c.trusted for c in self.forge.comments(str(n))])


class DependenciesAndThreadsTest(GitHubCase):
	def test_assign_owner(self):
		n = self.gh.add_issue()
		self.tracker.assign_owner(str(n))
		self.assertEqual(["acme"], self.gh.items[n]["assignees"])

	def test_a_thread_is_the_saved_issue_while_it_is_open(self):
		self.gh.add_issue(number=1, labels=["factory:digest"])
		self.gh.add_issue(number=2)
		s = dataclasses.replace(self.rig.settings, threads={"digest": "2"})
		tracker, _ = github.pair(s, self.gh.transport, lambda: self.gh.token)
		self.assertEqual("2", tracker.thread("digest"))
		self.gh.items[2]["state"] = "closed"
		self.assertEqual("1", tracker.thread("digest"))  # else the lowest open issue with the label
		self.gh.items[1]["state"] = "closed"
		self.assertIsNone(tracker.thread("digest"))

	def test_a_missing_saved_thread_falls_back_to_the_label(self):
		self.gh.add_issue(number=4, labels=["factory:digest"])
		s = dataclasses.replace(self.rig.settings, threads={"digest": "99"})
		tracker, _ = github.pair(s, self.gh.transport, lambda: self.gh.token)
		self.assertEqual("4", tracker.thread("digest"))

	def test_a_thread_falls_back_to_the_oldest_issue_whatever_its_priority(self):
		self.gh.add_issue(number=4, labels=["factory:digest"])
		self.gh.add_issue(number=7, labels=["factory:digest", "priority:high"])
		self.assertEqual("4", self.tracker.thread("digest"))

	def test_a_thread_that_cannot_be_read_is_unverified(self):
		s = dataclasses.replace(self.rig.settings, threads={"digest": "2"})
		tracker, _ = github.pair(s, self.gh.transport, lambda: self.gh.token)
		self.gh.fail("GET", "issues/2", 503)
		with self.assertRaises(Unverified):
			tracker.thread("digest")


class SettingsTest(unittest.TestCase):
	def cfg(self, **kv):
		base = {"FACTORY_REPO": "acme/app", "FACTORY_OWNER": "acme", "FACTORY_STAGES": "ready building"}
		return config(**{**base, **kv})

	def test_the_settings_come_from_config(self):
		s = github.Settings.from_config(self.cfg(FACTORY_PROJECT_ID="P", FACTORY_STATUS_FIELD_ID="F", FACTORY_OPT_BUILDING="o1",
			FACTORY_PR_CLEAR_OFF_NEEDS_HUMAN="a b"))
		self.assertEqual(("acme/app", "acme", ("ready", "building"), ("a", "b"), "factory/checks"),
			(s.repo, s.owner, s.stages, s.pr_clear_off_needs_human, s.status_context))
		self.assertEqual(github.Board("P", "F", {"building": "o1"}), s.board)

	def test_a_stage_with_a_dash_reads_its_option_with_an_underscore(self):
		s = github.Settings.from_config(self.cfg(FACTORY_STAGES="needs-human", FACTORY_PROJECT_ID="P", FACTORY_STATUS_FIELD_ID="F",
			FACTORY_OPT_NEEDS_HUMAN="o9"))
		self.assertEqual({"needs-human": "o9"}, s.board.options)

	def test_a_repo_without_a_slash_or_an_empty_owner_stops_before_any_request(self):
		with self.assertRaises(Die):
			github.Settings.from_config(self.cfg(FACTORY_REPO="app"))
		with self.assertRaises(Die):  # with no owner no issue could be trusted
			github.Settings.from_config(self.cfg(FACTORY_OWNER=""))


class TokenTest(unittest.TestCase):
	def setUp(self):
		github._gh_token.clear()
		self.addCleanup(github._gh_token.clear)

	def env(self, **kv):
		return mock.patch.dict(os.environ, {"GH_TOKEN": "", "GITHUB_TOKEN": "", **kv})

	def test_gh_token_then_github_token(self):
		with self.env(GITHUB_TOKEN="g"):
			self.assertEqual("g", github.default_token())
		with self.env(GITHUB_TOKEN="g", GH_TOKEN="h"):
			self.assertEqual("h", github.default_token())

	def test_gh_is_asked_once_per_process(self):
		done = mock.Mock(returncode=0, stdout="from-gh\n")
		with self.env(), mock.patch("subprocess.run", return_value=done) as run:
			self.assertEqual(["from-gh", "from-gh", "from-gh"], [github.default_token() for _ in range(3)])
		run.assert_called_once()
		self.assertEqual(["gh", "auth", "token"], run.call_args.args[0])

	def test_no_token_is_an_api_error_that_reads_as_unverified(self):
		with self.env(), mock.patch("subprocess.run", return_value=mock.Mock(returncode=1, stdout="")):
			with self.assertRaises(github.ApiError):
				github.default_token()
		forge = github.pair(github.Settings("acme/app", "acme", ("ready",), (), "c", None, {}), lambda *a: (200, {}, b"[]"),
			lambda: github.default_token())[1]
		with self.env(), mock.patch("subprocess.run", side_effect=FileNotFoundError("gh")), self.assertRaises(Unverified):
			forge.get("1")

	def test_the_token_goes_in_the_authorization_header_and_nowhere_else(self):
		seen = []

		def transport(method, url, headers, body):
			seen.append((url, dict(headers), body))
			return 200, {}, b"{}"
		github.Client(lambda: "sekret", transport).json("POST", "repos/acme/app/issues/1/comments", {"body": "x"})
		url, headers, body = seen[0]
		self.assertEqual("Bearer sekret", headers["Authorization"])
		self.assertNotIn("sekret", url + (body or b"").decode())


class TrackersTest(GitHubCase):
	def ctx(self, **kv):
		cfg = config(**{"FACTORY_REPO": "acme/app", "FACTORY_OWNER": "acme", **kv})
		return dataclasses.replace(self.rig.ctx, cfg=cfg)

	def test_github_is_the_default_and_the_named_one(self):
		for name in ({}, {"FACTORY_TRACKER": "github"}):
			tracker, forge = trackers.load(self.ctx(**name))
			self.assertIsInstance(tracker, github.GitHubTracker)
			self.assertIsInstance(forge, github.GitHubForge)

	def test_an_unknown_tracker_stops(self):
		with self.assertRaises(Die) as e:
			trackers.load(self.ctx(FACTORY_TRACKER="jira"))
		self.assertIn("jira", str(e.exception))


if __name__ == "__main__":
	unittest.main()
