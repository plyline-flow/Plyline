# Commands and settings

Part of the [Plyline](../README.md) docs.

## Commands

```bash
plyline init --check "npm test"                    # write this repo's settings into git config
plyline rules                                      # print the rules agents follow
plyline guide orca                                 # print how to work with a tool that starts the agents
plyline list                                       # who is doing what; stalled tasks; who is merging
plyline list <branch>                              # each update of that task's record, oldest first
plyline start feat/search "Redo search" "search"   # register the task, open its worktree
plyline status "writing tests"                     # in the worktree: update the task's status
plyline status --risk "1a2b3c4d why"               # in the worktree: the reason wait asked for
plyline wait                                       # in the worktree: merge once the checks pass
plyline wait --head 4f2c9ab                        # the same, but merge only this commit
plyline wait --for-approval                        # the same, but stay until a person approves lost tests
plyline drop                                       # in the worktree: give the task up
plyline approve feat/search                        # a person, at a terminal: approve lost tests
plyline approve feat/search --digest 3f2a9c1d      # an agent: record the approval its person gave in the conversation
plyline deliver                                    # what the integration branch brings, to send it on
plyline dashboard                                  # a person: watch all of this on one full-screen page
plyline stats                                      # where plyline wait spent its time in this clone
plyline stats --all                                # the same for every clone that shares its history
```

`status`, `wait` and `drop` work on the task whose worktree you run them in. On a branch that `plyline start` didn't register, `wait` ends with 8 when the branch has commits of its own, and `drop` ends with 1. Neither changes anything on the remote. `wait` ends with 0 and says the branch is already merged when the branch isn't on the remote and its last commit is already in a remote branch, since that is how a task looks once its record went away with the merge.

`plyline start <branch> <title> <scope>` registers the task and creates its branch from the integration branch, both in one push that goes through only if neither exists yet, so two agents can't take the same branch name. It refuses names under `plyline/`, which are kept for Plyline, and names git can't keep beside the integration branch: with `feat/big` as the integration branch, neither `feat` nor `feat/big/part` can be a task. It also refuses a title or scope with a line break, as `plyline status` does for its text and `--risk`, since each field of the task's record is one line. These end with 1. It opens the worktree at `<repo>-worktrees/<branch>`, next to the repo, with `/` in the branch name turned into `-`, and leaves your current directory alone. For a bare repo or a submodule, `<repo>` is its git directory, so the worktrees of `repos/a.git` go in `repos/a.git-worktrees`, and those of the submodule `lib` in `.git/modules/lib-worktrees`. `--base <branch>` merges this task into another integration branch than `plyline.base`; the task's record keeps it, so `wait` merges there from any clone or worktree of the branch. When the main checkout has the section `plyline init` writes into `AGENTS.md` or `CLAUDE.md` and the integration branch doesn't, `start` writes it into the new worktree too and says to commit it with the task, or leave it untracked when the task's scope leaves it out. After such a task merges, `wait` takes the untracked copy out again, as `drop` does, so `git worktree remove` goes through.

`plyline list` shows one line per task: its branch, its integration branch after the `->`, title, scope, status and how long nothing has changed. A task idle for longer than `plyline.stale` is marked `[stalled ...]`. Agents keep it fresh with `plyline status` or a push. A task being merged shows as `[merging]`. When a task shows as stalled, `list` ends with a line for agents: the task is still taken, and they tell you its branch, status and idle time instead of taking it over. With no task in progress, `list` prints `nothing in progress; tasks merge into <plyline.base>`.

A task's line gets one more field at the end when its last `plyline wait` left something to say:

| Field | When it shows |
|---|---|
| `waited 3m for the lock, behind feat/checkout` | Its `wait` runs and waits for the merge lock, which `feat/checkout` has. The end is left out when it isn't known who has the lock |
| `waited 3m for the lock, still taken by its own last wait` | An earlier `wait` of the same task was killed while it had the lock. The new one takes the lock over after `plyline.turn` |
| `lost the lock, behind feat/checkout` | Its `wait` had the lock and stopped renewing it for longer than `plyline.turn`, so another task took it. The `wait` goes back to waiting |
| `last wait failed 6m ago: check failed: make test; log: <path>` | Its last `wait` ended without merging. The log is there only when a check failed |
| `plyline wait was killed during the check, which began 6m ago` | Its last `wait` was killed before it could say why it ended. The time is when its check began |
| `plyline wait was killed while waiting for the lock, since 2s ago` | The same for a `wait` killed in the queue. The time is when it began to wait for the lock |
| `needs approval for 8m: removes more tests than it adds (removed 1, added 0)` | Its last `wait` ended for want of an approval, its `wait --for-approval` stays for one or was stopped while it did, or its agent reported `waiting: approval` after another failure. An approval or another `wait` clears it |

