"""ship (the Shipper merges approved changes) over the GitHub fake: merges only the commit review and QA both approved,
and the merge is pinned to the SHA that passed the gate. Ported from the old ship-test.sh; each test names its check.
Git is real: a checkout and a bare origin that moves with the fake GitHub (`Origin`), so the gate runs on what ship builds.
Time is not: ship waits on a clock of the test's own."""
from __future__ import annotations

import contextlib
import dataclasses
import functools
import io
import json
import re
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from factory import github, notify, owed, runlog, stage
from factory.errors import Die, Usage
from factory.ports import Unverified
from fakegithub import cut_off, no_user, not_json
from line import COMMANDS, digest, gate, has_medic, ship, worktree
from linerig import BuilderRig
from test_needs_you import FakeItems

REAL_NEEDS_HUMAN = notify.needs_human  # taken before a Rig replaces it with its recorder
REAL_VERIFY = gate._run_script
RIG: BuilderRig
A = B = C = ""  # three commits on top of origin's main, made once
NO_COMMIT = "f" * 40
# Runs each file in checks/, and names a failed one the way unittest does.
VERIFY = """for t in checks/*; do
	[ -e "$t" ] || continue
	sh "$t" || { echo "FAIL: test_it (checks.${t#checks/}.test_it)"; bad=1; }
done
exit "${bad:-0}\""""
NAMED = "Closes #3\n\nAdds the thing.\n\n<!-- factory:item=3 -->"  # a body as open-pr writes it, for item 3


def mark(station: str, verdict: str, sha: str | None = None) -> str:
	"""A verdict comment the way verdict.sh writes it: the hidden mark first, then the report."""
	return f"<!-- factory:{station}:{verdict}{f' sha={sha}' if sha else ''} -->\n### {station} · {verdict}\n\nreport\n"


def passed(sha: str) -> list[str]:
	"""Review, then QA, passed this commit: what an ordinary PR needs to merge."""
	return [mark("review", "pass", sha), mark("qa", "pass", sha)]


def setUpModule():
	global RIG, A, B, C
	RIG = BuilderRig(VERIFY)
	RIG.git("--git-dir", RIG.remote.as_posix(), "config", "receive.autogc", "false")  # it packs the refs that Origin reads as files
	RIG.start = RIG.git("rev-parse", "HEAD").strip()
	h = History()
	marks = [h.commit(n, n, {f"{n}.txt": f"{n}\n"}) for n in "abc"]
	A, B, C = map(h.write(RIG).get, marks)


def tearDownModule():
	RIG.close()


class History:
	"""A git history built in one `git fast-import` run: commit(branch, message, files, parent, second parent) returns a
	mark. A commit's tree is its first parent's with `files` written over it, which is what git makes of a clean merge.
	Without a parent it stands on the commit origin's main starts at."""

	def __init__(self):
		self.out, self.n = [], 0

	def commit(self, branch: str, message: str, files: dict[str, str], parent: int | None = None, merged: int | None = None) -> int:
		self.n += 1
		lines = [f"commit refs/made/{branch}", f"mark :{self.n}", f"committer t <t@t> {1_700_000_000 + self.n} +0000",
			f"data {len(message.encode())}", message]
		lines += [f"from :{parent}" if parent else f"from {RIG.start}"]
		lines += [f"merge :{merged}"] if merged else []
		for name, text in files.items():
			lines += [f"M 100644 inline {name}", f"data {len(text.encode())}", text]
		self.out.append("\n".join(lines) + "\n")
		return self.n

	def write(self, rig: BuilderRig) -> dict[int, str]:
		"""Import into the rig's checkout and its origin, and return mark -> commit SHA. No branch of either moves."""
		marks = rig.repo.tmp / "marks.tmp"
		for repo in (rig.root, rig.remote):
			subprocess.run(["git", "-C", str(repo), "fast-import", "--quiet", "--force", f"--export-marks={marks}"],
				input="\n".join(self.out).encode(), check=True)
		got = dict(line.split() for line in marks.read_text().splitlines())
		marks.unlink()
		return {int(m[1:]): sha for m, sha in got.items()}


class Origin:
	"""The bare origin, in step with the fake GitHub as GitHub's own git is: a PR's HEAD is where its branch is, a merge puts the
	squash commit on main, and a deleted branch is gone. Refs are written as files, which costs no process."""

	def __init__(self, rig: BuilderRig):
		self.rig, self.gh = rig, rig.gh
		self.behind = 0  # the next requests that still see the PRs' old HEADs
		for ref in (rig.remote / "refs" / "heads").rglob("*"):
			if ref.is_file():
				ref.unlink()
		self.move("main", rig.start)

	def _ref(self, branch: str) -> Path:
		return self.rig.remote / "refs" / "heads" / branch

	def tip(self, branch: str) -> str:
		return self._ref(branch).read_text().strip() if self._ref(branch).is_file() else ""

	def move(self, branch: str, sha: str) -> None:
		self._ref(branch).parent.mkdir(parents=True, exist_ok=True)
		self._ref(branch).write_text(sha + "\n", newline="\n")

	def delete(self, branch: str) -> None:
		self._ref(branch).unlink()

	def git(self, *args: str) -> str:
		return self.rig.git("--git-dir", self.rig.remote.as_posix(), *args).strip()

	def squash(self, sha: str) -> str:
		"""The commit a squash merge of `sha` puts on main."""
		return self.git("commit-tree", f"{sha}^{{tree}}", "-p", self.tip("main"), "-m", "squashed")

	def transport(self, method: str, url: str, headers, body):
		for it in self.gh.items.values():
			if it["pr"] and it["state"] == "open" and self.tip(it["head_ref"]) and not self.behind:
				it["head_sha"] = self.tip(it["head_ref"])
		self.behind = max(0, self.behind - 1)
		answer = self.gh.transport(method, url, headers, body)
		if method == "PUT" and url.endswith("/merge") and answer[0] == 200:
			it = self.gh.items[int(url.split("/")[-2])]
			self.move("main", self.squash(it["head_sha"]))
			if self.tip(it["head_ref"]):
				self.delete(it["head_ref"])
		return answer


