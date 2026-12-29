# Who holds a job, and when a run counts as dead

A bot's run takes a job (an issue to build, a pull request to review), works on it and writes one result. Runs die, hang and
wait, and the PC sleeps. This page has the rules that decide whose job it is. A model of them in
[`tools/dev/model/Jobs.tla`](../../tools/dev/model/Jobs.tla) is checked in every order of events by TLC, on each run of
`tools/dev/verify.sh`. These are the rules to build towards (#251). Where the code differs today is listed on that issue.

There are two kinds of station. A **review** station (QA too) holds a job only through the station's lease. A **build** station
also claims the issue (`building`), and that claim outlives the lease until recovery takes it back.

## The rules

**Starting a run**

1. A paused scheduler starts nothing.
2. The scheduler writes the station's lease first, and then asks Orca for the run.
3. A run whose lease is not the station's current one ends at the start, before it takes a job (#167).

**When a run counts as dead**

4. A chat that works, or waits on a question, is alive (#151). One that ended its turn and stayed quiet for 45 minutes is over.
5. The time limit ends every lease, without asking Orca. It counts from the run's start, not from its dispatch.
6. After the PC was off, every age counts again from the return (#228).
7. Reading a lease and then writing or deleting it is one step for everyone: the scheduler, a run that starts and a run that ends.

**A builder's claim**

8. A claim writes its line in the run log first, and then moves the issue to `building`.
9. Recovery covers a sent-back pull request too, and looks each time, not only when the lane is full (#239).
10. Recovery leaves the claim of a chat that Orca calls live (#150), but only up to the time limit. After that it takes the job
    back, whatever Orca says, and also when Orca says nothing.

**Writing the result**

11. A review counts only for the commit that was read (#158).
12. A review run whose station another run holds writes nothing (#229).
13. A builder opens its pull request only while the claim is still its own.

**Sending a review's job to be joined**

14. The scheduler may move a pull request that conflicts with `main` out of the review queue, back to its builder. It never moves one that
    a review run picked and has not finished, up to the time limit. The free lease is not proof enough: a run can be alive without it. So
    the run writes a `picked` line first, and picking and moving hold one lock (#366).

## What they promise

Whatever goes wrong:
- The job of a dead or hanging run is picked up again.
- A run whose job another run holds writes nothing, and no run writes a result for an earlier round.
- A paused scheduler starts nothing.

As long as none of the three cases below happens:
- Two runs never work on the same job.
- A live run never loses its job.

Except in case (b), no job is sent to be joined while a run works on it.

A job gets one result per round, unless a run dies or loses its job in the seconds between its check and the new stage.

## What is given up

A dead run and a silent one can look the same, so the promises cannot all hold always. Three cases take a live run's job away:

- **(a) A chat that will wake up looks finished for longer than 45 minutes.** Nothing on the PC can tell it from a finished one.
- **(b) A live run passes its time limit.** The limit could ask Orca first, but a run that hangs still says it works, and
  would then hold its station for ever. A blocked station needs a person; work done twice does not. The same choice holds for
  recovery (rule 10).
- **(c) A model limit takes the lease of a run that wakes up later.** This one does not hurt a builder: with rule 10 its claim stays.

In all three cases a second run may do the same work, and rules 11 to 13 keep the loser from writing. This has a price: if every
run of a review station needs longer than the time limit, none of them ever writes a result. The limit must be longer than an honest run.

One result cannot be promised in full either, because the comment and the new stage are two calls to GitHub.

## Which rule is needed for what

Each rule has a setting in which it is left out and a promise breaks (`check.py`). Four things stand out:

- Rules 3, 5 and 7 protect a review station. A build station needs them only if recovery does not ask Orca (rule 10).
- Rule 2 is needed only with rule 3. Without it, a run that starts faster than its lease is written finds none and stops, and
  the station waits until the lease is given up.
- Rule 10 needs its limit. Without the limit, a hanging builder keeps its issue for ever.
- Rule 14 needs only rule 6 beside it. Past the limit a live run can lose its pull request; rule 11 and the check of the stage then
  keep that run from writing.

Two review stations that share one queue would take the same pull request, because a review has no claim of its own. That does not
matter today, with one station for each stage. It does as soon as a stage gets several runs at once (#231, #245).

## What the model assumes and leaves out

- **Size:** one station, two runs at a time and two jobs, each sent back once at most. A run that ended makes room for a new one, so
  there is no limit on how many follow each other.
- **Time:** ages count in whole units (1 to start, 1 quiet, 2 for the limit), and any number of steps fits in a unit. Orca skipping a
  run is noticed after 5 minutes in the code; the model uses the 15 minutes of a run that never started.
- **"Picked up again" assumes** that at some point nothing more goes wrong: Orca starts a run before the scheduler gives it up, the PC stays
  on longer than the limit, live runs stay below it, and runs stop dying. With (a), (b) and (c) allowed it is checked without a lost answer, a skipped run, a killed
  scheduler, sleep and a result cut in two, to keep it quick. Those are checked without (a), (b) and (c).
- **The pause** is only this: a tick that reads it does nothing. A tick that began before the pause may still start runs.
- **Recovery** goes by the claim's age alone. The code also counts the builder's commits, changed files and run-log lines as signs of life, so
  there a builder loses its issue only after 45 minutes without any of them.
- **A join** is one step: the job is back at once as its next round, and each job is joined once at most.
- **Left out:** the labels and stages of issues and pull requests, except "sent back"; GitHub refusing or being late; the limit on
  runs of the whole PC; the mouse lock; file errors on Windows (#212); `factory cleanup`; runs started by hand; stations that run
  a command without a model (ship, digest); several projects.
- **The model is not the code.** TLC checks the rules as the model has them. Nothing yet checks that the code follows them: the
  issues that change the code bring that test.
