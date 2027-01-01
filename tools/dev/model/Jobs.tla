-------------------------------- MODULE Jobs --------------------------------
(* Who holds a job, and when a run counts as dead (#251).

One action is one step of the code that nothing can interrupt; the comment above it names the function. A rule is a name
in Rules and something that may go wrong outside is a name in Mishaps, so one model shows today's code, the new rules, and
what each rule is for. check.py holds the settings; docs/design/who-holds-a-job.md says it all in plain words.

A review station (QA too) holds a job only through its lease. A build station also claims the issue (`building`), and
recovery can take that claim back.

Rules                 on main?    issue
 pause                yes         a paused scheduler starts nothing
 same-commit          yes         #158  a verdict counts only for the commit that was read
 stale-run-stops      yes         #167  a run whose lease is not the station's current one ends at the start
 return-resets-ages   yes         #228  after the PC was off, ages count again from the return
 question-is-alive    yes         #151  a chat that waits on a question is alive
 loser-writes-nothing no          #229  a run whose station another run holds writes nothing
 recover-sent-back    no          #239  recovery also covers a sent-back PR, and looks each time
 recovery-asks-orca   no          #150  recovery leaves the claim of a chat that Orca calls live
 recovery-limit       no          none  ... but only up to the time limit
 limit-from-start     no          none  the time limit counts from the run's start, not from its dispatch
 lease-before-run     no          none  the scheduler writes the lease before it asks Orca for the run
 lease-one-step       no          none  reading a lease and then writing or deleting it is one step
 claim-line-first     no          none  a claim writes its run-log line before it moves the issue
 builder-checks-claim no          none  a builder opens its PR only while the claim is still its own
 join-skips-picked    yes         #366  the scheduler sends no job to be joined that a run picked, up to the time limit

Mishaps
 lost      the answer to "create" gets lost although the run was made, or Orca refuses to make it
 no-answer Orca does not answer the scheduler's question
 skip      Orca skips the run it was asked for
 kill      the scheduler is killed between two steps
 die, hang a run dies; a run hangs for ever while Orca calls it working
 sleep     the PC sleeps
 cut       check, comment and new stage are not one step, so a run can die or lose its job between them
 slow-wake (a) a chat that will wake up looks finished for longer than the quiet time
 late      (b) a live run passes its time limit
 limited   (c) a model limit takes the lease of a run that wakes up later *)
EXTENDS Naturals, FiniteSets, TLC

CONSTANTS Kind,      \* "review" or "build"
	Stations, Runs, Jobs, NoRun, NoJob,
	Rules, Mishaps,
	Start, Quiet, Limit, \* ages, in units of time: 15 minutes to start, 45 quiet minutes, FACTORY_LEASE_TTL
	Returns,         \* TRUE: every job starts new and may be sent back once. FALSE: one is new, the rest are sent back
	Wip,             \* FACTORY_WIP_<lane>
	CountResults     \* TRUE where OneResult is checked; elsewhere the count would only multiply the states

VARIABLES
	lease,   \* station -> its lease file
	tick,    \* the scheduler: its next step, the run it reads or made, `started` as it read it, paused when it began
	run,     \* what each run does. One that is over and that nothing names any more is used again as a new run
	job,     \* its stage, round, claim (owner, run-log line, age) and the results written in this round. For a review, line
	         \* and age are only the `picked` line of the run log: a note that a run took the job, not a hold on it
	calm     \* TRUE once nothing more goes wrong: only DeadIsPickedUp needs it, elsewhere it stays FALSE

vars == <<lease, tick, run, job, calm>>

On(rule) == rule \in Rules
Allowed(mishap) == mishap \in Mishaps
May(mishap) == ~calm /\ Allowed(mishap)

NoLease == [run |-> NoRun, started |-> FALSE, age |-> 0]
Idle == [pc |-> "idle", s |-> CHOOSE s \in Stations : TRUE, run |-> NoRun, started |-> FALSE, paused |-> FALSE]
NewRun == [pc |-> "none", s |-> CHOOSE s \in Stations : TRUE, job |-> NoJob, round |-> 0, up |-> 0, idle |-> 0]
Unclaimed == [stage |-> "ready", round |-> 1, owner |-> NoRun, line |-> FALSE, age |-> 0, results |-> 0]

Init ==
	/\ lease = [s \in Stations |-> NoLease]
	/\ tick = Idle
	/\ run = [r \in Runs |-> NewRun]
	/\ job = [j \in Jobs |-> [Unclaimed EXCEPT !.round = IF Returns \/ j = CHOOSE n \in Jobs : TRUE THEN 1 ELSE 2]]
	/\ calm = FALSE

Working == {"claiming", "work", "question", "background", "write"}   \* on a job
Started == {"pick"} \cup Working \cup {"finish", "release"}
Live == {"fired", "start"} \cup Started

At(r, pc) == run[r].pc = pc
Ended == {"over", "hung"}   \* over: finished, dead, or never started by Orca

(* The runs become rs. A run that ended and that no lease, claim or tick names any more makes room for a new one. *)
Named(r) == tick.run = r \/ (\E s \in Stations : lease[s].run = r) \/ (\E j \in Jobs : job[j].owner = r)
RunsAre(rs) == run' = [r \in Runs |-> IF rs[r].pc \in Ended /\ ~Named(r)' THEN NewRun ELSE rs[r]]
Go(r, pc) == RunsAre([run EXCEPT ![r].pc = pc])
End(r, pc) == RunsAre([run EXCEPT ![r] = [NewRun EXCEPT !.pc = pc, !.s = run[r].s]])
Min(a, b) == IF a < b THEN a ELSE b