class ShipCase(unittest.TestCase):
	def setUp(self):
		self.rig = RIG
		self.rig.reset()
		self.gh = self.rig.gh
		self.origin = Origin(self.rig)
		self.rig.tracker, self.rig.forge = github.pair(self.rig.settings, self.origin.transport, lambda: self.gh.token)
		self.gh.add_issue(number=3, labels=["factory:approved"])
		self.clock = 1_000_000.0
		self.naps = 0
		self.env = {"FACTORY_STOP_AT": str(int(self.clock) + 3600)}
		self.gated: list[str] = []      # the commits the gate ran on
		self.during = lambda: None      # what happens elsewhere while verify.sh runs
		self.patch(gate, "scan_secrets", lambda repo, base, binary, commit, leaking: (0, ["== scan"]))
		self.patch(gate, "_run_script", self.verify)

	def patch(self, target, name: str, new) -> None:
		patch = mock.patch.object(target, name, new)
		patch.start()
		self.addCleanup(patch.stop)

	def verify(self, script, repo, out, stop):
		self.gated.append(worktree.head(repo))
		self.during()
		return REAL_VERIFY(script, repo, out, stop)

	def sleep(self, seconds: float) -> None:
		"""Twenty times as long as asked, so that 10 minutes of waiting take 3 looks and not 41."""
		self.naps += 1
		self.assertLess(self.naps, 50, "ship waits for ever")
		self.clock += seconds * 20

	def pr(self, head: str, *labels: str, comments=(), number: int = 7, body: str = NAMED, gate: bool = True, **kw) -> int:
		"""An approved PR for item 3 whose HEAD is `head`, with these comments, and the gate green on that HEAD."""
		kw.setdefault("branch", "factory/3-work" + (f"-{number}" if number != 7 else ""))
		if head != NO_COMMIT:
			self.origin.move(kw["branch"], head)
		n = self.gh.add_pr(number=number, labels=["factory:approved", *labels], sha=head, body=body, **kw)
		for c in comments:
			self.gh.add_comment(n, c)
		if gate:
			self.gh.add_status(head, "success")
		return n

	def ship(self, code: int = 0) -> list[str]:
		"""The PR= lines `factory ship` prints"""
		self.clock = 1_000_000.0  # each run has its whole time
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			self.assertEqual(code, ship.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [], dict(self.env), lambda: self.clock, self.sleep))
		self.printed = out.getvalue()
		return [x for x in out.getvalue().splitlines() if x.startswith("PR=")]

	def only(self, code: int = 0) -> str:
		(line,) = self.ship(code)
		return line

	def labels(self, n: int = 7) -> set[str]:
		return self.gh.labels(n)

	def results(self) -> list[tuple[str, str]]:
		return [(r["ref"], r["result"]) for r in self.rig.runs() if r["station"] == "shipper"]

	def review_comments(self, n: int = 7) -> list[str]:
		return [c for c in self.gh.comments(n) if c.startswith("→ **review**")]

	def merged(self, n: int = 7) -> bool:
		return self.gh.items[n]["merged_at"] is not None


class ApprovedHeadTest(ShipCase):
	def test_a_HEAD_that_is_the_SHA_QA_approved_merges(self):
		"""(a) HEAD = SHA QA approved: merge"""
		self.pr(A, comments=[mark("review", "pass", A), mark("qa", "pass", A)])
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertTrue(self.merged())
		self.assertEqual([("pr#7", "merged")], self.results())

	def test_the_merge_always_passes_the_checked_SHA(self):
		"""merge always passes --match-head-commit with the checked SHA"""
		self.pr(A, comments=[*passed(A)])
		with mock.patch.object(self.rig.forge, "merge", wraps=self.rig.forge.merge) as merge:
			self.ship()
		merge.assert_called_once_with("7", A, "main")

	def test_a_HEAD_that_changes_midway_is_not_merged(self):
		"""HEAD changes midway: no merge"""
		self.pr(A, comments=[*passed(A)])
		self.race_to(B)
		self.assertEqual("PR=7 BLOCKED head not approved", self.only())
		self.assertFalse(self.merged())

	def race_to(self, sha: str) -> None:
		"""Right before the merge call, the PR's HEAD becomes `sha`."""
		real = self.rig.forge.merge

		def racing(id, expected, base):
			self.origin.move("factory/3-work", sha)
			return real(id, expected, base)
		patch = mock.patch.object(self.rig.forge, "merge", racing)
		patch.start()
		self.addCleanup(patch.stop)

	def test_a_midway_HEAD_change_moves_the_PR_to_review_not_needs_human(self):
		"""HEAD changes midway: ...moves the PR to review to check the new HEAD | ...and not to needs-human"""
		self.pr(A, comments=[*passed(A)])
		self.race_to(B)
		self.ship()
		self.assertIn("factory:review", self.labels())
		self.assertNotIn("factory:needs-human", self.labels())

	def test_a_midway_HEAD_change_leaves_one_comment_naming_both_SHAs(self):
		"""HEAD changes midway: ...with exactly one comment naming both SHAs"""
		self.pr(A, comments=[*passed(A)])
		self.race_to(B)
		self.ship()
		(comment,) = self.review_comments()
		self.assertIn(A[:12], comment)
		self.assertIn(B[:12], comment)
		self.assertEqual([("pr#7", "blocked:unapproved-head")], self.results())

	def test_a_new_HEAD_after_approval_is_not_merged_even_with_the_gate_green(self):
		"""(b) new HEAD after approval, gate green: no merge | ...pr merge not called"""
		self.pr(B, comments=[*passed(A)])
		with mock.patch.object(self.rig.forge, "merge") as merge:
			self.assertEqual("PR=7 BLOCKED head not approved", self.only())
		merge.assert_not_called()
		self.assertFalse(self.merged())

	def test_a_new_HEAD_goes_back_to_review_not_needs_human(self):
		"""(b) ...back to review, not needs-human"""
		self.pr(B, comments=[*passed(A)])
		self.ship()
		self.assertIn("factory:review", self.labels())
		self.assertNotIn("factory:needs-human", self.labels())

	def test_the_comment_names_both_SHAs_and_prints_the_approved_one_in_12_characters(self):
		"""(b) ...comment names both SHAs, the approved SHA printed once as 12 characters"""
		self.pr(B, comments=[*passed(A)])
		self.ship()
		(comment,) = self.review_comments()
		self.assertEqual(1, comment.count(B[:12]))
		self.assertEqual(1, comment.count(A[:12]))
		self.assertNotIn(A[:13], comment)

	def test_no_verdict_is_written_when_a_new_HEAD_is_sent_back(self):
		"""(b) ...no changes mark written"""
		self.pr(B, comments=[*passed(A)])
		self.ship()
		self.assertEqual([], [c for c in self.gh.comments(7)[2:] if c.startswith("<!-- factory:")])
		self.assertEqual([("pr#7", "blocked:unapproved-head")], self.results())

	def test_a_new_HEAD_sends_the_PRs_item_back_to_review_too(self):
		self.pr(B, comments=[*passed(A)])
		self.ship()
		self.assertEqual({"factory:review"}, self.labels(3))


