# How it works

Part of the [Plyline](../README.md) docs.

## The whole flow

Branch A renames `f` to `g` while branch B still calls `f`. The numbers in brackets are the [exit codes](commands.md#exit-codes) of `plyline wait`.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="flow-dark.svg">
    <img src="flow-light.svg" width="1000" alt="Without Plyline: branch A renames f to g, branch B still calls f, each passes on its own and both merge into main; main breaks, every agent builds on it, and nobody owns the fix. With Plyline: each agent checks who is doing what, registers its task with plyline start and works alone in its own worktree. plyline wait first looks at the changes: the agent writes a reason for risky ones, and a person approves lost tests. Then it takes the lock, merges the task with the latest plyline/beta and runs the checks there. B fails because f is gone, so plyline/beta doesn't move; B's agent fixes it in its worktree and runs plyline wait again, which looks at the changes again. A conflict goes the same way. A person reviews what plyline deliver lists and sends A and B on to main">
  </picture>
</p>

## What the agents share

Everything the agents share lives in refs on the remote, `plyline.remote`, or in the repo itself when that is `.`:

| Ref | What it holds |
|---|---|
| `refs/heads/<branch>` | The task's branch |
| `refs/plyline/work/<branch>` | The task's record: a commit whose message holds its title, scope, integration branch, status and reason. `wait` merges into the integration branch it names, and merges no branch without a record |
| `refs/plyline/lock/<base>` | The lock of an integration branch, held by the task merging into it |
| `refs/plyline/approved/<branch>` | A person's approval of the tests a task loses |

Refs under `refs/plyline/` don't show up in branch lists, and pushing them triggers no GitHub Actions workflow or GitLab pipeline; pushing a branch does.

Every change is one atomic push with a lease on each ref it touches, so it goes through only if none of those refs changed since they were read. Two agents starting the same branch name, two status updates at once, two waits taking a free lock: in each case one push wins and the other learns it lost. Reading is one listing of the remote and one fetch of everything that look needs; `plyline list` fetches every task at once, because one fetch per task takes a second or more each on a hosted remote. Fetches write no ref and no `FETCH_HEAD`, which every worktree of a clone shares.

## The lock

`plyline wait` takes the integration branch's lock before it merges. Taking it is a push that holds only if the lock is still free, or still the one just read when its holder is gone, so of several waits only one wins.

The holder renews the lock with a new commit every quarter of `plyline.turn`. Without renewals, a check that runs longer than the turn would let the next wait take over, and the two would keep taking the lock from each other. A holder counts as gone when its lock's commit hasn't changed for `plyline.turn` seconds on the waiting machine's own monotonic clock. Commit times aren't used, because clocks differ between machines.

A wait that loses the lock while checking, because its renewals didn't reach the remote in time, stops its checks and everything they started, and queues again. A wait stopped by Ctrl-C or a plain kill (SIGTERM) gives the lock back on its way out, so the next wait doesn't sit out the turn; one killed outright holds it until `plyline.turn` seconds pass without a renewal. A short outage doesn't cost a waiting agent its place: `wait` keeps trying for up to five minutes before it ends with 8. When the final push gets no answer, `wait` looks at the integration branch to learn whether the merge landed before it decides.

## The gate

Checks run in a worktree kept for each integration branch on the machine that runs `wait`, `<repo>-worktrees/_gate/<base>`. Before each merge it is reset to the integration branch and cleaned of untracked files, but not of files git ignores, so installed dependencies and build caches survive between merges. A gate worktree that belongs to another repo, left behind when a clone was deleted or moved and another took its place, is deleted and made again. The merge runs with an empty hooks folder, so none of the repo's git hooks run, such as commit-msg, pre-merge-commit or prepare-commit-msg: the merge message is Plyline's own, the checks are what test the merge, and the merge buttons of hosted remotes skip local hooks too. An OS file lock keeps two waits on one machine out of it at the same time, and the system lets that lock go however the process ends. Each check runs under a small guard process that holds the other end of a pipe from `wait`. The system closes that pipe however `wait` ends, even by a kill it can't catch, and the guard then stops the check and everything it started, so no check outlives its wait or runs on in the gate while the next merge is checked there. On Linux and macOS the check gets a process group of its own; on Windows the guard puts itself and the check in a job object the system ends along with the guard.

A wait stopped by Ctrl-C or SIGTERM lets the git command it is running remove its own lock files, such as `index.lock`, and kills it only if that takes more than a few seconds. On Windows terminating a process is a kill, so there git gets no chance to do that. After a kill or a crash of the machine, lock files can stay behind, and git can still be at work in the gate.

The next wait learns of this from `.git/plyline/git-<base>.lock`. `wait` makes that file before it runs git in the gate and removes it once the merge is made or turned out to conflict. The file stays when the wait was stopped before that, or when git failed, such as when only git was killed. Without the file, `wait` removes no lock it finds in the gate, since a `git gc` elsewhere in the clone may hold it. If such a lock makes git fail, that wait ends with 8 and the next one removes it.

Each git command in the gate, and whatever it starts, inherits an OS lock on the file, which `wait` lets go of for all of them when git failed. A wait that finds the file first gives them up to a minute to let go of that lock:

- Once they have, it removes the lock files in the gate worktree's own git directory, makes the worktree's index again, since a crash can leave that empty or garbled, and goes on.
- If they haven't and there are lock files, git may still be at work. `wait` ends with 8 and lists the files, to be deleted once no git runs in the gate.
- If they haven't and there are no lock files, what still runs is taken for a daemon that git or a `post-checkout` hook started. `wait` goes on with a new file, so the daemon delays one wait and none after it. Git's own file system monitor is such a daemon, so git in the gate runs without it.

On Windows processes don't inherit the lock. There `wait` tries for up to a minute to remove the lock files, and relies on Windows not deleting a file that a running git has open.

## Design choices

**Register the task before writing code.** The records are the work in progress. Their titles, scopes and statuses show who is doing what, so there is no separate board to keep up, and an agent can see that a feature is taken before it starts on it.

**No limit on tasks.** A person dispatches the agents and already decides how many run at once; Plyline blocking them again would only leave agents idle. More parallel work means a longer wait for the lock, more conflicts and a bigger version to review at once, and the person dispatching weighs those costs.

**Quiet tasks are marked, not dropped.** An agent can stop halfway and never drop its task. When neither its record nor its branch has changed for `plyline.stale`, `plyline list` marks it stalled, and the next agent that runs `plyline list` tells the person. Nothing removes it automatically: Plyline can't tell whether the agent is gone or waiting for a reply. To have another agent finish it, first make sure the old agent has stopped, or two agents will work in one worktree. Then hand the task over in that agent's conversation, and it carries on in the task's worktree.

**Checks run on the merge, one at a time.** Two branches can each pass and still break when combined, so each task is checked merged with the latest integration branch, and the branch moves to exactly the merge commit that was checked. Checking several merges at once would need a queue of speculative merges; one at a time keeps the state to a single lock.

**Most risky changes need a reason, and only lost tests need a person.** Nobody reviews the tasks one by one, and each task's checks run the tests and scripts it brings. Replayed on the past pull requests of three repos, stopping every such change for a person would have stopped 30 to 45 percent of them, nearly all fine, and approvals that frequent turn into a rubber stamp. So most go on record: the agent states its reason before the task merges, and the person reads it in `plyline deliver` next to the files. Only fewer tests or skipped tests, the plainest way to turn a task green, wait for a person. Where nobody is there to approve, `plyline.selfApprove` lets the agent's reason stand for the approval, and `plyline deliver` marks those merges `[self-approved]`; see [Letting agents approve lost tests](commands.md#letting-agents-approve-lost-tests).

**Digests cover the task's own changes.** A reason or an approval names a digest of the changes it covers. The digest leaves out what the task merged in from its integration branch, file headers and line numbers, so an update from the integration branch doesn't ask again, while any further change to those files does.

**A hook for agents that missed the rules.** An agent finds Plyline through the section in `AGENTS.md` or `CLAUDE.md`, and some never load it: a tool that reads neither file, or a subagent started without them. Tried in a clone without the section, agents edited files on `main` as in any repo, even with `plyline.check` set. The `pre-commit` hook `plyline init` installs stops such a commit and names `plyline rules`, whichever tool made it. It lives in `.git/hooks`, which git doesn't track, so it reaches no one else's clone, and it calls the installed `plyline`, so an upgrade changes what it does without touching the file.

**Delivery is left to the team.** Sending the integration branch on, to `main` or elsewhere, brings a person back to review it, and teams already have their own way of doing that. Plyline lists what goes, with what to read first at the top, and stays out of the rest.

**Nothing in the repo or its settings.** Plyline touches no rulesets, protected branches, CI or files in the repo. One person can use it for their own agents in a repo the rest of the team works on as before.

## Compared with a merge queue

A merge queue, such as GitHub's merge queue or GitLab's merge trains, runs after review: a person reviews each pull request first, and the queue tests the approved pull requests in order on the way into `main`. With several agents working at once, that still leaves one review per task unless you turn review off on `main`. Plyline runs before review: agents merge checked tasks into an integration branch on their own, and a person reviews the combined result once in `plyline deliver` before sending it on to `main`.

A merge queue also stops at checking whether a branch is green and ordering its merge. Plyline covers the rest of the agents' loop: `plyline start` and `plyline list` show who took which scope and flag stalled tasks, `plyline wait` ends with exit codes that tell an agent how to handle a failure or conflict, and risky changes need a written reason and lost tests wait for a person's approval by default, so an agent can't delete or skip tests to turn a check green.

GitHub's merge queue needs an organization repo with branch rules and CI, and GitLab's merge trains need Premium. Plyline needs only git and touches no repo settings, so one person can use it on a personal repo, without CI or even without a remote, while the rest of the team works as before.

A merge queue does things Plyline doesn't: it runs on the forge, enforces its rules on everyone and can test several queued merges at once in speculative batches. Plyline runs on the agent's machine, tests one merge at a time behind a single lock and relies on the agents following its rules. The two can work together: Plyline combines agents' tasks onto an integration branch, and your team's merge queue takes the pull request from that branch into `main`.

## Limits

- **One review means fewer rounds, not less code.** The combined diff is as long as the separate ones together. What you save is switching between branches, waiting, and checking again after they are combined. If you read every line, deliver more often to keep each version small, and start with the tasks `plyline deliver` lists first.
- **Plyline can't stop anyone who goes around it.** It runs on the agent's machine with the agent's credentials. An agent that pushes to the integration branch directly, merges by hand or changes the checks bypasses it, and the rules are all that ask it not to. `plyline deliver` marks commits that reached the branch without `plyline wait`, so they don't pass unseen. Teams that want hard enforcement on the remote can layer [server-side guardrails](server-guardrails.md) on top.
- **Checks run on the machine that runs `wait`, one merge at a time.** Agents on different machines share the lock through the remote, but each runs the checks in its own environment, so a check that depends on the machine can pass on one and fail on another. Merges into one integration branch happen one after another: each takes the checks' time plus about half a second on a local remote, three seconds on GitLab and six on GitHub. Long checks make the others wait, up to `plyline.timeout`. The checks run the code that every task brings, other agents' tasks included, on that machine, with the credentials of whoever runs `wait` there. To run the checks somewhere else, see [CI as a check](ci.md).
- **An agent writes its own reasons, and nothing but the rules stops it from approving its own task.** The reason is only as honest as the agent. An agent may relay an approval its person gave in the conversation, with the digest of the changes the person was shown, and the merge marks it relayed; that an approval came from the person at all rests on the agent following the rules. With `plyline.selfApprove` on, no person approves lost tests before the merge: they stop catching what later tasks break until someone reads `plyline deliver`.
- **Most weakened tests are only recorded.** Empty test bodies (such as `pass`, `...`, or empty `{}`) and tautological boolean assertions (such as `assert True` or `expect(true).toBe(true)`) wait for a person's approval—even with `plyline.selfApprove` on—so replacing a real test with an empty one no longer slips past. A task that deletes someone else's test and replaces it with a weak but non-empty one still needs only a reason; you see it in `plyline deliver`, with the names and the reason. An assertion such as `assertEqual(1 + 1, 2)` turned into `assertEqual(2, 2)` reads as an edited line, so it doesn't even go on record. Rows of a parametrized test aren't counted, only the test that holds them, and test files in languages Plyline doesn't read only go on record.
- **Test settings in files that hold other settings aren't checked by default.** `pyproject.toml`, `setup.cfg`, `tox.ini`, `package.json` and a `Makefile` can turn tests off too, but they also change with every dependency bump. Add the ones your tests read to `plyline.riskPath`; see [Settings](commands.md#settings).
- **Problems without tests go unnoticed.** When another agent breaks your feature, only a test catches it, so every feature ships with tests. With `plyline.check` set to `none`, nothing runs them at all: merges only go one at a time and stop on conflicts.
- **Numbered files such as database migrations collide.** Give such tasks to one agent at a time.