-----------------------------------------------------------------------------
(* Work and recovery: lines/dev/py/line/ *)

SentBack == {j \in Jobs : job[j].stage = "ready" /\ job[j].round > 1}
Ready == {j \in Jobs : job[j].stage = "ready"}
Building == {j \in Jobs : job[j].stage = "building"} \cup SentBack   \* a sent-back PR keeps its issue at `building`

(* What a run may take now: next_pr.pick; claim.claim, sent-back work first, then the WIP limit. *)
Takeable ==
	IF Kind = "review" THEN Ready
	ELSE IF SentBack /= {} THEN SentBack
	ELSE IF Cardinality(Building) < Wip THEN Ready ELSE {}

ClaimLockFree == \A r \in Runs : run[r].pc /= "claiming"

(* What Orca says of a run's chat: orca.chat_idle_since. Without the rule, a chat that waits on a question is read as over. *)
Over(r) ==
	\/ At(r, "over")
	\/ At(r, "background") /\ run[r].idle >= Quiet
	\/ At(r, "question") /\ ~On("question-is-alive")

(* recover.gone. The last sign of life is taken to be the claim: a run may work for long without another. *)
Gone(j) ==
	LET c == job[j] IN
	/\ c.stage = "building" /\ c.line
	/\ c.round = 1 \/ On("recover-sent-back")
	/\ \A s \in Stations : lease[s].run = NoRun
	/\ c.age >= Quiet
	/\ On("recovery-asks-orca") => Over(c.owner) \/ (On("recovery-limit") /\ c.age >= Limit)

(* has_work.run looks for sent-back work first, and recovers only when the WIP limit is full. *)
Recoverable ==
	IF Kind = "build" /\ ClaimLockFree /\ (On("recover-sent-back") \/ (SentBack = {} /\ Cardinality(Building) >= Wip))
	THEN {j \in Jobs : Gone(j)} ELSE {}

Closed(j) == [job[j] EXCEPT !.owner = NoRun, !.line = FALSE, !.age = 0]
CountResult(n) == IF CountResults THEN Min(n + 1, 2) ELSE 0

-----------------------------------------------------------------------------
(* The scheduler: engine/py/factory/tick.py. tick.lock makes a tick one step for every other tick, so one scheduler covers
"started twice": the second finds the lock held and stops (Tick.run). A tick here does one thing for one station; the code
goes through them all. What a tick only reads is one step with what it does about it, unless another part can come between:
the lease it read and the one it deletes, and the run it asked for and the lease it writes.

Tick._tick reads the pause once, at the start, and the owner can pause at any moment: so what this tick
reads is either value. That is all there is of the pause here. A tick that began before the pause may still start a run after it. *)
Begins(next) == \E paused \in BOOLEAN : (On("pause") => ~paused) /\ tick' = [next EXCEPT !.paused = paused]

(* Tick._release_leases reads the lease and asks Orca; it acts on the answer in the next step. A run that is over before it
marked its lease is mostly gone from Orca's list; where it is not, the lease stays, as when Orca does not answer. *)
MayRelease(l) ==
	\/ l.age >= Limit
	\/ ~l.started /\ l.age >= Start /\ run[l.run].pc \in {"none", "asked", "over"}
	\/ l.started /\ l.age >= Quiet /\ Over(l.run)

TickReads(s) ==
	/\ tick.pc = "idle"
	/\ Begins([Idle EXCEPT !.pc = "release", !.s = s, !.run = lease[s].run, !.started = lease[s].started])
	/\ UNCHANGED <<calm, lease, run, job>>

(* In the end asking for a run works: the scheduler does not give it up before Orca has started it. *)
InTime(s) == calm => run[lease[s].run].pc \notin {"asked", "fired", "start"}
TickReadsLease(s) == lease[s].run /= NoRun /\ InTime(s) /\ MayRelease(lease[s]) /\ TickReads(s)

(* The branch `elif lim.get(model)`: it does not ask Orca, and a lease that waits for its start is past it. *)
ModelLimited(s) == May("limited") /\ lease[s].run /= NoRun /\ (lease[s].started \/ lease[s].age < Start) /\ TickReads(s)

(* The end of Tick._release_leases: unlink the file, whoever's it is by now. Before that it removes a run that never fired
from Orca's list, but not at the limit, and it goes on when Orca could not. *)
TickReleases ==
	/\ tick.pc = "release"
	/\ LET same == lease[tick.s].run = tick.run /\ lease[tick.s].started = tick.started
		does == ~On("lease-one-step") \/ same IN
		/\ lease' = IF does THEN [lease EXCEPT ![tick.s] = NoLease] ELSE lease
		/\ tick' = Idle
		/\ UNCHANGED <<calm, job>>
		/\ \E removes \in {FALSE, does /\ At(tick.run, "asked")} :
			RunsAre(IF removes THEN [run EXCEPT ![tick.run] = NewRun] ELSE run)

(* Tick._dispatch, the precheck of a build station: recover._recover sends the issue back to ready, or opens its PR when
its branch passed the gate. *)
Recovers(j) ==
	/\ tick.pc = "idle" /\ j \in Recoverable
	/\ \E opens \in BOOLEAN :
		job' = [job EXCEPT ![j] = IF opens THEN [Closed(j) EXCEPT !.stage = "away", !.results = CountResult(@)]
			ELSE [Closed(j) EXCEPT !.stage = "ready"]]
	/\ UNCHANGED <<calm, lease, tick>>
	/\ RunsAre(run)

(* Tick._dispatch, the precheck of the review station: has_review.run sends a job that conflicts to be joined. It holds
review-queue.lock, as a run does while it picks, so this is one step. The builder's work in between is not modelled: the job
is back at once, as its next round, since its commit is new. *)
SendsToJoin(j) ==
	/\ Kind = "review" /\ tick.pc = "idle"
	/\ \E s \in Stations : lease[s].run = NoRun
	/\ job[j].stage = "ready" /\ job[j].round = 1
	/\ On("join-skips-picked") => ~job[j].line \/ job[j].age >= Limit
	/\ job' = [job EXCEPT ![j] = [Unclaimed EXCEPT !.round = 2]]
	/\ UNCHANGED <<calm, lease, tick>>
	/\ RunsAre(run)

(* Tick._dispatch: orca.create, then lease.write. A recovery that cannot read what it needs does not hold it back. *)
Free == {r \in Runs : At(r, "none") /\ ~Named(r)}
NextRun == CHOOSE r \in Free : TRUE
CanAsk(s) == tick.pc = "idle" /\ lease[s].run = NoRun /\ Takeable /= {} /\ Free /= {}
Asked(r, s) == RunsAre([run EXCEPT ![r] = [NewRun EXCEPT !.pc = "asked", !.s = s]])
WritesLease(s, r) == lease' = [lease EXCEPT ![s] = [NoLease EXCEPT !.run = r]]

TickAsks(s) ==
	/\ CanAsk(s)
	/\ IF On("lease-before-run")
		THEN
			/\ Begins([Idle EXCEPT !.pc = "create", !.s = s, !.run = NextRun])
			/\ WritesLease(s, NextRun)
			/\ UNCHANGED <<calm, job, run>>
		ELSE
			/\ Begins([Idle EXCEPT !.pc = "write", !.s = s, !.run = NextRun])
			/\ UNCHANGED <<calm, lease, job>>
			/\ Asked(NextRun, s)
TickWritesLease == tick.pc = "write" /\ WritesLease(tick.s, tick.run) /\ tick' = Idle /\ UNCHANGED <<calm, job>> /\ RunsAre(run)
TickCreates == tick.pc = "create" /\ tick' = Idle /\ UNCHANGED <<calm, lease, job>> /\ Asked(tick.run, tick.s)

(* When Orca refuses to make the run, nothing changes, or its lease stays behind. With the lease first, a lost answer is one
that nobody needs. *)
AnswerIsLost(s) ==
	/\ May("lost")
	/\ UNCHANGED <<calm, lease, job>>
	/\ IF tick.pc = "create" THEN s = tick.s /\ tick' = Idle /\ RunsAre(run)
		ELSE ~On("lease-before-run") /\ CanAsk(s) /\ UNCHANGED tick /\ Asked(NextRun, s)

TickIsKilled == May("kill") /\ tick.pc /= "idle" /\ tick' = Idle /\ UNCHANGED <<calm, lease, job>> /\ RunsAre(run)

-----------------------------------------------------------------------------
(* A run *)

(* At any time after it was asked: `--by` is when a one-off run is due, and Orca tries again when it could not start it then
(runOnceDue in src/main/automations/automation-due-runs.ts in github.com/stablyai/orca). *)
OrcaFires(r) == At(r, "asked") /\ UNCHANGED <<calm, lease, tick, job>> /\ Go(r, "fired")
OrcaSkips(r) == May("skip") /\ At(r, "asked") /\ UNCHANGED <<calm, lease, tick, job>> /\ End(r, "over")

Mine(r) == lease[run[r].s].run = r
MarkStarted(r, age) == lease' = [lease EXCEPT ![run[r].s] =
	[run |-> r, started |-> TRUE, age |-> IF On("limit-from-start") THEN 0 ELSE age]]

(* workspace.start: lease.start reads the lease. Without the rule, a run whose lease is not its own goes on. *)
RunStarts(r) ==
	/\ At(r, "fired")
	/\ UNCHANGED <<calm, tick, job>>
	/\ IF ~Mine(r) THEN UNCHANGED lease /\ (IF On("stale-run-stops") THEN End(r, "over") ELSE Go(r, "pick"))
		ELSE IF On("lease-one-step") THEN MarkStarted(r, lease[run[r].s].age) /\ Go(r, "pick")
		ELSE UNCHANGED lease /\ run' = [run EXCEPT ![r].pc = "start", ![r].up = lease[run[r].s].age]

(* ... and writes it back as it read it, `started` added. Until then `up` keeps the age it read. When Orca gives the workspace
another name, workspace.start marks the lease once more before the run picks a job: the same step again, not modelled. *)
RunMarksLease(r) ==
	/\ At(r, "start")
	/\ MarkStarted(r, run[r].up)
	/\ run' = [run EXCEPT ![r].pc = "pick", ![r].up = 0]
	/\ UNCHANGED <<calm, tick, job>>

(* `job` and the others have their next value when the runs get theirs: moving the job may free a run it named. *)
Leaves(r) == IF Mine(r) THEN RunsAre([run EXCEPT ![r] = [NewRun EXCEPT !.pc = "finish", !.s = run[r].s, !.up = run[r].up]])
	ELSE End(r, "over")   \* it has no lease to release, and will not get one

(* next_pr.run; claim.claim up to its first write, under the lane's claim lock. *)
RunPicks(r) ==
	/\ At(r, "pick")
	/\ Kind = "build" => ClaimLockFree
	/\ UNCHANGED <<calm, lease, tick>>
	/\ IF Takeable = {} THEN UNCHANGED job /\ Leaves(r)
		ELSE \E j \in Takeable :
			/\ run' = [run EXCEPT ![r].pc = IF Kind = "review" THEN "work" ELSE "claiming", ![r].job = j,
				![r].round = job[j].round]
			/\ job' = IF Kind = "review" THEN
					\* Only a job of the first round can be sent, so only there does the note matter.
					(IF On("join-skips-picked") /\ job[j].round = 1 THEN [job EXCEPT ![j].line = TRUE, ![j].age = 0] ELSE job)
				ELSE IF On("claim-line-first") THEN [job EXCEPT ![j].owner = r, ![j].line = TRUE, ![j].age = 0]
				ELSE [job EXCEPT ![j].owner = r, ![j].stage = "building", ![j].age = 0]

(* claim.claim: its second write, the `claimed` line of the run log (or, with the line first, the stage). *)
RunEndsClaim(r) ==
	/\ At(r, "claiming")
	/\ job' = [job EXCEPT ![run[r].job].line = TRUE, ![run[r].job].stage = "building"]
	/\ UNCHANGED <<calm, lease, tick>>
	/\ Go(r, "work")

(* A chat that counts as alive is to every other part the same as one that works, so with the rule this step is not needed. *)
RunAsks(r) == ~On("question-is-alive") /\ ~calm /\ At(r, "work") /\ UNCHANGED <<calm, lease, tick, job>> /\ Go(r, "question")
OwnerAnswers(r) == At(r, "question") /\ UNCHANGED <<calm, lease, tick, job>> /\ Go(r, "work")

(* engine/RUN.md, "Not finished until the result": its turn ends while a background command goes on. *)
RunWaits(r) == ~calm /\ At(r, "work") /\ UNCHANGED <<calm, lease, tick, job>> /\ Go(r, "background")
CommandEnds(r) ==
	/\ At(r, "background")
	/\ run' = [run EXCEPT ![r].pc = "work", ![r].idle = 0]
	/\ UNCHANGED <<calm, lease, tick, job>>

(* The checks before a result: verdict.verdict and still_mine.run for a review, open_pr.open_pr (none) for a build. *)
MayWrite(r) ==
	LET j == job[run[r].job]
		holder == lease[run[r].s].run IN
	IF Kind = "review" THEN
		/\ j.stage = "ready"
		/\ On("same-commit") => j.round = run[r].round
		/\ On("loser-writes-nothing") => holder \in {NoRun, r}
	ELSE On("builder-checks-claim") => j.owner = r

Moved(j) == [Closed(j) EXCEPT !.stage = "away"]

(* A review of an older commit writes `stale-sha`, which ends the note on the job, whichever run picked it. *)
RunIsRefused(r) ==
	/\ At(r, "work") /\ ~MayWrite(r)
	/\ LET j == run[r].job IN
		job' = IF Kind = "review" /\ job[j].round /= run[r].round THEN [job EXCEPT ![j] = Closed(j)] ELSE job
	/\ UNCHANGED <<calm, lease, tick>>
	/\ Leaves(r)

(* verdict.verdict, open_pr.open_pr: check, comment (or PR), new stage. With "cut" the run can die or lose its job on the
way, else it is one step. The comment counts with the check: from outside, dying between the two is dying before the check,
and a second run that comes between them finds the job at its old stage either way. *)
RunChecks(r) ==
	/\ At(r, "work") /\ MayWrite(r)
	/\ UNCHANGED <<calm, lease, tick>>
	/\ IF Allowed("cut")
		THEN job' = [job EXCEPT ![run[r].job].results = CountResult(@)] /\ Go(r, "write")
		ELSE job' = [job EXCEPT ![run[r].job] = [Moved(run[r].job) EXCEPT !.results = CountResult(@)]] /\ Leaves(r)
RunMovesStage(r) ==
	/\ At(r, "write")
	/\ job' = [job EXCEPT ![run[r].job] = Moved(run[r].job)]
	/\ UNCHANGED <<calm, lease, tick>>
	/\ Leaves(r)

(* lease.done reads the lease, then unlinks the file, whoever's it is by now. *)
RunFinishes(r) ==
	/\ At(r, "finish")
	/\ UNCHANGED <<calm, tick, job>>
	/\ IF Mine(r) /\ ~On("lease-one-step") THEN UNCHANGED lease /\ Go(r, "release")
		ELSE lease' = (IF Mine(r) THEN [lease EXCEPT ![run[r].s] = NoLease] ELSE lease) /\ End(r, "over")
RunReleases(r) ==
	/\ At(r, "release")
	/\ lease' = [lease EXCEPT ![run[r].s] = NoLease]
	/\ UNCHANGED <<calm, tick, job>>
	/\ End(r, "over")

(* A claim that stopped between its two writes with the issue still at `ready` leaves a run-log line that nobody reads: the
next claim writes a newer one. *)
Stops(r, pc) ==
	/\ run[r].pc \in Live
	/\ job' = [j \in Jobs |-> IF run[r].job = j /\ At(r, "claiming") /\ job[j].stage = "ready" THEN Closed(j) ELSE job[j]]
	/\ UNCHANGED <<calm, lease, tick>>
	/\ End(r, pc)
RunDies(r) == May("die") /\ Stops(r, "over")
RunHangs(r) == May("hang") /\ Stops(r, "hung")

(* The job comes back for its next round: the review or the builder's work in between is not modelled. *)
JobReturns(j) ==
	/\ Returns /\ job[j].stage = "away" /\ job[j].round = 1
	/\ job' = [job EXCEPT ![j] = [Unclaimed EXCEPT !.round = 2]]
	/\ UNCHANGED <<calm, lease, tick, run>>

-----------------------------------------------------------------------------
(* Time. Ages stop just past their last limit, and every limit that is a whole number of units still allows each order of
events. `up`, the time since a run started, only serves the assumption (b). *)

Older(a) == Min(a + 1, Limit)
CountsUp(r) == At(r, "start") \/ (~Allowed("late") /\ run[r].pc \in Started)
Ages(j) == job[j].owner /= NoRun \/ (Kind = "review" /\ job[j].line)
AgesAre(leaseAge(_), up(_), idle(_), claimAge(_)) ==
	/\ lease' = [s \in Stations |-> IF lease[s].run = NoRun THEN NoLease ELSE [lease[s] EXCEPT !.age = leaseAge(@)]]
	/\ run' = [r \in Runs |-> [run[r] EXCEPT !.up = IF CountsUp(r) THEN up(@) ELSE @,
		!.idle = IF At(r, "background") THEN idle(@) ELSE @]]
	/\ job' = [j \in Jobs |-> IF Ages(j) THEN [job[j] EXCEPT !.age = claimAge(@)] ELSE job[j]]

TimePasses ==
	/\ Allowed("late") \/ \A r \in Runs : run[r].pc \in Started => run[r].up + 1 < Limit
	/\ calm => \A s \in Stations :   \* once calm, a live run stays below its limit again
		LET l == lease[s] IN l.started /\ run[l.run].pc \in Started => l.age + 1 < Limit
	/\ May("slow-wake") \/ \A r \in Runs : At(r, "background") => run[r].idle + 1 < Quiet
	/\ AgesAre(Older, Older, LAMBDA a : Min(a + 1, Quiet), Older)
	/\ <<lease, run, job>>' /= <<lease, run, job>>
	/\ UNCHANGED <<calm, tick>>

(* The PC sleeps and comes back: awake.beat finds more than 15 minutes between two ticks. A shorter sleep is time that passes.
A run that works does not use up its own time meanwhile. *)
PcSleeps ==
	/\ May("sleep")
	/\ IF On("return-resets-ages") THEN AgesAre(LAMBDA a : 0, LAMBDA a : 0, LAMBDA a : 0, LAMBDA a : 0)
		ELSE AgesAre(LAMBDA a : Limit, LAMBDA a : a, LAMBDA a : Quiet, LAMBDA a : Limit)
	/\ UNCHANGED <<calm, tick>>

-----------------------------------------------------------------------------

TickStep == \/ TickReleases \/ TickWritesLease \/ TickCreates \/ TickIsKilled
	\/ (\E s \in Stations : TickReadsLease(s) \/ ModelLimited(s) \/ TickAsks(s) \/ AnswerIsLost(s))
	\/ (\E j \in Jobs : Recovers(j) \/ SendsToJoin(j))
RunGoesOn(r) == \/ OrcaFires(r) \/ RunStarts(r) \/ RunMarksLease(r) \/ RunPicks(r) \/ RunEndsClaim(r) \/ OwnerAnswers(r)
	\/ CommandEnds(r) \/ RunIsRefused(r) \/ RunChecks(r) \/ RunMovesStage(r) \/ RunFinishes(r) \/ RunReleases(r)
RunStep(r) == RunGoesOn(r) \/ OrcaSkips(r) \/ RunAsks(r) \/ RunWaits(r) \/ RunDies(r) \/ RunHangs(r)

Next == TickStep \/ (\E r \in Runs : RunStep(r)) \/ (\E j \in Jobs : JobReturns(j)) \/ TimePasses \/ PcSleeps

Spec == Init /\ [][Next]_vars

(* For DeadIsPickedUp: from some moment on nothing more goes wrong, and then each part goes on. If Orca may never answer the
scheduler ("no-answer"), it only gets done what needs no answer: at the limit it does not ask. *)
BecomesCalm == ~calm /\ calm' = TRUE /\ UNCHANGED <<lease, tick, run, job>>
NoNeedToAsk(age) == ~Allowed("no-answer") \/ age >= Limit
TickGoesOn == \/ TickReleases \/ TickWritesLease \/ TickCreates
	\/ (\E s \in Stations : (NoNeedToAsk(lease[s].age) /\ TickReadsLease(s)) \/ TickAsks(s))
	\/ (\E j \in Jobs : (NoNeedToAsk(job[j].age) \/ ~On("recovery-asks-orca")) /\ Recovers(j))
FairSpec == Init /\ [][Next \/ BecomesCalm]_vars /\ WF_vars(BecomesCalm)
	/\ WF_vars(calm /\ TickGoesOn)
	/\ WF_vars(calm /\ TimePasses)
	/\ \A r \in Runs : WF_vars(calm /\ RunGoesOn(r))

(* Runs are alike, and so are jobs: TLC checks one of each such set of states. Not for DeadIsPickedUp, where it can miss errors. *)
Alike == Permutations(Runs) \cup Permutations(Jobs)

-----------------------------------------------------------------------------
(* The promises *)

OnJob(r, j) == run[r].pc \in Working /\ run[r].job = j

(* 1. A job gets one result per round. *)
OneResult == \A j \in Jobs : job[j].results <= 1

(* 2. Two runs never work on the same job at once. *)
OneWorker == \A j \in Jobs : Cardinality({r \in Runs : OnJob(r, j)}) <= 1

(* 3. A run that is alive never loses its job. *)
LiveKeepsJob == \A r \in Runs : run[r].pc \in Working =>
	IF Kind = "review" THEN Mine(r) ELSE job[run[r].job].owner = r

(* 4. A job nobody works on, above all because its run died or hangs, is taken by a run (or its result is there). *)
PickedUp(j) == job[j].stage = "away" \/ \E r \in Runs : OnJob(r, j)
DeadIsPickedUp == \A j \in Jobs : []<>PickedUp(j)

(* 5. No tick that begins after the pause starts a run. *)
PausedStartsNothing == tick.pc \in {"write", "create"} => ~tick.paused

(* 6. A run whose station (for a build: whose issue) another run holds at its check writes nothing. *)
Passes(r) == At(r, "work") /\ run'[r].pc = "write"
HeldByAnother(r) == (IF Kind = "review" THEN lease[run[r].s].run ELSE job[run[r].job].owner) \notin {NoRun, r}
NothingAfterLosing == [][\A r \in Runs : Passes(r) => ~HeldByAnother(r)]_vars

(* 7. No run writes a result for an earlier round. *)
NoOldResult == [][\A r \in Runs : Passes(r) => job[run[r].job].round = run[r].round]_vars

(* 8. The scheduler sends no job to be joined while a run works on it. *)
NoJobMovedUnderReview == [][\A j \in Jobs :
	job[j].stage = "ready" /\ job'[j].round > job[j].round => ~\E r \in Runs : OnJob(r, j)]_vars

(* Not a promise: it must fail, or a model where nothing ever finishes would pass the others. *)
NoJobEverFinishes == \A j \in Jobs : ~(job[j].stage = "away" /\ job[j].round = 2)
=============================================================================