class ProtectedTest(ShipCase):
	"""#160: a PR with protected files merges only once the owner approved the commit that passed, however it got to approved."""

	def protected(self, head: str) -> str:
		"""An approved PR that changes a protected file; returns the question the owner is asked about it."""
		self.pr(head, comments=passed(head), files=["tools/dev/verify.sh"])
		return f"May PR #7 be merged as it was checked at {head[:12]}?"

	def test_a_PR_somebody_else_moved_to_approved_is_stopped_and_the_owner_asked(self):
		ask = self.protected(A)
		self.assertEqual("PR=7 BLOCKED only the owner can approve it", self.only())
		self.assertFalse(self.merged())
		self.assertEqual({"factory:needs-human"}, self.labels())
		self.assertEqual([ask], self.rig.asks)
		self.assertIn("`tools/dev/verify.sh`", self.gh.comments(7)[-1])
		self.assertEqual([("pr#7", "blocked:protected")], self.results())

	def test_a_PR_the_owner_approved_merges_on_the_commit_that_passed(self):
		self.rig.answers = {self.protected(A): ["Send it back", "Approve"]}
		with mock.patch.object(self.rig.forge, "merge", wraps=self.rig.forge.merge) as merge:
			self.assertEqual("PR=7 MERGED", self.only())
		merge.assert_called_once_with("7", A, "main")

	def test_the_owner_s_last_answer_counts(self):
		self.rig.answers = {self.protected(A): ["Approve", "Send it back"]}
		self.assertEqual("PR=7 BLOCKED only the owner can approve it", self.only())

	def test_an_approval_of_an_earlier_commit_does_not_cover_a_later_one(self):
		self.rig.answers = {self.protected(B).replace(B[:12], A[:12]): ["Approve"]}
		self.assertEqual("PR=7 BLOCKED only the owner can approve it", self.only())

	def test_a_HEAD_that_moves_while_its_files_are_read_is_looked_at_again_not_asked_about(self):
		self.enterContext(mock.patch("line.protected.time.sleep"))
		self.pr(A, comments=passed(A))
		real = self.rig.forge.files

		def racing(id, sha):
			self.origin.move("factory/3-work", B)
			return real(id, sha)
		self.patch(self.rig.forge, "files", racing)
		self.assertEqual("PR=7 BLOCKED head not approved", self.only())
		self.assertEqual([], self.rig.asks)

	def test_a_PR_whose_details_cannot_be_read_again_is_skipped_not_asked_about(self):
		self.protected(A)
		self.patch(self.rig.forge, "get", mock.Mock(side_effect=[self.rig.forge.get("7"), Unverified("HTTP 503")]))
		self.assertEqual("PR=7 SKIPPED HTTP 503", self.only(code=1))
		self.assertIn("ship: PR #7 could not be read: HTTP 503", self.printed)
		self.assertEqual(({"factory:approved"}, [], [("pr#7", "skipped:unreadable")]), (self.labels(), self.rig.asks, self.results()))

	def test_an_approval_that_cannot_be_read_neither_merges_nor_asks_again(self):
		self.protected(A)
		self.rig.answers = None
		self.assertIn("PR=7 WAITING the owner's approval could not be read", self.only(1))
		self.assertEqual((False, {"factory:approved"}, []), (self.merged(), self.labels(), self.rig.asks))


class DecidingStationTest(ShipCase):
	def test_a_qa_skip_PR_merges_on_the_review_pass(self):
		"""(c) qa:skip PR: SHA from review pass, merge when it equals HEAD"""
		self.pr(C, "qa:skip", comments=[mark("review", "pass", C)])
		self.assertEqual("PR=7 MERGED", self.only())

	def test_an_ordinary_PR_with_only_a_review_pass_waits_for_QA(self):
		"""(c) ordinary PR with only a review pass at HEAD: no merge (QA decides)"""
		self.pr(C, comments=[mark("review", "pass", C)])
		self.assertEqual("PR=7 BLOCKED head not approved", self.only())

	def test_a_review_pass_on_a_new_HEAD_does_not_revive_an_old_QA_pass(self):
		"""(c) review pass on a new HEAD after an old QA pass: no merge"""
		self.pr(B, comments=[mark("qa", "pass", A), mark("review", "pass", B)])
		self.assertEqual("PR=7 BLOCKED head not approved", self.only())

	def test_review_and_QA_passing_different_commits_does_not_merge(self):
		"""#158: QA passed the HEAD, review an earlier commit: nobody reviewed the HEAD"""
		self.pr(B, comments=[mark("review", "pass", A), mark("qa", "pass", B)])
		self.assertEqual("PR=7 BLOCKED head not approved", self.only())
		self.assertFalse(self.merged())
		self.assertIn("factory:review", self.labels())
		self.assertIn("review and QA passed different commits", self.review_comments()[0])

	def test_a_review_pass_on_the_commit_QA_passed_merges(self):
		"""...and once review passes QA's commit too, it merges"""
		self.pr(B, comments=[mark("review", "pass", A), mark("qa", "pass", B), mark("review", "pass", B)])
		self.assertEqual("PR=7 MERGED", self.only())

	def test_a_qa_skip_PR_needs_no_QA_pass_on_its_commit(self):
		"""qa:skip: the review's commit alone decides, whatever QA passed"""
		self.pr(B, "qa:skip", comments=[mark("qa", "pass", A), mark("review", "pass", B)])
		self.assertEqual("PR=7 MERGED", self.only())

	def test_an_old_verdict_without_sha_does_not_merge(self):
		"""(d) old verdict without sha=: no merge | ...back to review"""
		self.pr(A, comments=[mark("review", "pass", A), mark("qa", "pass")])
		self.assertEqual("PR=7 BLOCKED head not approved", self.only())
		self.assertIn("factory:review", self.labels())
		self.assertIn("no SHA found in the verdict", self.review_comments()[0])

	def test_the_last_QA_pass_without_sha_does_not_fall_back_to_an_earlier_one(self):
		"""last QA pass without sha=: no fallback to an earlier pass's SHA"""
		self.pr(A, comments=[*passed(A), mark("qa", "pass")])
		self.assertEqual("PR=7 BLOCKED head not approved", self.only())

	def test_a_mark_inside_another_comment_does_not_count(self):
		"""a mark inside another comment: does not count"""
		self.pr(A, comments=[mark("review", "pass", A), f"quoting:\n{mark('qa', 'pass', A)}"])
		self.assertEqual("PR=7 BLOCKED head not approved", self.only())

	def test_the_mark_verdict_sh_writes_is_read_back(self):
		"""K1 ship accepts verdict's mark: merge (the mark's shape: `<!-- factory:qa:pass sha=<HEAD> -->` then `### qa · pass`)"""
		self.pr(A, comments=[mark("review", "pass", A), f"<!-- factory:qa:pass sha={A} -->\n### qa · pass\n\n(no report)\n"])
		self.assertEqual("PR=7 MERGED", self.only())

	def test_a_later_changes_verdict_does_not_cancel_an_earlier_pass(self):
		"""only the last `pass` of the station counts: a changes verdict in between is not a pass"""
		self.pr(A, comments=[*passed(A), mark("qa", "changes", A)])
		self.assertEqual("PR=7 MERGED", self.only())


