# The dashboard

Part of the [Plyline](../README.md) docs.

`plyline dashboard` shows every task in a repo on one full-screen page in the terminal and keeps it up to date: what waits for you, which task is being checked, what each agent does, and what is done but not in `main` yet.

<img src="dashboard.png" width="840" alt="The dashboard's main page in a terminal, with three boxes from top to bottom. Quest log, In progress: five tasks, each with its stage in color, its title, agent and the time elapsed, and below that five small squares that show how far it is, and a note. The one at the top is selected and marked with a gold exclamation mark: it removes 2 tests and waits for approval. Merge, Done: one task in purple is being checked and one waits behind it, then four merged tasks in light gray, not in main yet. Combat log, Events: what happened, newest first.">

## Open it

It needs [Textual](https://textual.textualize.io/), which a plain `plyline` install leaves out. [Installing the dashboard](setup.md#installing-the-dashboard) has the commands. Then run this in the repo or in any of its worktrees:

```bash
plyline dashboard
```

`q` closes it. You can leave it open in a split of your terminal while the agents work.

| Option | Purpose |
|---|---|
| `--base <branch>` | The integration branch to show in Merge, instead of `plyline.base` and those the tasks merge into; repeat it for more. All tasks in progress and all locks someone holds show either way. Without `--base`, a branch the dashboard has shown stays until its merges are delivered. If its last task merged before you opened the dashboard, it doesn't show, so name it with `--base` |
| `--into <branch>` | The branch the work is delivered to, instead of the remote's default branch, or of the branch your main checkout is on when `plyline.remote` is `.` |

It ends with 0 when you close it. It ends with 8 when Textual isn't installed, and prints how to install it, and also when it isn't run in a terminal, such as from a script or with its output in a pipe. For the tasks as text, use `plyline list`.

## Keys

| Key | What it does |
|---|---|
| Up and Down, or `k` and `j` | Select a row; on a detail page, scroll |
| Page Up and Page Down | The same, half a window at a time; while `e` lists all events, scroll those |
| Enter | Open the selected row's details |
| Esc | Go back to the main page |
| `a`, then `y` | On the page of a task that waits for your approval, approve it; Esc or `n` instead of `y` cancels |
| `d` | List all done tasks, or only as many as there is room for |
| `e` | List all events, or only the important ones again |
| `m` | Stop everything that moves, or let it move again. It moves again the next time you open the dashboard |
| `q` or Ctrl-C | Close the dashboard, once an approval you just gave is recorded |

The mouse works too: a click selects a row, a second click opens it, and the wheel moves like Up and Down, or scrolls the events when it is over a list of them that has more.

## The main page

The first line names the integration branch and where it is delivered to, the repo, how many agents run, and how long ago the remote was read. When the remote can't be read, a line starting with `!` says why and since when, and the page keeps showing what it last knew.

The page has three boxes, dressed up as a quest log:

- Quest log, In progress lists the tasks, apart from the one that is being checked. Those that need you are pinned to the top, and the title counts them, as in `! 1 needs you`. A gold `!` marks a task that waits for your approval. A gold `?` marks an integration branch on which every task has merged, so that it is ready for you to try and deliver: it shows as `? QUEST COMPLETE  8 tasks merged` until it is delivered or a new task starts on it. The next step stands with each: press Enter to read and approve a task, and ask your agent in the conversation to deliver. When the task's record can't be read, it has no page to open, so you approve it in the conversation too.
- Merge, Done begins with the task that is being checked, in purple, as in `[Login page]  checking for 3m of ~4m; 1 task waiting behind it`. A task moves here from In progress when it gets the merge lock. If it merges, it stays here and turns light gray. If its check fails, it goes back to In progress as `failed`. Tasks that wait for the lock stay in In progress. With more than one integration branch there is a line for each that is in use, starting with its name. `may be gone` means that the task has stopped renewing the lock for longer than `plyline.turn`. When a task without a record in this repo has the lock, its line shows the name of its branch, and you can't select it. A lock the dashboard can't read shows as `taken, but can't read by whom`. Below these lines are the tasks that have merged into the integration branch and aren't in the branch it is delivered to yet. They leave the list once they are delivered. A dropped task doesn't show here. From the second merge in a row on, the title counts them, as in `x2 COMBO`.
- Combat log, Events lists what happened, newest first: merges, failed tasks, tasks that need your approval, stalled tasks, and agents that were stopped or cut off. `e` adds the rest, such as agents that started or finished and who got the merge lock, and gives the box most of the window. Its lower edge counts those that don't fit, as in `12 older`. A merge reads `[Login page] merged`. When an agent waits several times for the approval of the same changes, only the first time is listed. `*` at the start of a line marks what is new since you last pressed a key or clicked. Events that only `e` shows don't count as new in the title until you list them.

A task takes two lines where there is room for all of them that way. The first has its stage, title, agent and the time since its first agent started. The second has five small squares for how far the task is, and a note on what it is doing or what went wrong, which goes on below where there is room. The squares stand for coding, review, queued, checking and merged. The one the task is at has the color of its stage, and those it is past are light gray. A square is dark when the task has yet to get there, when no review was seen, and when the dashboard can't tell. An approval waits at the third square, and a failure marks the one it happened at.

With `NO_COLOR` set, the squares are `■` for a step the task is past, `◆` for the one it is at and `·` for the others. A terminal that doesn't use UTF-8 gets `#`, `>` and `-`, with or without colors. On Windows outside Windows Terminal, the squares are a smaller `▪`, and with `NO_COLOR` also `#`, `>` and `-`. The old console draws the larger signs two columns wide with an East Asian font, which would push the text out of line.

While a check runs, its line in Merge says how long checks usually take, as in `checking for 40s of ~1m`. That is the median of the last five merges this clone pushed to the integration branch. Without one, the line has only the time so far.

In a lower window each task takes one line without the squares, and the line at the bottom of the box repeats the selected row's note with its branch. Agents that belong to no task here, such as one that explores the code, follow under `Other agents`.

While the dashboard is open, it points out what is new:

- When a task comes to need your approval, the terminal bell rings and its row lights up gold, then fades over 2 seconds.
- When a task gets further, its first line lights up in the color of the new stage and fades within a second: white for `review`, blue for `queued`. When it moves to Merge to be checked, a purple light runs down the page from where it stood, and its line lights up purple as the light arrives. So a task you approved lights up as it goes on. If it skipped a stage, only the last one lights up. Going back to an earlier stage doesn't light up.
- When a check fails, a branch conflicts or a wait times out, the task's first line in In progress lights up red and fades within a second. So does that of a task whose check was killed. If the task stood in Merge, a red light runs back up to that line first. The light takes about half a second. A key, a click or a new window size ends it early, and without room for both lines on the screen there is none.
- When a task merges, its line in Merge lights up green and fades to light gray within a second.
- When `QUEST COMPLETE` appears, the bell rings, its line lights up gold, and three fireworks go off all over the page for 3 seconds. They show only where the page is empty and never cover any text.

However much comes up in one update, the bell rings once. What was already there when you opened the dashboard neither rings nor lights up.

Two things keep moving as long as they last. The name of a task that is being checked slowly gets darker and brighter. So do the `!`, the stage and the square of a task that waits for your approval. On a task's own page, a light runs along the arrows to the step it is at while it is in `review`, `queued` or `checking`.

`m` turns all of that off, and the colors and the bell stay. With `NO_COLOR` set the bell still rings and nothing moves or lights up. Whether you hear the bell is up to your terminal's settings.

The combo counts the merges since you opened the dashboard, on all integration branches together. A failed check, a conflict or a timeout ends it, and the next merge starts a new one. Waiting for an approval or a reason, dropping a task or stopping a wait doesn't end it. When another task fails while a check runs, the merge of that check can go uncounted, since git has only the time its check began.

### Stages

Tasks are listed in this order, so the ones to look at come first. The one in `checking` stands in Merge, and the others are in In progress. The name of the stage has its color.

From `coding` to `checking`, the colors follow the rarity colors of items in games and get rarer the closer a task is to its merge. A merged task is light gray, as there is nothing left to do about it. Gold and red stand apart from them. Gold is only for what needs you.

| Stage | Color |
|---|---|
| `coding` | Gray |
| `review` | White |
| `queued` | Blue |
| `checking` | Purple, on the title of the task |
| Done | Light gray, on the title of the task |
| `idle` | A darker gray |
| `approval` | Gold |
| `failed`, `stalled` | Red |

| Stage | Meaning |
|---|---|
| `approval` | Waits for you to approve lost tests, skip markers or hollow tests; see [Reasons and approvals](commands.md#reasons-and-approvals). It stays here while a `plyline wait --for-approval` runs, which doesn't wait for the merge lock until you approved |
| `failed` | Its last `plyline wait` ended without merging, for example because a check failed, the branch conflicts or the task needs a reason. The note says which. A new commit or another `plyline wait` clears it, with [two exceptions](commands.md#commands) |
| `stalled` | No commit, status or agent action for longer than `plyline.stale`, 2 hours by default |
| `checking` | Has the merge lock, and its checks run |
| `queued` | Its `plyline wait` waits for the merge lock |
| `review` | An agent at work on it has a word such as "review" or "audit" in its description |
| `coding` | An agent is at work on it, and none of those at work reviews |
| `idle` | No agent is known to be at work, and it hasn't been quiet long enough to count as stalled |

## A task's details

<img src="dashboard-task.png" width="840" alt="The page about one task, whose check failed. At the top are its title, the stage failed on a red block, its branch, agent and the time elapsed. Boxes show its steps: code is active, review and lock are done, check failed and plyline/beta is pending. Below them are the reason, the path of the log, the branch, base, commit, status and scope, then its two agents, a reviewer that finished and an implementer that is running, and the task's events.">

Enter opens a page about the selected task. It begins with the title, the stage, the branch, the agent and the time since the first agent started. Below that are its steps on the way to the integration branch, the reason and the log's path when a check failed, its agents and its events. The steps are code, review, lock, check and the integration branch. A step that is done has its stage's color, the one the task is at has it in bold, and those still to come are dark. Besides `done`, `active`, `failed` and `pending`, a step can say:

- `not seen`: the task is past it and nothing shows that it happened, such as a review no agent did.
- `skipped`: the task merged [without checks](commands.md#merging-without-checks).
- `unknown`: the dashboard can't tell.

An agent is `running`, `finished`, `stopped` when you or its session stopped it, `cut off` when its session ended before it was done, or `unknown`. A stopped agent shows as `running` again once a message wakes it up.

## Approving a task

The page of a task that waits for your approval begins with what you would allow. It has the same lists as [`plyline approve`](commands.md#reasons-and-approvals): how many tests are lost, the agent's reason, the tests removed, the markers added and the hollow tests. Below them is the whole change to the test files, however long, as `git diff` shows it. The names of the removed tests are red. The task's steps, agents and events follow after that, so the five squares from the main page stand near the top to show how far the task is.

Once all of it is there, the last line offers `a approve`. Press `a`, and the dashboard asks whether to approve these changes for this branch. `y` approves, Esc or `n` cancels, and nothing is written before `y`. If you haven't scrolled to the end of the changes, the question says how many lines you haven't seen. On the main page and on any other task's page, `a` does nothing.

A key counts only for what was on the screen when you pressed it. An `a` typed before the changes showed does nothing, nor does a `y` typed before the question did, or before it showed again in a window of another size. To tell, the dashboard asks the terminal for a reply behind each such page. A terminal that never replies gets a second to show the page instead. On a connection that takes longer than that, such a terminal can still pass on an `a` or a `y` pressed before the page showed. Text you paste never approves anything, except for a single `y` pasted into a console that hands over pasted text as if it were typed, such as older ones on Windows.

After `y`, the dashboard reads the task once more. If the commit, the reason, the tests or the diff is no longer what you read, it approves nothing, shows the new content from the top and asks you to read it again. Otherwise it records the approval in `refs/plyline/approved/<branch>` as your own, like `plyline approve` at a terminal. It never overwrites an approval somebody else recorded meanwhile.

The task then leaves the approval stage. If its agent runs `plyline wait --for-approval`, the task goes on by itself. If not, its note says `approved, plyline wait has to run again`, and you ask the agent to do that.

When something goes wrong, such as a remote that can't be reached, a task that was dropped or one that somebody else approved first, the page says so. When a push gets no answer within 30 seconds, the dashboard looks at the remote to find out whether the approval got there. If you press `q` while an approval is being recorded, it closes once that is through and prints how it went.

The diff can hold anything an agent wrote. Characters that a terminal would act on or not show, such as escape sequences, a carriage return or marks that turn the reading direction, appear as `<ESC>`, `<CR>` or `<U+202E>` on red. A tab becomes spaces. A line that is too long goes on below, after `|`.

## Window size

Every page fills the window and follows it while you drag it to another size. The selected row and what stands at the top of a page you scrolled stay where they are, as far as the new size has room for them, and are back once the window is as large as before. The question whether to approve stays too. In a window that is too small to show it, `y` does nothing.

- From 173 columns on, Events has a column of its own on the right. In a narrower window it is below the other boxes.
- The tasks get the height first: one line each, then two. Notes that take more than one line come next, those of tasks that need you first. After them come up to five events, and Merge gets what is left. The task that is being checked comes first there, before tasks that don't need you. Where its box doesn't fit, it takes one line that starts with `Merge`, and `+1 more` counts any others. A lock that may be left behind or can't be read goes before them there, as you can still select a task to see it. Below it are at least three done tasks, or none. With none, the title still counts them, and where there is a line left it reads like `+9 more   d shows them`. When nothing is being checked and no done tasks fit, Merge takes one line. When there is no room for Events, the first line of the page counts what you haven't seen, as in `3 new`. In progress scrolls when its tasks don't fit, and what needs you stays at the top.
- With `e` the events come before everything but what needs you, its next step, the line about a running check and one task. The keys at the bottom leave out `m` where the others need the room, `e` where that leaves fewer than three events, and `d` where Merge has no room to list them all.
- The smallest size is 60 columns by 14 lines. In a smaller window the dashboard only says so.

## What it reads

The dashboard writes only the approvals you give. It doesn't change any other ref, the settings, worktrees or Claude Code's records. Like `plyline list`, it does fetch the git objects it needs into the repo's `.git`.

To show the agents, it reads the records Claude Code keeps on your machine, in `~/.claude` or the folder `CLAUDE_CONFIG_DIR` names: which sessions run, and what their subagents did last. It sends none of that anywhere. Its only network traffic is git reading your remote and pushing the approvals you give.

It looks at your machine every 2 seconds and at the remote every `plyline.every` seconds, 10 by default. With `plyline.remote` set to `.`, it looks at both every 2 seconds.

## Limits

- It shows only Claude Code's subagents. A task that a main Claude Code session or another tool such as Codex works on shows without an agent, so it reads `idle` while the agent codes. Its commits, status and merges show as usual.
- What a `plyline wait` is doing, and how it ended, shows only when it ran in this clone or one of its worktrees, with a Plyline version that has the dashboard. For a task from another clone or machine you see who has the merge lock, but not who waits for it or why a check failed, and its failures don't end a combo. A task whose agent reports `waiting: approval`, as `plyline wait` tells it to, shows as `approval` from anywhere.
- On Windows, the dashboard can't tell whether an agent still runs. An agent that hasn't finished and wasn't stopped counts as at work for 2 minutes after its last action, with a `?` next to it.
- After you close a Claude Code session, agents that were still at work can show as `unknown` for up to 2 minutes before they show as `cut off`.
- Merge times are approximate and start with `~`. Git records when the check of a merge began, and the merge lands when the check ends.
- When the integration branch was squashed into `main` and `main` also has changes the integration branch lacks, the dashboard can't tell that the tasks were delivered, and Merge keeps listing them.
- CI runs its tests on Linux and Windows. On macOS they only run by hand, before a release.
