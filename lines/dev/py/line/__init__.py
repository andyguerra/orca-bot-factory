"""The dev line's commands, `factory <command>`: what its stations and prechecks ask of the tracker and the forge.

`factory.cli` looks a command up here when the engine does not have it. Each command's `run` takes the tracker and the
forge as arguments, so tests hand it fakes; this module loads the real ones.
"""
from __future__ import annotations

from factory import context, trackers
from factory.cli import FACTORY_DIR
from factory.errors import Die
from factory.ports import Refused, Unverified

from . import (cannot_join, changed_tests, claim, comments, digest, escalate, gate, gitleaks, has_liaison, has_medic, has_qa_batch,
	has_review, has_work, liaison_feed, liaison_post, mouse, next_pr, open_pr, post, propose, push, release_folder, ship, still_mine,
	verdict, where)

USAGE = """dev line:
  cannot-join <pr> <report>                         the PR and main contradict each other: post the report, move the PR and its issue to
                                                    needs-human and tell the Navigator
  changed-tests <sha>                               list the old test files in which the commit changed or removed lines
  claim <lane>                                      take work for builder lane opus|sonnet: prints MODE, ISSUE, PR and BRANCH lines
  comments [pr] <id>                                print the trusted comments of an item or (pr) a PR, the ones a run acts on
  digest                                            post the daily digest on the digest thread and print it
  escalate <item> "<reason>" [pr]                   hand builder:sonnet's work to builder:opus
  gate                                              scan for secrets, push, run tools/dev/verify.sh, write the factory/checks status
  has-liaison                                       exit 0 when Jared has news (a merge, marketing feedback, a comment); 1 none; 2 unreadable
  has-medic                                         exit 0 when the Medic has a blocked merge, a failed release or a Nhip error to look at
  has-qa-batch                                      print the qa:batch queue and exit 0 when it is time for a QA batch run; else exit 1
  has-review                                        exit 0 when a review should run now (the Reviewer's precheck); a PR that conflicts with main
                                                    goes to rework to be joined first, a few at a time
  has-work <lane>                                   exit 0 and print `rework` or `new` when the lane has work to claim (the builder's precheck);
                                                    first sends PRs whose builder is gone back to rework and, with the
                                                    WIP limit full, recovers issues whose builder is gone
  liaison-feed                                      print Jared's data as JSON: merges since his last update, work in progress, feedback
  liaison-post <file>                               post the file as Jared's update on the liaison thread, then move his time mark
  mouse claim|release|status [pr]                   the exclusive real mouse for QA, held by one run; a run releases only its own lock
  next-pr <stage> [S|M]                             print the next open PR at the stage, in `in_queue_order` (size S, or not S); exit 1 when none.
                                                    review: a PR that conflicts with main and can still be joined is passed over;
                                                    qa: a PR lent the mouse goes first while no run holds the mouse
  open-pr <item>                                    open the PR for this branch (the gate must be green on HEAD); prints PR=<id>
  post new <file> "<title>" [label ...]            file it as a new issue at factory:idea (a report: no stage); prints ISSUE=<id>
  post <item> <file>                                comment the file on an item; both refuse a file without its Needs: line
  propose <title> <body-file>                       file a proposal as a factory:idea issue for the Navigator to check; prints ISSUE=<id>
  push                                              scan the branch for secrets and push it, with no verify.sh and no status: unfinished work
  release-folder add <commit>|remove                release.sh's own: check the commit out beside the checkout and print the folder; remove it
  setup-gitleaks                                    install the pinned gitleaks the gate runs (SHA-256 checked) in the state folder
  ship                                              merge the approved PRs that passed review and QA, each once the gate is green on it together
                                                    with the newest base (ship merges that in and runs the gate); print PR=<id> lines
  still-mine <pr> <stage> <station>                 exit 0 while the PR is at the stage; 1 once it left (logged stale) or another run
                                                    holds this run's station (logged lease-lost), and a QA run's mouse is
                                                    given back; 2 when unreadable
  verdict <pr> <station> <verdict> [report] [sha]   a station's verdict: pass|changes|needs-human|noship (QA also needs-mouse);
                                                    review and QA pass the PR HEAD read when the run started; a QA verdict
                                                    gives back the mouse this run holds for the PR; refused when another run
                                                    holds this run's station (logged lease-lost)
  where <item>                                      what happened to an item and its run: stage, claim, workspace, gate, change, chat"""


def _command(module, judges: bool = False):
	"""`judges`: the command decides about a pull request, so it goes by the main branch's rules as they are now, or stops."""
	def command(args: list[str]) -> int:
		ctx = context.load(FACTORY_DIR, fetch=judges)
		tracker, forge = trackers.load(ctx)
		try:
			return module.run(ctx, tracker, forge, args)
		except (Unverified, Refused) as e:  # a read or write the tracker or the forge did not complete: a refusal, not a crash
			raise Die(str(e)) from e
	return command


def _gate(args: list[str]) -> int:
	"""Its environment first: with one git refuses, even the factory's state folder cannot be found (#323)."""
	problem = gate.git_env_problem()
	if problem:
		print(f"GATE=fail:scanner (not pushed): {problem}: unset it, then run the gate again")
		return 1
	return _command(gate, judges=True)(args)


def _local(module):
	"""A command that reads only the factory's own state: `module.run(ctx, args)`, no tracker and no forge."""
	def command(args: list[str]) -> int:
		return module.run(context.load(FACTORY_DIR), args)
	return command


COMMANDS = {
	"cannot-join": _command(cannot_join),
	"changed-tests": _local(changed_tests),
	"claim": _command(claim),
	"comments": _command(comments),
	"digest": _command(digest),
	"escalate": _command(escalate),
	"gate": _gate,
	"has-liaison": _command(has_liaison),
	"has-medic": _local(has_medic),
	"has-qa-batch": _command(has_qa_batch),
	"has-review": _command(has_review),
	"has-work": _command(has_work),
	"liaison-feed": _command(liaison_feed),
	"liaison-post": _command(liaison_post),
	"mouse": _command(mouse),
	"next-pr": _command(next_pr),
	"open-pr": _command(open_pr, judges=True),
	"post": _command(post),
	"propose": _command(propose),
	"push": _local(push),
	"release-folder": _local(release_folder),
	"setup-gitleaks": _local(gitleaks),
	"ship": _command(ship, judges=True),
	"still-mine": _command(still_mine),
	"verdict": _command(verdict, judges=True),
	"where": _command(where),
}