class WhoseVerdictTest(ShipCase):
	"""The verdicts of the factory's account and of the owner decide (GHSA-fgpg-4wf3-gv5w)."""

	def test_a_new_HEAD_needs_a_pass_from_the_factory_or_the_owner(self):
		self.pr(B, comments=passed(A))
		for c in passed(B):
			self.gh.add_comment(7, c, author="visitor")
		self.assertEqual("PR=7 BLOCKED head not approved", self.only())
		self.assertFalse(self.merged())

	def test_the_factorys_pass_on_HEAD_merges_whatever_others_comment(self):
		self.pr(A, comments=passed(A))
		for c in passed(B):
			self.gh.add_comment(7, c, author="visitor")
		self.assertEqual("PR=7 MERGED", self.only())

	def test_the_owners_pass_merges_in_any_letter_case_of_the_login(self):
		self.pr(A)
		for c in passed(A):
			self.gh.add_comment(7, c, author="Acme")
		self.assertEqual("PR=7 MERGED", self.only())

	def test_with_the_factorys_account_unreadable_nothing_merges_or_moves(self):
		self.pr(A, comments=passed(A))
		self.gh.fail("GET", "/user")
		with self.assertRaisesRegex(Unverified, "account the factory runs as"):
			self.ship()
		self.assertFalse(self.merged())
		self.assertEqual({"factory:approved"}, self.labels())
		self.assertEqual(passed(A), self.gh.comments(7))


class GateAndMergeTest(ShipCase):
	def test_a_gate_that_is_green_on_another_commit_does_not_count(self):
		self.pr(A, comments=[*passed(A)], gate=False)
		self.gh.add_status(B, "success")
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual([A], self.gated)

	def test_outside_a_chat_a_block_that_asks_the_owner_alerts_once_and_leaves_the_flag_owed(self):
		"""#163: ship runs as a plain command. It exits 0, so the scheduler logs no failure beside ship's own blocked line."""
		self.pr(A, comments=[*passed(A)], body="Closes #3")
		toasts = []
		toast = lambda cmd, **_: toasts.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", "")
		with mock.patch.object(notify, "needs_human", functools.partial(REAL_NEEDS_HUMAN, runner=toast, orca=FakeItems(me=None).orca())), \
				contextlib.redirect_stderr(io.StringIO()):
			self.assertEqual("PR=7 BLOCKED no item mark", self.only())
		self.assertEqual(1, len(toasts))
		self.assertEqual(1, sum(has_medic.needs_medic(r["station"], r["result"]) for r in self.rig.runs()))
		(flag,) = owed.flags(self.rig.ctx)
		self.addCleanup(owed.drop, self.rig.ctx, flag["link"])
		self.assertEqual(("pr#7", f"https://github.com/{self.rig.settings.repo}/pull/7"), (flag["ref"], flag["link"]))

	def test_a_merge_closes_the_item_the_forge_left_open(self):
		"""#40: GitHub closes the item only through `Closes #N`, which a hand-edited body can lose; a Jira-like tracker has no such keyword."""
		self.pr(A, comments=[*passed(A)])
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual("closed", self.gh.items[3]["state"])

	def test_an_item_that_cannot_be_closed_leaves_the_merge_and_alerts(self):
		self.pr(A, comments=[*passed(A)])
		self.gh.fail("PATCH", "issues/3")
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertTrue(self.merged())
		self.assertEqual([("pr#7", "merged"), ("issue#3", "item-not-closed")], self.results())
		self.assertEqual([("3", "PR #7 merged, but its item 3 could not be closed")], [(n, r.split(":")[0]) for n, r in self.rig.alerts])
		self.assertIn("factory:needs-human", self.gh.labels(3))
		self.assertEqual([f"https://github.com/{self.rig.settings.repo}/issues/3"], [link for link, _ in self.rig.flags])

	def test_an_item_that_cannot_be_closed_nor_moved_alerts_without_a_flag(self):
		self.pr(A, comments=[*passed(A)])
		self.gh.fail("PATCH", "issues/3")
		self.gh.fail("POST", "issues/3/labels")
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual(1, len(self.rig.alerts))
		self.assertEqual([], self.rig.flags)
		(row,) = [r for r in self.rig.runs() if r["result"] == "item-not-closed"]
		self.assertIn("no Needs you flag, the item could not move to needs-human", row["note"])

	def test_an_answer_not_understood_after_a_failed_close_still_logs_and_alerts(self):
		"""#187: the merge is done, so nobody else would hear that the item stayed open"""
		def no_labels(raw):
			return json.dumps({k: v for k, v in json.loads(raw).items() if k != "labels"}).encode()

		def cut_off_after_close(raw):
			return cut_off(raw) if self.gh.called("PATCH", "issues/3") else raw

		for method, path, how, error in (("GET", "issues/3", cut_off_after_close, "Unverified: "),
				("GET", "issues/3", no_labels, "KeyError: 'labels'"),
				("POST", "issues/3/labels", not_json, "JSONDecodeError: "),
				("POST", "issues/3/labels", cut_off, "IncompleteRead: ")):
			with self.subTest(error):
				self.setUp()
				self.pr(A, comments=[*passed(A)])
				self.gh.fail("PATCH", "issues/3")
				self.gh.spoil(method, path, how)
				self.assertEqual("PR=7 MERGED", self.only())
				self.assertEqual([("pr#7", "merged"), ("issue#3", "item-not-closed")], self.results())
				self.assertEqual(["3"], [n for n, _ in self.rig.alerts])
				self.assertEqual([], self.rig.flags)
				(row,) = [r for r in self.rig.runs() if r["result"] == "item-not-closed"]
				self.assertIn(f"could not move to needs-human: {error}", row["note"])

	def test_only_approved_PRs_are_looked_at_oldest_first(self):
		self.pr(A, comments=[*passed(A)], number=9)
		self.pr(B, comments=[*passed(B)], number=4)
		self.gh.add_pr(number=5, labels=["factory:qa"], sha=C)
		self.gh.items[9]["created_at"] = "2019-01-01T00:00:00Z"  # older than PR 4, though its number is higher
		self.assertEqual(["PR=9 MERGED", "PR=4 MERGED"], self.ship())
		self.assertFalse(self.merged(5))

	def test_the_newer_PR_of_a_high_priority_issue_merges_first(self):
		self.gh.add_issue(number=5, labels=["factory:approved", "priority:high"])
		self.pr(A, comments=passed(A), number=10)
		self.pr(B, comments=passed(B), number=20, branch="factory/5-work", body=NAMED.replace("3", "5"))
		self.assertEqual(["PR=20 MERGED", "PR=10 MERGED"], self.ship())

	def test_nothing_approved_prints_nothing(self):
		self.assertEqual([], self.ship())

	def test_arguments_are_a_usage_error(self):
		with self.assertRaises(Usage):
			ship.run(self.rig.ctx, self.rig.tracker, self.rig.forge, ["7"], {})

	def test_issues_that_cannot_be_understood_stop_no_merge_and_leave_one_line_in_the_run_log(self):
		for how in (not_json, no_user, cut_off):
			with self.subTest(how=how.__name__):
				self.rig.reset()
				self.gh = self.rig.gh
				self.gh.add_issue(number=3, labels=["factory:approved"])
				self.gh.add_issue(number=4, labels=["factory:approved", "priority:high"])
				self.pr(A, comments=passed(A))
				self.pr(B, comments=passed(B), number=8, branch="factory/4-work", body=NAMED.replace("3", "4"))
				self.gh.spoil("GET", "issues", how)
				self.assertEqual(["PR=7 MERGED", "PR=8 MERGED"], self.ship())
				self.assertEqual([("-", "priority-error"), ("pr#7", "merged"), ("pr#8", "merged")], self.results())
				self.assertIn("GET repos/acme/app/issues?", self.rig.runs()[0]["note"])

	def test_a_list_of_pull_requests_that_cannot_be_understood_ends_with_a_one_line_reason(self):
		self.pr(A, comments=passed(A))
		for how in (not_json, cut_off):
			with self.subTest(how=how.__name__):
				self.gh.spoil("GET", "pulls", how)
				with (mock.patch("line.context.load", return_value=self.rig.ctx),
						mock.patch("line.trackers.load", return_value=(self.rig.tracker, self.rig.forge)),
						self.assertRaises(Die) as got):
					COMMANDS["ship"]([])
				self.assertRegex(str(got.exception), r"\AGET repos/acme/app/pulls\?.*\Z")
				self.assertFalse(self.merged())