A new commit or another `wait` clears a failure. When the `wait` ended before it read the remote, for example because `--head` named another commit than the worktree is at, a new commit doesn't clear it and only another `wait` does.

`wait` keeps this in the clone's `.git`, so you see it only in the clone where that `wait` ran and in its worktrees. For a task from another clone or machine the line stays as it is. When another clone waits for the same task and fails too, this clone still shows the reason of its own `wait`.

`plyline list <branch>` shows the history of one task instead: its title, then one line per update of its record, oldest first, with the time and the fields that update changed. The first of them holds the scope, integration branch and status `start` wrote. Since `status` keeps each version of the record, you can follow from any machine what the task's agent reported and when. The history lasts as long as the task: once `wait` merges it or `drop` gives it up, its record is gone. A branch with no task registered ends with 1.

`plyline dashboard` shows the tasks, the merge lock and the agents on a full-screen page that keeps itself up to date. You can approve a task there; it changes nothing else. `--base` and `--into` pick other branches, `q` closes it. It needs an extra that a plain install leaves out: without it, the command prints how to install it and ends with 8. [The dashboard](dashboard.md) covers the keys, what the page shows and its limits.

When PyPI has a newer release of Plyline than the one installed, `list` and `start` also print one line to stderr with both versions and the upgrade commands, and ask agents to tell you once and leave the upgrade to you. A release candidate hears of releases too, but not of other candidates. Their stdout stays the same. They ask PyPI at most once a day and keep the answer in the user's cache folder (`$XDG_CACHE_HOME` or `~/.cache` on Linux and macOS, `%LOCALAPPDATA%` on Windows). A failed lookup is kept too, so an offline machine doesn't wait on every command. `plyline.updateCheck` set to `false` turns the lookup off.

`plyline drop` deletes the task's branch and record on the remote. It also takes the section `plyline start` wrote into the worktree's `AGENTS.md` or `CLAUDE.md` out again, when the task never committed it and the file still reads exactly as `start` left it; a file changed since, like any other uncommitted work, stays, and `git worktree remove` then refuses until you deal with it. Remove the worktree afterwards from outside it with `git worktree remove <worktree>`, then delete the local branch with `git branch -D <branch>` if it is still there. The worktree has it checked out, so `plyline drop` can't delete it. Until it is gone, `plyline start` refuses the name and says it is a local branch.

`plyline guide <tool>` prints how to set up and work with a tool that starts the agents: `orca`, `multica` or `gastown`. Each guide starts with the same setup of Plyline itself. Like `rules`, it works outside a git repo. With no tool or another one, it ends with 8 and names the three. [Ways to run your agents](dispatch.md) has the background.

