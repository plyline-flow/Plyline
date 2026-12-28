# The dashboard

Part of the [Plyline](../README.md) docs.

`plyline dashboard` shows every task in a repo on one full-screen page in the terminal and keeps it up to date: what waits for you, who is merging, what each agent does, and what is done but not in `main` yet.

<img src="dashboard.png" width="840" alt="The dashboard's main page in a terminal, with five boxes from top to bottom. Needs you: a task that loses 2 tests waits for approval. Merge lock: one task is being checked and one waits behind it. In progress: six tasks, one line each, with their stage, title, agent, a note and the time elapsed. Done: the newest three of four merged tasks, not in main yet. Events: what happened, newest first.">

## Open it

It needs [Textual](https://textual.textualize.io/), which a plain `plyline` install leaves out. [Installing the dashboard](setup.md#installing-the-dashboard) has the commands. Then run this in the repo or in any of its worktrees:

```bash
plyline dashboard
```

`q` closes it. You can leave it open in a split of your terminal while the agents work.

| Option | Purpose |
|---|---|
| `--base <branch>` | The integration branch to show in Merge lock and Done, instead of `plyline.base` and those the tasks merge into; repeat it for more. All tasks in progress and all locks someone holds show either way |
| `--into <branch>` | The branch the work is delivered to, instead of the remote's default branch, or of the branch your main checkout is on when `plyline.remote` is `.` |

It ends with 0 when you close it. It ends with 8 when Textual isn't installed, and prints how to install it, and also when it isn't run in a terminal, such as from a script or with its output in a pipe. For the tasks as text, use `plyline list`.

## Keys

| Key | What it does |
|---|---|
| Up and Down, or `k` and `j` | Select a row; on a detail page, scroll |
| Page Up and Page Down | The same, half a window at a time |
| Enter | Open the selected row's details |
| Esc | Go back to the main page |
| `d` | List all done tasks, or only the newest three again |
| `q` or Ctrl-C | Close the dashboard |

The mouse works too: a click selects a row, a second click opens it, and the wheel moves like Up and Down.

## The main page

The first line names the integration branch and where it is delivered to, the repo, how many agents run, and how long ago the remote was read. When the remote can't be read, a line starting with `!` says why and since when, and the page keeps showing what it last knew.

- Needs you lists what only you can do. Either a task waits for your approval, or every task on an integration branch has merged and it is ready for you to try and deliver, which shows as `★ STAGE CLEAR  8 tasks merged ★` until it is delivered or a new task starts on it. You answer in the conversation with your agent, since the dashboard has no key for it.
- Merge lock shows which task is being checked on each integration branch, for how long, and who waits behind it. `may be gone` means that the holder has stopped renewing the lock for longer than `plyline.turn`.
- In progress has one line per task: its stage, title, agent, a note on what it is doing or what went wrong, and the time since its first agent started. The line at the bottom of the box repeats the selected row's note with its branch. Agents that belong to no task here, such as one that explores the code, follow under `Other agents`.
- Done lists the tasks that have merged into the integration branch and aren't in the branch it is delivered to yet. They leave the list once they are delivered. A dropped task doesn't show here. From the second merge in a row on, the title counts them, as in `x2 COMBO`.
- Events lists what happened, newest first. `*` at the start of a line marks what is new since you last pressed a key or clicked. A merge stands between two `★` in orange, and `✓` marks an agent that finished. In a terminal whose encoding lacks these signs they show as `*` and `+`.

While the dashboard is open, it points out what is new:

- When a task comes to need your approval, the terminal bell rings and the frame of Needs you flashes yellow for 2 seconds.
- When a task merges, a light passes over its event and its line in Done for 2 seconds.
- When `STAGE CLEAR` appears, the bell rings and the light passes over it once.

However much comes up in one update, the bell rings once. What was already there when you opened the dashboard neither rings nor lights up. With `NO_COLOR` set the bell still rings and nothing lights up. Whether you hear the bell is up to your terminal's settings.

The combo counts the merges since you opened the dashboard, on all integration branches together. A failed check, a conflict or a timeout ends it, and the next merge starts a new one. Waiting for an approval or a reason, dropping a task or stopping a wait doesn't end it.

### Stages

Tasks are listed in this order, so the ones to look at come first. Failed and stalled ones have a red background.

The colors follow the rarity colors of items in games, and get rarer the closer a task is to done. Yellow and red stand apart from them, for what needs a look.

| Stage | Color |
|---|---|
| `coding` | Gray |
| `review` | White |
| `queued` | Blue |
| `checking` | Purple |
| Done | Orange |
| `idle` | A darker gray |
| `approval` | Yellow |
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

<img src="dashboard-task.png" width="840" alt="The page about one task, whose check failed. Boxes show its steps: code is active, review and lock are done, check failed and plyline/beta is pending. Below them are the reason, the path of the log, the branch, commit, status and scope, then its two agents, a reviewer that finished and an implementer that is running, and the task's events.">

Enter opens a page about the selected task, with its steps on the way to the integration branch, the reason and the log's path when a check failed, its agents and its events. The steps are code, review, lock, check and the integration branch. A step that is done has its stage's color, the one the task is at has it in bold, and those still to come are dark. Besides `done`, `active`, `failed` and `pending`, a step can say:

- `not seen`: the task is past it and nothing shows that it happened, such as a review no agent did.
- `skipped`: the task merged [without checks](commands.md#merging-without-checks).
- `unknown`: the dashboard can't tell.

An agent is `running`, `finished`, `stopped` when you or its session stopped it, `cut off` when its session ended before it was done, or `unknown`. A stopped agent shows as `running` again once a message wakes it up.

## Window size

Every page fills the window and follows it while you drag it to another size. The selected row and what stands at the top of a page you scrolled stay where they are, as far as the new size has room for them, and are back once the window is as large as before.

- From 173 columns on, Events has a column of its own on the right. In a narrower window it is below the other boxes.
- When the window isn't tall enough, Done shrinks to one line first. Then Events goes, and the first line of the page counts what you haven't seen, as in `3 new`. In progress scrolls when its tasks don't fit.
- The smallest size is 60 columns by 14 lines. In a smaller window the dashboard only says so.

## What it reads

The dashboard only looks. It doesn't change refs, settings, worktrees, the remote or Claude Code's records. Like `plyline list`, it does fetch the git objects it needs into the repo's `.git`.

To show the agents, it reads the records Claude Code keeps on your machine, in `~/.claude` or the folder `CLAUDE_CONFIG_DIR` names: which sessions run, and what their subagents did last. It sends none of that anywhere. Its only network traffic is git reading your remote.

It looks at your machine every 2 seconds and at the remote every `plyline.every` seconds, 10 by default. With `plyline.remote` set to `.`, it looks at both every 2 seconds.

## Limits

- It shows only Claude Code's subagents. A task that a main Claude Code session or another tool such as Codex works on shows without an agent, so it reads `idle` while the agent codes. Its commits, status and merges show as usual.
- What a `plyline wait` is doing, and how it ended, shows only when it ran in this clone or one of its worktrees, with a Plyline version that has the dashboard. For a task from another clone or machine you see who has the merge lock, but not who waits for it or why a check failed, and its failures don't end a combo. A task whose agent reports `waiting: approval`, as `plyline wait` tells it to, shows as `approval` from anywhere.
- On Windows, the dashboard can't tell whether an agent still runs. An agent that hasn't finished and wasn't stopped counts as at work for 2 minutes after its last action, with a `?` next to it.
- After you close a Claude Code session, agents that were still at work can show as `unknown` for up to 2 minutes before they show as `cut off`.
- Merge times are approximate and start with `~`. Git records when the check of a merge began, and the merge lands when the check ends.
- When the integration branch was squashed into `main` and `main` also has changes the integration branch lacks, the dashboard can't tell that the tasks were delivered, and Done keeps listing them.
- Nobody has tested it on macOS yet. CI runs its tests on Linux and Windows.