class BlockedMergeTest(ShipCase):
	"""#353: a merge the Medic can unblock stays at `approved` and is tried again; the 6th block in a row goes to the Navigator."""

	KINDS = (("blocked:merge", {"mergeable": False}), ("blocked:gate-not-green", {"gate": False}))

	def setUp(self):
		super().setUp()
		(self.rig.ctx.state_dir / "medic-last").unlink(missing_ok=True)

	def blocked_pr(self, **why) -> None:
		self.pr(A, comments=passed(A), **(why or {"mergeable": False}))
		if why.get("gate") is False:
			self.gh.add_status(A, "failure")

	def ship_times(self, n: int) -> None:
		for _ in range(n):
			self.ship()

	def medic(self) -> int:
		return has_medic.run(self.rig.ctx, [])

	def move(self, stage_name: str) -> None:
		stage.run(self.rig.ctx, self.rig.tracker, self.rig.forge, ["pr", "7", stage_name])

	def asked_the_owner(self) -> tuple[list, list]:
		return self.rig.alerts, self.rig.flags

	def test_a_blocked_PR_stays_approved_and_wakes_the_medic_not_the_owner(self):
		for result, why in self.KINDS:
			with self.subTest(result):
				self.setUp()
				self.blocked_pr(**why)
				self.assertIn("BLOCKED", self.only())
				self.assertFalse(self.merged())
				self.assertEqual({"factory:approved"}, self.labels())
				self.assertEqual([("pr#7", result)], self.results())
				self.assertEqual(([], []), self.asked_the_owner())
				self.assertEqual(0, self.medic())

	def test_a_PR_still_blocked_after_the_medics_run_wakes_the_medic_again(self):
		self.blocked_pr()
		self.ship()
		log = self.rig.ctx.runs
		log.write_text(re.sub(r'"time":"[^"]*"', '"time":"2023-11-14T10:00:00Z"', log.read_text(encoding="utf-8")), encoding="utf-8")
		(self.rig.ctx.state_dir / "medic-last").write_text("2023-11-14T11:00:00Z\n", encoding="utf-8")
		self.assertEqual(1, self.medic())
		self.ship()
		self.assertEqual(0, self.medic())

	def test_the_sixth_block_of_either_kind_goes_to_the_navigator_once_and_not_to_the_owner(self):
		self.blocked_pr(gate=False, mergeable=False)
		self.ship_times(3)
		self.gh.add_status(A, "success")  # from here on the merge is what fails
		self.ship_times(2)
		self.assertEqual(({"factory:approved"}, []), (self.labels(), self.rig.handed))
		self.ship_times(2)  # the 7th run finds nothing at approved
		self.assertEqual({"factory:needs-human"}, self.labels())
		self.assertEqual({"factory:approved"}, self.labels(3))  # the Navigator moves only the PR on
		((bot, subject, body),) = self.rig.handed
		self.assertEqual(("Monica", "PR 7 could not be merged 6 times"), (bot, subject))
		repo = f"https://github.com/{self.rig.settings.repo}"
		for part in (self.rig.settings.repo, f"{repo}/pull/7", f"{repo}/issues/3", "conflict", "Tries: 6"):
			self.assertIn(part, body)
		self.assertEqual(([], []), self.asked_the_owner())
		self.assertEqual(["blocked:gate-not-green"] * 3 + ["blocked:merge"] * 2 + ["stuck:navigator"], [r for _, r in self.results()])
		self.assertEqual("blocked:merge, try 6; told Monica", self.rig.runs()[-1]["note"])
		on_navigator, _ = digest._with_navigator(self.rig.runs(), self.rig.forge.query("needs-human"))
		self.assertEqual({"7"}, on_navigator)

	def test_the_message_links_the_last_comment_of_the_factory_or_the_owner(self):
		self.blocked_pr()
		self.gh.add_comment(7, "The Medic: which of the two should win?")
		self.gh.add_comment(7, "me too", author="visitor")
		self.ship_times(5)
		real = self.rig.forge.comments
		numbered = lambda id: [dataclasses.replace(c, url=f"https://comment/{n}") for n, c in enumerate(real(id), 1)]  # the fake gives all one link
		with mock.patch.object(self.rig.forge, "comments", numbered):
			self.ship()
		self.assertIn("Last comment: https://comment/3\n", self.rig.handed[0][2])

	def test_a_message_that_cannot_be_sent_alerts_and_flags_the_owner(self):
		self.blocked_pr()
		self.ship_times(5)
		self.rig.hand_over_fails = "There is no bot named Monica"
		self.ship()
		self.assertEqual({"factory:needs-human"}, self.labels())
		((number, reason),) = self.rig.alerts
		self.assertEqual("3", number)
		self.assertIn("PR #7 is approved but could not be merged", reason)
		self.assertIn("nobody could be told: There is no bot named Monica", reason)
		self.assertEqual([f"https://github.com/{self.rig.settings.repo}/issues/3"], [link for link, _ in self.rig.flags])
		self.assertEqual("stuck", self.results()[-1][1])

	def test_a_stage_move_or_a_verdict_starts_the_count_again(self):
		for name, restart in (("stage", lambda: self.move("approved")),
				("verdict", lambda: runlog.append(self.rig.ctx, "qa", "pr#7", "pass"))):
			with self.subTest(name):
				self.setUp()
				self.blocked_pr()
				self.ship_times(5)
				restart()
				self.ship_times(5)
				self.assertEqual(({"factory:approved"}, []), (self.labels(), self.rig.handed))
				self.ship()
				self.assertEqual(1, len(self.rig.handed))

	def test_the_navigator_moving_it_back_to_approved_starts_the_count_at_one(self):
		self.blocked_pr()
		self.ship_times(6)
		self.move("approved")
		self.ship()
		self.assertEqual({"factory:approved"}, self.labels())
		self.assertEqual((1, "blocked:merge"), (len(self.rig.handed), self.results()[-1][1]))

	def test_a_run_refused_as_stale_and_other_PRs_do_not_change_the_count(self):
		self.blocked_pr()
		self.ship_times(5)
		for station, ref, result in (("qa", "pr#7", "stale"), ("review", "pr#7", "stale-sha"), ("stage", "pr#8", "approved")):
			runlog.append(self.rig.ctx, station, ref, result)
		self.ship()
		self.assertEqual(1, len(self.rig.handed))

	def test_a_run_log_that_cannot_be_read_counts_as_the_sixth(self):
		for error in (PermissionError("denied"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")):
			with self.subTest(type(error).__name__):
				self.setUp()
				self.blocked_pr()
				with mock.patch.object(runlog, "read", side_effect=error):
					self.ship()
				self.assertEqual({"factory:needs-human"}, self.labels())
				((_, _, body),) = self.rig.handed
				self.assertIn("Tries: unknown", body)

	def test_a_good_PR_behind_a_blocked_one_merges_in_the_same_run(self):
		self.gh.add_issue(number=5, labels=["factory:approved"])
		self.blocked_pr()
		self.pr(B, comments=passed(B), number=8, branch="factory/5-work", body=NAMED.replace("3", "5"))
		self.assertEqual(["PR=7 BLOCKED merge (conflict?)", "PR=8 MERGED"], self.ship())
		self.assertEqual({"factory:approved"}, self.labels())

	def test_it_merges_by_itself_once_the_conflict_is_gone(self):
		self.blocked_pr()
		self.ship()
		self.gh.items[7]["mergeable"] = True
		self.assertEqual("PR=7 MERGED", self.only())


class OtherBaseTest(ShipCase):
	"""#387: ship tests a PR with the main branch, so it merges none that goes into another one."""

	def test_it_is_not_merged_one_comment_names_both_branches_and_the_next_PR_gets_its_turn(self):
		self.gh.add_issue(number=5, labels=["factory:approved"])
		self.pr(A, comments=passed(A), base="release")
		self.pr(B, comments=passed(B), number=8, branch="factory/5-work", body=NAMED.replace("3", "5"))
		self.assertEqual(["PR=7 BLOCKED wrong base", "PR=8 MERGED"], self.ship())
		self.ship()  # main has moved since the first run
		self.assertFalse(self.merged())
		self.assertEqual(({"factory:approved"}, "open"), (self.labels(), self.gh.items[3]["state"]))
		(comment,) = self.gh.comments(7)[2:]
		self.assertIn("`release`", comment)
		self.assertIn("`main`", comment)
		self.assertEqual([], self.gated)
		self.assertEqual([("pr#7", "blocked:wrong-base")] * 2, [r for r in self.results() if r[0] == "pr#7"])

	def test_the_sixth_run_hands_it_to_the_navigator(self):
		self.pr(A, comments=passed(A), base="release")
		for _ in range(6):
			self.ship()
		self.assertEqual({"factory:needs-human"}, self.labels())
		((_, _, body),) = self.rig.handed
		self.assertIn("Block: blocked:wrong-base", body)

	def test_a_target_that_changes_while_the_gate_runs_is_not_merged(self):
		self.pr(A, comments=passed(A), gate=False)
		self.during = lambda: self.gh.items[7].update(base="release")
		self.assertEqual("PR=7 BLOCKED wrong base", self.only())
		self.assertEqual([A], self.gated)
		self.assertFalse(self.merged())

	def test_a_target_that_changes_right_before_the_merge_is_not_merged(self):
		self.pr(A, comments=passed(A))
		real = self.rig.forge.merge

		def racing(id, expected, base):
			self.gh.items[7]["base"] = "release"
			return real(id, expected, base)
		with mock.patch.object(self.rig.forge, "merge", racing):
			self.assertEqual("PR=7 BLOCKED wrong base", self.only())
		self.assertFalse(self.merged())

	def test_it_merges_by_itself_once_the_target_is_put_right(self):
		self.pr(A, comments=passed(A), base="release")
		self.ship()
		self.gh.items[7]["base"] = "main"
		self.assertEqual("PR=7 MERGED", self.only())


class ItemMarkTest(ShipCase):
	"""#40: a PR whose body lost the item mark would leave its item open and unmoved after the merge."""

	def test_an_approved_PR_with_no_item_mark_merges_nothing_goes_to_needs_human_and_alerts_once(self):
		for head in (A, B):  # B: a HEAD nobody approved is refused too, rather than sent through review again
			with self.subTest(head=head):
				self.setUp()
				self.pr(head, comments=[*passed(A)], body="Closes #3")
				self.assertEqual("PR=7 BLOCKED no item mark", self.only())
				self.assertEqual([], self.ship())
				self.assertFalse(self.merged())
				self.assertEqual({"factory:needs-human"}, self.labels())
				self.assertEqual("open", self.gh.items[3]["state"])
				self.assertEqual([("pr#7", "blocked:no-item-mark")], self.results())
				self.assertEqual([("7", "PR has no factory:item mark; the item would be orphaned. "
					"Send it to rework: open-pr writes the description again")], self.rig.alerts)
				self.assertEqual([f"https://github.com/{self.rig.settings.repo}/pull/7"], [link for link, _ in self.rig.flags])  # the PR's own link: no item to key on

	def test_a_mark_that_is_not_the_branchs_item_merges_nothing_goes_to_needs_human_and_alerts_once(self):
		"""#89: a hand-edited body that lost its own mark but quotes item 13's would close 13."""
		self.gh.add_issue(number=13, labels=["factory:building"])
		self.pr(A, comments=[*passed(A)], body="Closes #3\n\n<!-- factory:item=13 -->")
		self.assertEqual("PR=7 BLOCKED item mark is not the branch's item", self.only())
		self.assertEqual([], self.ship())
		self.assertFalse(self.merged())
		self.assertEqual({"factory:needs-human"}, self.labels())
		self.assertEqual(("open", "open"), (self.gh.items[3]["state"], self.gh.items[13]["state"]))
		self.assertEqual([("pr#7", "blocked:item-mismatch")], self.results())
		self.assertEqual([("7", "PR's item mark names 13 but its branch factory/3-work names 3; not merged, so the wrong item is not closed. Send it to rework: open-pr writes the description again")],
			self.rig.alerts)
		self.assertEqual([f"https://github.com/{self.rig.settings.repo}/pull/7"], [link for link, _ in self.rig.flags])  # never item 13, which the wrong mark names

	def test_a_branch_that_names_no_item_merges_nothing(self):
		self.pr(A, comments=[*passed(A)], branch="feature/x")
		self.assertEqual("PR=7 BLOCKED item mark is not the branch's item", self.only())
		self.assertFalse(self.merged())
		self.assertEqual([f"https://github.com/{self.rig.settings.repo}/pull/7"], [link for link, _ in self.rig.flags])
		self.assertNotIn("rework", self.rig.alerts[0][1])
		self.assertIn("A person must fix the branch or the PR", self.rig.alerts[0][1])

	def test_no_mark_on_a_branch_that_names_no_item_does_not_advise_rework(self):
		self.pr(A, comments=[*passed(A)], branch="feature/x", body="Adds the thing.")
		self.assertEqual("PR=7 BLOCKED no item mark", self.only())
		self.assertNotIn("rework", self.rig.alerts[0][1])
		self.assertIn("A person must fix the branch or the PR", self.rig.alerts[0][1])

	def test_the_flag_comes_down_when_the_PR_leaves_needs_human(self):
		"""#104: ship flags the PR's own link, though the body may name an item, right or wrong"""
		for case, body, branch, extra in (("no mark, no item", "Adds the thing.", "factory/3-work", {}),
				("no mark, Closes #3", "Closes #3", "factory/3-work", {}),
				("another item's mark", "<!-- factory:item=13 -->", "factory/3-work", {}),
				("a branch that names no item", NAMED, "feature/x", {}),
				("GitHub would close #13 too", NAMED, "factory/3-work", {"closes": [3, 13]})):
			with self.subTest(case):
				self.setUp()
				self.gh.add_issue(number=13, labels=["factory:building"])
				self.pr(A, comments=[*passed(A)], body=body, branch=branch, **extra)
				self.ship()
				stage.run(self.rig.ctx, self.rig.tracker, self.rig.forge, ["pr", "7", "rework", "fixed"])
				own = f"https://github.com/{self.rig.settings.repo}/pull/7"
				self.assertEqual([own], [link for link, _ in self.rig.flags])
				self.assertEqual(1, self.rig.lowered.count((own, "rework")))

	def test_a_mark_the_summary_quotes_is_not_the_item_that_closes(self):
		"""#40 review: the summary for item 3 quotes the mark of 13; the merge closes 3 and leaves 13 alone."""
		self.gh.add_issue(number=13, labels=["factory:building"])
		self.pr(A, comments=[*passed(A)],
			body="Closes #3\n\nSame failure as #13, whose body lost `<!-- factory:item=13 -->`.\n\n<!-- factory:item=3 -->")
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual(("closed", "open"), (self.gh.items[3]["state"], self.gh.items[13]["state"]))

	def test_a_PR_GitHub_would_close_another_issue_with_merges_nothing_goes_to_needs_human_and_alerts_once(self):
		"""#113: GitHub's list decides, so a closing word in any form and an issue linked in the sidebar are refused alike."""
		for closes in ([3, 13], [13]):
			with self.subTest(closes=closes):
				self.setUp()
				self.gh.add_issue(number=13, labels=["factory:building"])
				self.pr(A, comments=[*passed(A)], closes=closes)
				self.assertEqual("PR=7 BLOCKED merge would close another issue", self.only())
				self.assertEqual([], self.ship())
				self.assertFalse(self.merged())
				self.assertEqual({"factory:needs-human"}, self.labels())
				self.assertEqual(("open", "open"), (self.gh.items[3]["state"], self.gh.items[13]["state"]))
				self.assertEqual([("pr#7", "blocked:closes-other")], self.results())
				self.assertEqual([("7", "merging this PR would also close #13, not only its item 3; not merged, so no other issue is closed. "
					"Send it to rework: reword the summary, or unlink the issue in the PR's sidebar")], self.rig.alerts)
				self.assertEqual([f"https://github.com/{self.rig.settings.repo}/pull/7"], [link for link, _ in self.rig.flags])

	def test_a_PR_GitHub_would_close_only_the_item_with_merges_whatever_the_body_says(self):
		self.gh.add_issue(number=13, labels=["factory:building"])
		self.pr(A, comments=[*passed(A)], closes=[3, "acme/other#13"],
			body="Closes #3\n\nA stray `fixes #13` in a code span.\n\n<!-- factory:item=3 -->")
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual(("closed", "open"), (self.gh.items[3]["state"], self.gh.items[13]["state"]))

	def test_without_GitHubs_list_nothing_merges_and_the_PR_stays_approved(self):
		self.pr(A, comments=[*passed(A)], closes=[3])
		self.gh.graphql_errors = True
		self.ship(code=1)
		self.assertFalse(self.merged())
		self.assertEqual(({"factory:approved"}, [("pr#7", "skipped:unreadable")], []), (self.labels(), self.results(), self.rig.alerts))
		self.gh.graphql_errors = False
		self.assertEqual("PR=7 MERGED", self.only())


class UnreadableTest(ShipCase):
	def test_the_next_PR_ships_and_the_unreadable_one_stays_as_it_was(self):
		for what, method, path in (("closing list", "POST", "graphql"), ("details", "GET", "/pulls/7")):
			with self.subTest(what):
				self.setUp()
				self.gh.add_issue(number=5, labels=["factory:approved"])
				self.pr(A, comments=passed(A))
				self.pr(B, comments=passed(B), number=9, branch="factory/5-work", body=NAMED.replace("3", "5"))
				self.gh.fail(method, path, times=1)
				skipped, shipped = self.ship(code=1)
				self.assertRegex(skipped, "^PR=7 SKIPPED .*HTTP 503")
				self.assertEqual("PR=9 MERGED", shipped)
				self.assertEqual((False, True), (self.merged(7), self.merged(9)))
				self.assertEqual(({"factory:approved"}, passed(A), []), (self.labels(7), self.gh.comments(7), self.rig.alerts))
				self.assertEqual([("pr#7", "skipped:unreadable"), ("pr#9", "merged")], self.results())
				(row,) = [r for r in self.rig.runs() if r["ref"] == "pr#7"]
				self.assertIn("HTTP 503", row["note"])

	def test_a_merge_that_may_have_happened_stops_the_run_and_is_not_a_skip(self):
		self.pr(A, comments=passed(A))
		self.gh.fail("PUT", "/pulls/7/merge")
		with self.assertRaisesRegex(Unverified, "may or may not have merged"):
			self.ship()
		self.assertEqual([], self.results())


class CarriedTest(ShipCase):
	"""A clean merge of the base after approval keeps the verdict. Real repository: base M0, the PR's commit P (approved),
	the base moves to M1, M1 is merged into the PR."""

	@classmethod
	def setUpClass(cls):
		h = History()
		m0 = h.commit("main", "M0", {"a.txt": "0\n"})
		p = h.commit("pr", "P", {"p.txt": "p\n"}, m0)
		m1 = h.commit("main", "M1", {"m.txt": "1\n"}, m0)
		mg = h.commit("pr", "merge main", {"m.txt": "1\n"}, p, m1)
		x = h.commit("pr", "extra edit after the merge", {"p.txt": "p\nextra\n"}, mg)
		evil = h.commit("evil", "merge main (hand edit)", {"m.txt": "1\n", "p.txt": "p\nevil\n"}, p, m1)
		s = h.commit("side", "other branch", {"s.txt": "s\n"}, m1)
		side = h.commit("pr2", "merge other branch", {"m.txt": "1\n", "s.txt": "s\n"}, p, s)
		m2 = h.commit("main", "M2", {"n.txt": "2\n"}, m1)
		other = h.commit("pr3", "merge a later main", {"m.txt": "1\n", "n.txt": "2\n"}, p, m2)
		sha = h.write(RIG)
		cls.P, cls.MG, cls.X, cls.EVIL, cls.SIDE, cls.OTHER, cls.M1, cls.M2 = (sha[m] for m in (p, mg, x, evil, side, other, m1, m2))

	def setUp(self):
		super().setUp()
		self.origin.move("main", self.M1)

	def decide(self, head: str, approved: str | None = None) -> str:
		self.pr(head, comments=[*passed(approved or self.P)])
		return self.only()

	def test_HEAD_is_the_approved_commit_plus_a_clean_main_merge(self):
		"""(e) HEAD = approved + clean main merge: merge, no re-review | ...merges exactly the new HEAD | ...not sent back to review"""
		with mock.patch.object(self.rig.forge, "merge", wraps=self.rig.forge.merge) as merge:
			self.assertEqual("PR=7 MERGED", self.decide(self.MG))
		merge.assert_called_once_with("7", self.MG, "main")
		self.assertNotIn("factory:review", self.labels())

	def test_a_carried_approval_is_commented_and_logged(self):
		self.decide(self.MG)
		(comment,) = [c for c in self.gh.comments(7) if "plus clean merges" in c]
		self.assertEqual(f"HEAD {self.MG[:12]} is the approved commit {self.P[:12]} plus clean merges of `main` only "
			"(merged by git, no hand edits): the approval stands; only the gate must be green on this HEAD.", comment)
		(carried,) = [r for r in self.rig.runs() if r["result"] == "carried"]
		self.assertEqual(f"approved {self.P[:12]} → HEAD {self.MG[:12]} (clean merge of main)", carried["note"])

	def test_the_owner_s_approval_of_protected_files_stands_after_a_clean_main_merge(self):
		self.pr(self.MG, comments=passed(self.P), files=["test.sh", "tools/dev/verify.sh"])
		self.rig.answers = {f"May PR #7 be merged as it was checked at {self.P[:12]}?": ["Approve"]}
		self.assertEqual("PR=7 MERGED", self.only())

	def test_a_blocked_carried_HEAD_is_commented_and_logged_once(self):
		"""#353: a blocked PR stays at approved, so ship meets the same HEAD at every run."""
		self.pr(self.MG, comments=passed(self.P), mergeable=False)
		for _ in range(3):
			self.assertEqual("PR=7 BLOCKED merge (conflict?)", self.only())
		self.assertEqual(1, sum("plus clean merges" in c for c in self.gh.comments(7)))
		self.assertEqual(1, self.results().count(("pr#7", "carried")))

	def test_the_gate_must_still_be_green_on_the_new_HEAD(self):
		self.pr(self.MG, comments=[*passed(self.P)], gate=False)
		self.gh.add_status(self.MG, "failure")
		self.gh.add_status(self.P, "success")
		self.assertEqual("PR=7 BLOCKED gate", self.only())

	def test_a_plain_commit_after_approval_needs_re_review(self):
		"""(e) a plain commit after approval: needs re-review"""
		self.assertEqual("PR=7 BLOCKED head not approved", self.decide(self.X))

	def test_a_hand_edited_merge_needs_re_review(self):
		"""(e) hand-edited merge: needs re-review"""
		self.assertEqual("PR=7 BLOCKED head not approved", self.decide(self.EVIL))

	def test_merging_a_branch_that_is_not_the_base_needs_re_review(self):
		"""(e) merging a branch that is not main: needs re-review"""
		self.assertEqual("PR=7 BLOCKED head not approved", self.decide(self.SIDE))

	def test_an_approved_commit_that_is_not_an_ancestor_needs_re_review(self):
		self.assertEqual("PR=7 BLOCKED head not approved", self.decide(self.MG, approved=self.EVIL))

	def test_a_commit_the_repository_does_not_have_needs_re_review(self):
		self.assertEqual("PR=7 BLOCKED head not approved", self.decide(NO_COMMIT, approved="e" * 40))

	def test_a_clean_main_merge_between_the_review_pass_and_the_QA_pass_merges(self):
		"""#158: review passed P, main was merged cleanly while the PR waited at qa, QA passed the merge"""
		self.pr(self.MG, comments=[mark("review", "pass", self.P), mark("qa", "pass", self.MG)])
		self.assertEqual("PR=7 MERGED", self.only())

	def test_any_other_commit_between_the_review_pass_and_the_QA_pass_needs_re_review(self):
		for name in ("X", "EVIL", "SIDE"):
			with self.subTest(name):
				self.setUp()
				sha = getattr(self, name)
				self.pr(sha, comments=[mark("review", "pass", self.P), mark("qa", "pass", sha)])
				self.assertEqual("PR=7 BLOCKED head not approved", self.only())

	def test_a_clean_main_merge_QA_did_not_pass_needs_re_review(self):
		"""#158: HEAD carries review's commit but not the one QA passed (a force-push after QA)"""
		self.origin.move("main", self.M2)
		self.pr(self.OTHER, comments=[mark("review", "pass", self.P), mark("qa", "pass", self.MG)])
		self.assertEqual("PR=7 BLOCKED head not approved", self.only())


class CarriedLimitTest(ShipCase):
	"""At most 20 merges between the approved commit and HEAD. Each step costs a handful of git spawns (a third of a second
	each on Windows), so the boundary is checked with the limit lowered to 2, and the real limit is pinned apart."""

	@classmethod
	def setUpClass(cls):
		h = History()
		main = h.commit("main", "M0", {"a.txt": "0\n"})
		pr = h.commit("pr", "P", {"p.txt": "p\n"}, main)
		chain, mains = [pr], [main]  # chain[k] = the PR after k merges of the base, mains[k] = the last base merged
		for k in range(1, 4):
			main = h.commit("main", f"M{k}", {f"m{k}.txt": f"{k}\n"}, main)
			pr = h.commit("pr", f"merge main {k}", {f"m{k}.txt": f"{k}\n"}, pr, main)
			chain.append(pr)
			mains.append(main)
		sha = h.write(RIG)
		cls.chain, cls.mains = ([sha[m] for m in row] for row in (chain, mains))

	def test_the_limit_is_20(self):
		"""at most 20 steps"""
		self.assertEqual(20, ship.MAX_CARRY_STEPS)

	def test_merges_up_to_the_limit_keep_the_approval(self):
		"""at most 20 steps: 20 are carried (here: the limit is 2)"""
		self.origin.move("main", self.mains[2])
		self.pr(self.chain[2], comments=[*passed(self.chain[0])])
		with mock.patch.object(ship, "MAX_CARRY_STEPS", 2):
			self.assertEqual("PR=7 MERGED", self.only())

	def test_one_merge_more_does_not(self):
		"""at most 20 steps: 21 are not (here: 3 with the limit 2)"""
		self.origin.move("main", self.mains[3])
		self.pr(self.chain[3], comments=[*passed(self.chain[0])])
		with mock.patch.object(ship, "MAX_CARRY_STEPS", 2):
			self.assertEqual("PR=7 BLOCKED head not approved", self.only())


if __name__ == "__main__":
	unittest.main()