`plyline init` writes `--base`, `--check` and `--remote` into `plyline.base`, `plyline.check` and `plyline.remote`, then prints every `plyline.*` setting. Without `--base`, it writes the default, `plyline/beta`, into `plyline.base` unless that is set already. `--check` replaces every check set before. When a `--check` can't run as written, such as one with `&&` outside quotes, an unclosed quote or nothing in it, `init` ends with 1, says why and writes nothing, not even the other settings; see [Checks](#checks). A command that isn't there yet is fine, since a later task may bring it. `--no-check` sets `plyline.check` to `none` instead, and can't go with `--check`; see [Merging without checks](#merging-without-checks). `--self-approve` sets `plyline.selfApprove` to true and `--no-self-approve` removes it; see [Letting agents approve lost tests](#letting-agents-approve-lost-tests). The first `plyline init` in a repo, while no `plyline.*` setting exists yet, also writes a section between `<!-- plyline:start -->` and `<!-- plyline:end -->` that points agents to `plyline rules`. It goes at the end of `AGENTS.md` and `CLAUDE.md` at the root of the repo, whichever exist, or into a new `AGENTS.md`, and skips a `CLAUDE.md` that imports `@AGENTS.md` when `AGENTS.md` exists. Without an `AGENTS.md`, the import leads nowhere, so the section goes into `CLAUDE.md`. Later runs only rewrite the section where it already is, so a deleted section stays deleted until you pass `--rules`. `init` commits nothing: the next `plyline start` carries the section to the integration branch, as [Tell your agents](setup.md#tell-your-agents) describes. The first run, and any with `--rules`, ends by pointing to `plyline guide`. `init` also looks the integration branch up on `plyline.remote` and, when it isn't there, warns with the command that creates it; when the remote can't be read, it says it couldn't check. The settings are written whether or not the branch is found. The first time it sets a check, it reminds you to land what the check needs in a task of its own first. In a repo with GitHub Actions workflows or a `.gitlab-ci.yml`, unless `plyline.remote` is `.`, every `init` asks agents to see whether each push starts CI and to tell you if so; see [Keep CI from running several times per task](ci.md#keep-ci-from-running-several-times-per-task).

The first `plyline init` also installs a `pre-commit` hook in the clone's `.git/hooks`, for agents that never read the section. The hook runs `plyline hook`, which stops a commit anywhere but the worktree `plyline start` made for the branch checked out there: on the integration branch, on `main`, on a branch made with `git switch -c`, in a worktree made by hand, or with no branch checked out. The commit ends with 1 and a message that points to `plyline rules`. It lets every commit through while `plyline.check` is unset, so a clone that turned Plyline off isn't stopped, and in a repo with no commits yet, whose first commit has to come before the integration branch can exist. It also lets the commit through, with a note, when `plyline` isn't on `PATH`, and when `plyline hook` ends with anything but 0 or 1, such as a `plyline` from before the hook that doesn't know the command: only a 1 stops the commit. To commit outside Plyline yourself, use `git commit --no-verify`. `init` leaves a `pre-commit` hook the repo already has alone, and writes nothing when `core.hooksPath` is set, as tools such as husky do; in both cases it prints the line to add to that hook instead. Like the section, a deleted hook stays deleted until you pass `--rules`, and every `init` brings a hook an older `plyline init` wrote up to date. The hook only meets an agent at a commit: one that edits files and never commits goes unnoticed.

## What wait does

1. Ends with 8 if tracked files in the worktree have changes that aren't committed, since only commits are merged. Untracked files are listed and left out of the merge.
2. Pushes what the worktree committed and didn't push yet.
3. Looks at what the task itself changes and asks for a reason or an approval when it needs one; see [Reasons and approvals](#reasons-and-approvals). With `--for-approval` it stays here until a person approves; see [Staying until a person approves](#staying-until-a-person-approves).
4. Waits for the integration branch's lock, looking every `plyline.every` seconds.
5. With the lock, merges the task with the latest integration branch without running the repo's git hooks, runs the checks on the merge, and pushes that merge commit to the integration branch. The same push deletes the lock, the task's branch, its record and its approval, and goes through only if none of them changed since they were read. If something did change, the task queues again.

The merge commit's message holds the task's title, scope, reason, approval and the checks that ran, which is where `plyline deliver` reads them.

### Merging only a reviewed commit

Without `--head`, `wait` merges whatever the task's branch holds when its turn comes, including commits made after someone reviewed it. `plyline wait --head <commit>` merges only the commit you name. Give the full id or at least its first 7 hex digits; names such as `HEAD` or a branch are refused. `wait` then ends with 8 and prints both commits when:

- the worktree's `HEAD` is another commit. This comes before `wait` pushes anything.
- the task's branch on the remote is at another commit, whether it moved there earlier, while `wait` was queued or while the checks ran. `wait` gives the lock back and merges nothing.

When only the integration branch moves, the task queues again as usual. A commit made in the worktree while `wait` runs is neither pushed nor merged. If the named commit merges all the same, `wait` ends with 0, names the commit left in the worktree and tells the agent to keep the worktree and tell you about it. Merging that commit takes a new task, since the record of this one is gone.

Once the commit has merged, the same command ends with 0 and says so, as long as the worktree is still at that commit. At another commit it ends with 8 as above.

When `wait --head` ends without merging, what the agent does next depends on whether that takes a new commit. After a flaky test, a reason or an approval, it runs the same command again; after a timeout it tells the person first. After a fix, a resolved conflict or any other new commit, it tests and pushes, tells the person who gave it the task the new commit, and stops until they release that one. When `wait` stopped because it found another commit, the agent tells the person both commits and stops.

### Staying until a person approves

Without `--for-approval`, `wait` ends with 10 when a person has to approve the task, and somebody has to run it again after they did. `plyline wait --for-approval` stays instead and merges the task once the approval is there, whether you gave it on the dashboard, at a terminal, or the agent recorded it with `--digest`. The 10 message tells the agent to show you the list first and then to run this in the background. A tool that wakes its agent when a background command ends, such as Claude Code, then brings the agent back once the task has merged. The option goes together with `--head`.

While it stays:

- It holds no lock, so other tasks merge as usual, and the time doesn't count towards `plyline.timeout`. Once you approve, it queues for the lock like any other `wait`.
- `plyline list` and `plyline dashboard` keep showing that the task needs an approval, also when the command was stopped or killed. After the approval, a stopped one has to be run again.
- It looks at the remote every `plyline.every` seconds, at least half a second apart, and keeps trying for as long as the remote is out of reach.
- It goes by what the task's branch holds now. When a new commit changes the tests again, an approval of the earlier changes doesn't count, and the command ends with 11 until the new changes have a reason. A commit that leaves nothing to approve merges without one, so an agent whose changes you turned down ends the command before it reworks them.
- It keeps the settings it started with, `plyline.check` among them; a change applies once the command is run again.
- It ends with 8 and says why when the task was dropped, even if another task has its name by then, or when its branch, record or worktree is gone. When another `wait` merged the task meanwhile, it ends with 0.

A missing reason ends it with 11 at once, as without the option.

### Exit codes

| Code | Meaning | What the agent does |
|---|---|---|
| 0 | Merged | Tells the person what to try, then removes the worktree. When the worktree holds a commit made too late for the merge, Plyline names it, and the agent keeps the worktree and tells the person about that commit too |
| 2 | A check failed on the merge. Plyline printed the check, the end of its output, the path of the full log and [what merged since the branch last had the integration branch](#newer-merges). When the check command wasn't found (exit status 127), or nothing has merged into the integration branch through `plyline wait` yet, it adds that the task bringing the check command may have to merge first | If the failure comes from its change or from a task merged earlier, fixes it, first merging the integration branch into its own for the latter, then pushes and waits again. If the failure looks unrelated to any change, such as a flaky test or one that depends on the machine, runs `plyline wait` once more unchanged; if it fails again, tells the person and shows the output, without changing other tasks' tests to get through |
| 4 | Timed out after `plyline.timeout` | Tells the person |
| 5 | The branch conflicts with the integration branch. Plyline printed the files that conflict and [the newer merges that touch them](#newer-merges) | Merges the integration branch into its own, resolves, tests, pushes and waits again |
| 8 | Plyline couldn't go on; the message says why, such as a branch that isn't a registered task, uncommitted changes, commits on the remote branch the worktree lacks, another commit than `--head` names, a push of the task's commits the remote refused (its reason follows), a merge that failed without a conflict (git's output follows), a shallow clone, a git older than 2.31, no check set, a check that can't run as written, or an integration branch the remote protects from pushes | Fixes what the message names, or tries once more and then tells the person. For a check that can't run as written, asks the person to correct it with `plyline init --check` and leaves the setting and its own code alone. When `--head` names another commit, tells the person both commits and stops |
| 10 | The task loses tests, adds markers that skip tests, or leaves hollow tests (empty test bodies or tautological boolean assertions), and no person approved that. While `plyline.selfApprove` is true, the reason asked for with 11 stands for lost tests and skip markers, but hollow tests still stop here for a person. With `--for-approval`, `wait` stays until a person approves instead | Undoes it, or asks the person to approve and runs `plyline wait --for-approval` in the background |
| 11 | The task changes risky files and its record has no reason for that | Undoes it, or writes the reason |

The other commands end with 0 when they did what they were asked, 1 when the request can't be done, such as a branch name already taken, a `--check` that `init` can't accept, no task registered for the branch or, for `start`, an integration branch that doesn't exist, and 8 when Plyline itself failed or can't reach the remote. `plyline wait` ends with what the agent does next for its exit code, with the branch, worktree and commands filled in, so `plyline rules` doesn't list the codes.

### Newer merges

When a check fails or the merge conflicts, `plyline wait` lists what merged into the integration branch since the task's branch last had it, so the agent knows where to look first:

```
Merged into plyline/beta since your branch last had it, with files your task changes too:
  4be1c02 Rename f to g (feat/rename): lib.py
Also merged into plyline/beta since your branch last had it:
  91d7a3e Add search (feat/search)
```

- Merges that change a file the task changes too come first, with those files. A conflict lists only the merges that touch the files that conflict, when there are any.
- Each list shows the five newest merges and how many more there are. A commit that came in without `plyline wait` is marked.
- The list shows where to look, not what caused the failure: a task can break another without touching the same file. When nothing merged since, a failed check says so.
- It is worked out from the commits, so agents write nothing for it.

## Reasons and approvals

Before it waits for the lock, `plyline wait` looks at what the task itself changes. An agent can turn its own task green by changing the tests or the files the checks run, so these changes go on record, and the plainest of them wait for a person.

- Changes to the risky paths, to repo files a check command names (such as `scripts/gate.sh` in `bash scripts/gate.sh`), and test files that lose lines need a reason. The agent writes it with `plyline status --risk "<digest> <reason>"`, where the digest covers exactly those changes; `wait` ends with 11 until it does. When the task also needs a person's approval (next point), the 11 message lists the tests and prints the approve commands, so the agent can write the reason and ask you in the same turn. A `-diff` or `binary` in `.gitattributes` doesn't exempt a test file: a text snapshot marked so needs a reason too when it loses lines, while files that are binary by their content, such as images, don't. Folders a command names, such as `tests` in `-s tests`, don't count. Files a script reads without the command naming them aren't found either: add them to `plyline.riskPath`.
- A task that removes more tests than it adds, adds a marker that skips tests or runs only some, or leaves hollow tests (empty test bodies such as `pass` / `...` / `{}`, or tautological boolean assertions such as `assert True` / `expect(true).toBe(true)`) needs a person's approval as well; `wait` ends with 10 until then, or with [`--for-approval`](#staying-until-a-person-approves) stays until you approve. `wait` lists the tests lost, markers added and hollow tests, and the agent passes them on to you. Next to the tests lost it lists the tests added in the same files, and says when a file adds as many as it removes, since those may be renames; the 11 message shows the same lists whenever the task loses tests. Approve in one of three ways:
  - Tell the agent in the conversation. It runs `plyline approve <branch> --digest <digest>` with the digest `wait` printed, which records your yes for exactly the changes you were shown: if the task changes them again, the digest no longer matches and nothing is recorded. The merge commit and `plyline deliver` mark such an approval `relayed by an agent`.
  - Open the task in `plyline dashboard`, read what it changes and press `a`, then `y`; see [Approving a task](dashboard.md#approving-a-task). It counts the same as approving at a terminal.
  - Run `plyline approve <branch>` at a terminal yourself: it lists the same changes and asks for a yes. Without `--digest` it refuses to run without a terminal and ends with 1.

  The rules tell agents to relay only an approval you gave in your own words, and never to approve on the dashboard. Like the other rules, nothing but the agent enforces that.
- The digests leave out what the task merges in from its integration branch, so neither a reason nor an approval has to be given again after that branch moves. A further change to those files needs both again.
- Reverts are checked like any other change.

Tests and hollow test checks cover Python, JavaScript and TypeScript, Go, Rust, Ruby, Java and Kotlin. Test files in other languages only need a reason when they lose lines.

### Letting agents approve lost tests

When nobody is there to approve, such as with agents that run for hours or from a board, a task that ends with 10 stays where it is until you come back, and so does every task that depends on it. `plyline init --self-approve` sets `plyline.selfApprove` to true, and the reason the agent writes for removed tests or skip markers then stands for your approval:

- `wait` no longer ends with 10 for removed tests or skip markers. A task that removes more tests than it adds, or adds a marker, still ends with 11 until its record has a reason with the digest of those changes. The message lists the tests and markers and tells the agent to say, for each removed test, which test replaces it or that none does, and for each marker why the test can't run.
- Hollow tests (empty test bodies or tautological boolean assertions) are **never** self-approved: `wait` still ends with 10 even with `plyline.selfApprove` on, so an unattended agent must replace them with real assertions or remove them rather than waving them through.
- The merge commit records the approval as `self-approved by the task's agent`. `plyline deliver` marks the merge `[self-approved]` and counts it in its first line, with the reason and the tests removed below it.
- An approval you gave anyway, at a terminal or through the agent, is recorded as yours.

`plyline init --no-self-approve` turns it off again. `wait` reads the setting when it runs, so a task whose reason was written while it was on needs your approval once it is off.

Nobody reads the reason before the task merges. Until you read it in `plyline deliver`, the tests that went no longer catch what later tasks break. Leave the setting off while you are there to answer: an approval in the conversation takes one line.

## Deliver

`plyline deliver` lists what the integration branch brings since it forked from the remote's default branch, one entry per commit on its first-parent line. The first line names the branch, the commit the list ends at, and how many tasks and other commits it holds. The second line shows how many files change from the start of the list to its end, and the lines added and removed, as in `38 files changed, +1391 -179`; `--since` and `--until` move those two points. Git counts no lines in binary files. The `check set here` lines under it show your `plyline.check` commands, or say that none is set or that it is `none`.

When any entry is marked, `deliver` first lists the marked ones, one line each with the commit, title and marks, in up to two groups:

1. Entries that didn't go through `plyline wait`, ran no check or other checks than yours, or lost tests with an approval, whether yours or the agent's own reason: `[without plyline wait]`, `[no check]`, `[checks differ]`, `[approved]` and `[self-approved]`.
2. Entries marked only `[risk]`, `[tests]` or both.

An entry shows once, in the first group it fits, and each group keeps the merge order. The full list follows, also in merge order, so you can pick a commit to stop at and pass it to `--until`. Each entry there shows its own files and lines changed:

- Each merge made by `plyline wait`, with its title, branch, scope, reason and approval. It is marked `[risk]` when it changes risky paths or files the checks name, and `[tests]` when test files lose lines or tests, or gain skip markers or hollow tests. A test file that is also a risky path, such as `tests/conftest.py`, can give it both. The files behind these marks follow. When it ran no check, it is marked `[no check]`, and the first line counts it. When the agent's reason stood for a person's approval of lost tests, it is marked `[self-approved]`, and the first line counts it too. When a person approved lost tests, skip markers or hollow tests, it is marked `[approved]`, also when an agent relayed the approval. When the checks it ran aren't the same commands in the same order as yours, it is marked `[checks differ]` and lists them. With no check set, every merge lists its checks and none is marked.
- Each commit that reached the branch without `plyline wait`, marked `[without plyline wait]`: no check vouches for it. Besides a direct push, that covers a commit with the subject of a plyline merge but without the two parents and the `check:` lines that `plyline wait` always writes.

| Option | Purpose |
|---|---|
| `--base <branch>` | List another integration branch than `plyline.base` |
| `--into <branch>` | Compare with this branch instead of the remote's default branch |
| `--since <commit>` | List what came after this commit instead |
| `--until <commit>` | End the list at this commit instead of the tip |

A target that shares no history with the integration branch has no fork point, so `deliver` ends with 8 and asks for `--since`. `--until` takes only a commit the list would show, on the integration branch's first-parent line; any other, such as a commit inside a task, ends with 8.

The worktrees of one clone share its git config. An agent that changes `plyline.check` there and doesn't change it back changes your checks too, so its merges match them, and the change shows only in the `check set here` lines.

Sending the branch on, such as opening a pull request into `main`, is up to your team's own process. The rules tell agents never to merge it themselves, and `deliver` ends with a line on stderr that tells them to pass the whole list on, naming the marks it shows. Its stdout holds only the list, so a pull request body made from it doesn't get that line.

## Where the time goes

When a check ran, `plyline wait` prints how long it waited for the lock and how long it checked, above the next steps. `plyline stats` adds up the waits of the last 14 days, or of as many as `--days` says:

```
plyline wait in this clone, the last 14 days: 52 runs

              median   longest      total
lock wait       0:20     18:40    1:52:10
check           9:50     14:10    8:03:25
approval        3:05   1:12:00    2:20:41

Results: merged 41, check failed 8, conflict 2, timed out 1
Failed checks took 1:16:20 of the 8:03:25 spent checking
Checks that began while another task waited: 6 of 49 (12%)
```

- Long checks and a short lock wait mean the checks themselves are slow.
- Much time in failed checks points to flaky tests, or to failures a quick check listed first in `plyline.check` could find sooner.
- Many checks that began while another task waited mean tasks queue up behind each other.
- `lock wait` covers only waits that got as far as a check or timed out, and includes the seconds it takes to read the remote. `check` includes the merge before the checks and the push after them. Times come from the machine's clock, so they include the time it slept.

`plyline stats --json` prints the waits themselves, one line of JSON each, oldest first, for a script or a database that feeds your own charts:

```json
{"v": 1, "id": "5f0c2e...", "branch": "feat/search", "base": "plyline/beta", "head": "4f2c9ab...", "start": "2026-12-30T09:10:00.000Z", "end": "2026-12-30T09:25:20.000Z", "code": 0, "merged": "91d7a3e...", "phases": [{"phase": "waiting", "start": "2026-12-30T09:10:00.000Z", "end": "2026-12-30T09:15:10.000Z"}, {"phase": "checking", "start": "2026-12-30T09:15:10.000Z", "end": "2026-12-30T09:25:20.000Z"}]}
```

| Field | Meaning |
|---|---|
| `v` | The format, now 1. It goes up when a field changes its meaning or goes away; new fields can come without that |
| `id` | Different for each `wait`, so importing the same line twice can be told |
| `branch`, `base`, `head` | The task's branch, its integration branch and its commit on the remote. The last two are `null` when `wait` ended before it read them |
| `start`, `end` | When the `wait` began and ended, in UTC |
| `code` | Its [exit code](#exit-codes); 130 for Ctrl-C and 143 when it was asked to end |
| `merged` | The merge commit this `wait` made. `null` with code 0 means another `wait` had merged the task before |
| `phases` | When it was `waiting` for the lock, `checking`, or in `approval`, waiting for a person. A phase comes up again when the task had to queue again |

The lines are in `.git/plyline/history.jsonl`, which a tool that follows files can also read directly: lines are only ever added. At 1 MB the file is renamed to `history.1.jsonl`, in place of the one before it. All worktrees of a clone share it, and it stays on the machine unless you [share it](#sharing-the-history). It holds branch names, so mind where you copy it. To clear it, delete both files.

It covers only waits that ended on this machine in this clone. One that was killed with `kill -9` or by a power cut leaves no line, and a `wait` that can't write its line merges all the same.

### Sharing the history

Agents on several machines each leave their history in their own clone. To see them together, turn sharing on in each clone:

```bash
plyline init --share-history
plyline stats --all            # from any clone, whether it shares its own or not
plyline stats --all --json     # each wait once, with the id of its clone as "clone"
```

- After each `wait`, the clone sends a copy of its two history files to a ref of its own, `refs/plyline/history/<clone>`. `<clone>` is a random id, not the machine's name. The commit does carry the name and email git has for you, like the ones Plyline makes for tasks.
- This comes after the merge and in a push of its own. When it fails, `wait` says so and ends with the same exit code as without it, and the next `wait` sends everything that is missing. A `wait` that Ctrl-C or a signal ends sends nothing itself.
- It takes one more look at the remote and one more push, so a `wait` ends a little later.
- Everyone who can read the repo can read the history: on a public repo, that is everyone.
- For charts, run `plyline stats --all --json` on a schedule in one clone and import the lines into a database by their `id`.
- With `plyline.remote` set to `.` there is nowhere to send it, and one clone has it all anyway.

`plyline init --no-share-history` stops it and leaves the ref as it is. `git ls-remote origin 'refs/plyline/history/*'` lists the refs, and `git push origin --delete refs/plyline/history/<clone>` removes one. The id of a clone is in its `.git/plyline/history.shared`.

## Undoing a task

Each task lands on the integration branch as one merge commit, the sha `plyline deliver` prints for it, so one revert takes the whole task back out. Make the revert a task of its own, so it reaches the integration branch through the checks like any other change:

```bash
plyline start revert-search "Revert: Redo search" "undo feat/search"
cd ../<repo>-worktrees/revert-search
git revert -m 1 <merge commit>    # -m 1 keeps the integration branch's side of the merge
git push
plyline wait
```

The revert is checked like any other change. Reverting a task that added tests takes those lines out of test files again, and reverting one that changed risky paths or files a check names changes them back, so `wait` ends with 11 until the revert has a reason on record. Name the merge being reverted in it, such as `revert of <merge commit>, feat/search`. A revert that removes more tests than it adds then ends with 10, and the approval comes from the person who asked for the undo.

Git counts the commits of a reverted merge as merged, so merging the same branch again would bring nothing back. Plyline deletes a task's branch when it merges and later changes come as new tasks, so this rarely comes up. To bring reverted work back, revert the revert.

### Bringing in a fix made on main

A fix made directly on `main`, or on whatever branch the integration branch is delivered to, comes back into the integration branch as a task of its own too:

```bash
plyline start sync-main "Bring in main's fix" "main's <sha>"
cd ../<repo>-worktrees/sync-main
git fetch origin
git merge --no-edit origin/main    # main when plyline.remote is .
git push
plyline wait
```

`wait` looks at everything the task brings since it forked from the integration branch, so the changes from `main` count as the task's own. If they remove lines from test files or touch risky paths, `wait` ends with 11, and the reason says the task brings in `main`'s `<sha>`. If they lose tests, it also ends with 10 until a person approves. Don't push the merge to the integration branch directly: it would skip the checks.

## Settings

Settings live in git config, so they stay out of the repo's files. Set a value for every repo with `git config --global`.

| Setting | Default | Purpose |
|---|---|---|
| `plyline.base` | `plyline/beta` | The integration branch `start` uses; `--base` overrides it for one task |
| `plyline.check` | none | Commands the merge must pass, run in order at the root of the merge; set one or more, or `none` to merge without checks (`plyline init --no-check`). `wait` ends with 8 while none is set or one can't run as written |
| `plyline.riskPath` | `.github/` and `.gitlab-ci.yml` at the root, and test runner configs (`conftest.py`, `pytest.ini`, `jest.config.*`, `vitest.config.*`) at any depth | Git pathspecs whose changes need a reason; setting any replaces the defaults |
| `plyline.selfApprove` | `false` | `true` lets the reason an agent writes for lost tests or skip markers stand for a person's approval; set it with `plyline init --self-approve`, see [Letting agents approve lost tests](#letting-agents-approve-lost-tests) |
| `plyline.updateCheck` | `true` | `false` stops `list` and `start` from looking on PyPI for a newer Plyline, for when you pin a version |
| `plyline.shareHistory` | `false` | `true` sends this clone's history of waits to the remote after each `wait`; set it with `plyline init --share-history`, see [Sharing the history](#sharing-the-history) |
| `plyline.remote` | `origin` | Where the refs live; `.` keeps everything in this repo, for agents in worktrees of one clone |
| `plyline.turn` | `60` | Seconds a lock may go unrenewed before its holder counts as gone |
| `plyline.every` | `10` | Seconds between looks at a lock someone else holds, for an approval, and between those of `plyline dashboard` at the remote |
| `plyline.stale` | `2h` | Idle time after which `list` and `dashboard` mark a task stalled |
| `plyline.timeout` | `90m` | How long `wait` waits at most, without the time `--for-approval` stays for an approval |

Durations take `s`, `m` or `h`; a bare number is seconds.

Files such as `pyproject.toml`, `package.json` or a `Makefile` can turn tests off too, but they also change with every dependency bump, so they aren't risky paths by default. Add the ones your tests read with `git config --add plyline.riskPath <path>`; since that replaces the defaults, add those you want to keep as well.

## Checks

Checks get these environment variables:

| Variable | Value |
|---|---|
| `PLYLINE_BASE` | The integration branch |
| `PLYLINE_BRANCH` | The task's branch |
| `PLYLINE_BASE_SHA` | The integration branch's commit the task was merged with |
| `PLYLINE_HEAD_SHA` | The task's commit |
| `PLYLINE_ROOT` | The agent's worktree |

They run in a worktree kept for each integration branch, `<repo>-worktrees/_gate/<base>`, where files git ignores survive between merges, so installed dependencies and build caches are reused. That includes ignored files left by a task whose checks failed and that didn't merge, so a check that needs a clean state cleans what it needs first, for example with `git clean -fdX <path>`. The lock is held while they run, so write checks that install dependencies only when they changed. Each check's output goes to a log under the repo's `.git/plyline/logs/`.

Each check command runs without a shell. It is split into arguments at spaces, keeping what double quotes hold together, and on Linux and macOS also single quotes and backslashes, as a shell would; `$VAR` and `%VAR%` stay as written. A check with `&&`, `||`, `|`, `;`, `<` or `>` outside quotes is refused, since passing them to the program as arguments could let a check pass without running all its steps. So is a check with an unclosed quote or nothing in it. `plyline init` ends with 1 and writes nothing when given such a check. If one is already in `plyline.check`, `plyline wait` ends with 8 before it pushes or queues, and the person corrects it with `plyline init --check`, repeated for each check to keep. Give each step its own `--check`, which run in order, or keep a multi-step check in a script in the repo, such as `bash scripts/check.sh`. On Windows, a program that is a `.cmd` or `.bat` file, such as `npm`, still runs through `cmd.exe`, which acts on `&`, `|`, `<`, `>`, `^`, `%` and `"` even inside quotes, so a check whose arguments to that program hold one of them is refused the same way; put such a step in a script.

For Python, keep a venv in the gate worktree, which survives because `.venv` is ignored. `uv pip install` does almost nothing when the requirements are already met (`scripts/check.sh`):

```bash
#!/usr/bin/env bash
set -euo pipefail
[ -x .venv/bin/python ] || uv venv -q
uv pip install -q -p .venv -r requirements.txt
.venv/bin/python -m pytest -q
```

For Node, keep a copy of the lockfile in `node_modules`, and run `npm ci` only when the lockfile differs from it (`scripts/check.sh`):

```bash
#!/usr/bin/env bash
set -euo pipefail
if ! cmp -s package-lock.json node_modules/.plyline-lock; then
  npm ci
  cp package-lock.json node_modules/.plyline-lock
fi
npm test
```

Then point `plyline init` at the script:

```bash
plyline init --check "bash scripts/check.sh"
```

The script is then a file the check names, so a task that changes it needs a reason, see [Reasons and approvals](#reasons-and-approvals). Files the script reads without the command naming them (such as `requirements.txt` or `package-lock.json`) don't count, so a dependency bump doesn't require one unless you add them to `plyline.riskPath`.

With `plyline.remote` set to `.`, git won't move a branch that a worktree has checked out, so keep the integration branch checked out nowhere.

### Merging without checks

A new repo may have no tests yet. `plyline init --no-check` sets `plyline.check` to `none`, so `plyline wait` merges tasks one at a time without running anything. It still stops a task that conflicts with the integration branch, and still asks for a reason or an approval as for any merge. Each such merge prints a warning and records `check: none`, and `plyline deliver` marks it `[no check]`, so nobody takes it for a tested one. Nothing stops two tasks that break each other from both merging. Once the repo has tests, set them with `plyline init --check "<command>"`, which replaces `none`.

`none` means no check only while it is the only value of `plyline.check`: next to other checks, `plyline wait` ends with 8 and asks for one or the other. A file named `none` in the repo isn't taken for a file the checks name.
