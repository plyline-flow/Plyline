# Ways to run your agents

Part of the [Plyline](../README.md) docs.

Plyline starts no agents. You dispatch them, and however an agent was started, it registers its task with `plyline start` and merges it with `plyline wait`. This page covers three ways to dispatch them and what to watch for in each.

For Orca, Multica and Gas Town, `plyline guide <tool>` prints the setup and working steps, written for an agent. Ask the agent that sets up the tool to run that command and follow it. Every guide starts with the same setup of Plyline, also in [setup.md](https://github.com/plyline-flow/Plyline/blob/main/src/plyline/guides/setup.md). It merges the section `plyline init` writes into `AGENTS.md` before anything is dispatched, because these tools open worktrees from the integration branch, and an agent in a worktree without the section doesn't know about Plyline.

## One agent per task

For each task you think of, open an agent, talk the task over with it, and let it build while you open the next one. A terminal per agent is enough. [Conductor](https://www.conductor.build/docs) and [Claude Squad](https://github.com/smtg-ai/claude-squad) keep several such sessions in one window.

Both tools give each session a branch of its own and a way to send it on: Conductor opens a pull request and merges it, and Claude Squad commits and pushes the branch. A Plyline task is a second branch. Its worktree is the one `plyline start` prints, `<repo>-worktrees/<branch>` next to the repo, whichever worktree the agent ran the command in, and the agent commits there. A task reaches the integration branch only through `plyline wait`, so leave the tool's pull request and merge buttons alone.

## One agent that splits a task among subagents

For a long task, a lead agent can split the work and hand each part to a subagent, such as Claude Code's [subagents](https://code.claude.com/docs/en/sub-agents). To Plyline a subagent is an agent like any other: it runs `plyline list`, starts a task of its own and waits for its own merge. A Claude Code subagent starts with the same `CLAUDE.md` and `AGENTS.md` files as the main conversation, so it finds the rules. The built-in Explore and Plan agents, and a subagent whose definition sets `omitClaudeMd`, [start without them](https://code.claude.com/docs/en/sub-agents#what-loads-at-startup). A subagent of [oh-my-pi](https://github.com/can1357/oh-my-pi) (`omp`) starts without any file named `AGENTS.md` but gets `CLAUDE.md`, also when `CLAUDE.md` pulls `AGENTS.md` in with `@AGENTS.md`. In a repo whose section is only in `AGENTS.md`, its subagents don't find the rules: add a `CLAUDE.md` holding the line `@AGENTS.md`, or have the lead tell each subagent to run `plyline rules` and follow them. Either way, the `pre-commit` hook `plyline init` installs stops a subagent's commit outside a task.

When you give the lead its task, tell it how to split:

- Each part passes the checks without the others, and none needs another part's unmerged work. Every task branches from the integration branch, so a subagent can't see what the others haven't merged yet. A part that depends on another starts once that one has merged.
- Each part gets a scope of its own. A subagent that finds its feature under another task in `plyline list` picks no task.
- Numbered files, such as database migrations, go to one subagent.
- The lead shows you the split before it starts anything.

The rules are written for an agent that talks to a person, and a subagent's task comes from the lead:

- What the rules and Plyline's output say to tell the person, a subagent tells the lead: a stalled task, a `wait` that ended with 4, a check that failed twice for no reason it can find. Ask the lead to pass each of these on to you when it arrives, without waiting for the other subagents.
- A task that loses tests ends with 10 and waits for your approval. The rules count only a yes you gave in the agent's own conversation, and never another agent's word, so a subagent can't act on the lead's report that you agreed, and the lead can't decide for you. Have the lead show you the listed tests. Meanwhile the subagent runs `plyline wait --for-approval` in the background, as the 10 message tells it to, and other tasks go on merging. If you say yes in the lead's conversation, the lead records that with `plyline approve <branch> --digest <digest>`; you can also approve the task yourself, in [`plyline dashboard`](dashboard.md#approving-a-task) or with `plyline approve <branch>` at a terminal. Either way the subagent's command then merges the task. If you say no, the lead has the subagent end that command before it reworks the task. To let the subagents go on without you, run `plyline init --self-approve` before you start the lead: a subagent's reason then stands for your approval, and `plyline deliver` marks the merge `[self-approved]`; see [Letting agents approve lost tests](commands.md#letting-agents-approve-lost-tests).
- A subagent that ends early leaves its task registered. The rules let another agent continue a task only when you hand it over yourself, so tell the lead which tasks to give to a new subagent and which to drop.

The [`plyline-long-task`](https://github.com/plyline-flow/skills) skill gives a lead in Claude Code these instructions, along with a plan file it can resume from and the review below.

### Reviewing each task before it merges

A subagent merges its task as soon as it is done, unless whoever gave it the task asked to review it first. To have the lead read every task before it merges, say so when you give the lead its work:

1. The lead tells each subagent that it reviews the task before the merge. The subagent then pushes and stops when it is done, instead of running `plyline wait`.
2. The lead notes the commit and reads the diff in the subagent's worktree. Many clones have no local copy of the integration branch, or an old one, so it fetches first:

   ```sh
   git rev-parse HEAD
   git fetch origin <integration branch>
   git diff FETCH_HEAD...HEAD
   ```

   If `plyline.remote` names another remote, it fetches from that one. If it is `.`, it skips the fetch and runs `git diff <integration branch>...HEAD`.
3. The lead releases that commit by giving the subagent the whole command, `plyline wait --head <commit>`. When the task also needs your approval, the subagent goes on with the command `wait` then prints, `plyline wait --head <commit> --for-approval`.

With `--head`, `wait` merges only that commit. When a failed check or a conflict takes a new commit, `wait` tells the subagent to push it and stop again, and the lead reviews and releases the new one; see [Merging only a reviewed commit](commands.md#merging-only-a-reviewed-commit). Nothing but the agents enforces the review: a subagent that runs `plyline wait` without `--head` merges whatever its branch holds.

### Workers in Orca

[Orca](https://github.com/stablyai/orca) runs coding agents side by side on a desktop or a server. With its [orchestration](https://orca.dev/docs/cli/orchestration) skill a lead agent starts workers, which can be another coding tool than the lead's, and Orca wakes the lead when one asks something or finishes. It has no step that merges the workers' branches, so Plyline does that. The setup below was tried in January 2027 with Plyline 0.6.10, a headless Orca 1.4.330 and Claude Code on Linux. Codex, and workers on a second computer, have not been tried.

Have the lead run `plyline guide orca` ([read it on GitHub](https://github.com/plyline-flow/Plyline/blob/main/src/plyline/guides/orca.md)). It makes the worktrees Plyline opens visible in Orca, which hides them by default, and tells the lead how to start workers, review their tasks and pass approvals on to you. It also has a paragraph for the lead to put at the end of each task spec.

- Orca starts a dependent task as soon as the one before it reports `worker_done`, merged or not, and its standard brief tells a worker that waits for CI or a review to report right away. A task started too early branches from an integration branch without the work it needs. The paragraph at the end of each task spec overrides the brief.
- A worker Orca puts in a worktree of its own, with `new-child` or `new-top-level`, still has to run `plyline start` and then has two. The `pre-commit` hook stops a commit in the one Orca made.
- The guide says that workers count as the lead's subagents. Without that, the lead passed on the list of lost tests but left the approval to you: at a terminal, or in the worker's own chat.
- A check of 12 minutes ran in the background and merged, and Orca woke the lead only once the worker had reported.
- Deleting a task's worktree in Orca leaves its branch and its record. To give a task up, have its agent run `plyline drop`.
- Leave Orca's pull request and merge buttons alone: a task reaches the integration branch only through `plyline wait`.

### Workers in Gas Town

In [Gas Town](https://github.com/gastownhall/gastown), work is a bead, `gt sling` hands it to a worker called a polecat, and the Refinery merges the polecats' branches. With Plyline the Refinery stays out and each polecat merges its own task. This was tried in January 2027 with gt 1.2.1, bd 1.0.4 and Claude Code.

`plyline guide gastown` ([read it on GitHub](https://github.com/plyline-flow/Plyline/blob/main/src/plyline/guides/gastown.md)) has the steps.

- The polecats work in worktrees of a repo of Gas Town's own, so the `plyline.*` settings of your clone don't reach them. The guide copies them over.
- A directive tells the polecats to merge through Plyline. `no_merge` on a bead only keeps the Refinery out.
- Gas Town's default formula ends with steps that contradict Plyline, so the guide slings beads without it.

### Unattended sessions

Claude Code limits background work in a session nobody attends, such as a run with the `-p` flag, and `plyline wait` can run for up to `plyline.timeout`, 90 minutes by default:

- A background command [gets 30 minutes](https://code.claude.com/docs/en/tools-reference#time-limit-for-background-commands) unless the agent asks for more, up to 2 hours. `BASH_DEFAULT_TIMEOUT_MS` changes the default.
- When the run exits, Claude Code stops the commands a background subagent started. The run [waits for background subagents](https://code.claude.com/docs/en/headless#background-tasks-at-exit) for 10 idle minutes at most, which `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS` changes.
- Claude Code [doesn't start agent teams](https://code.claude.com/docs/en/agent-teams) in such a run; it starts ordinary subagents.

These limits also end a `plyline wait --for-approval` that stays longer. The task keeps showing as in need of an approval, and once you gave it, somebody has to run the command again.

A session you work in from a terminal has no time limit on background commands.

## From a board

On a board such as [Multica](https://www.multica.ai/docs), you assign an issue to an agent, and a runtime on a connected computer [starts the coding tool there](https://www.multica.ai/docs/how-multica-works). This was tried in December 2026 with Plyline 0.6.7, a self-hosted Multica v0.17.4 and Claude Code, and again in January 2027 with Multica 0.19.2. Codex and Multica Cloud have not been tried.

### Set up Multica

1. Install `plyline` on every computer that runs a Multica daemon.
2. In your clone, have an agent run `plyline guide multica` ([read it on GitHub](https://github.com/plyline-flow/Plyline/blob/main/src/plyline/guides/multica.md)) and do its setup. It links the repo to the Multica project in one of the two ways below and has the line to add to the agent's instructions in Multica.

That line sends each agent Multica starts to the same guide. Two things in there differ from what Multica does on its own:

- In `worktree` mode Multica tells the agent to deliver on an `agent/...` branch of its own. Before its instructions said otherwise, one of two agents merged through Plyline and then cherry-picked the same commit onto that branch.
- `in_review` means that the task has merged into the integration branch. By default Multica leaves `done` to a person, so move the issue there once you have delivered its work. An issue made to wait for another with `--blocked-by` starts only when that one is `done`, so move it earlier if the next issue needs its work.

#### As a local directory

Your clone is linked as a [local directory](https://www.multica.ai/docs/project-resources) in `worktree` mode, which Multica Desktop calls **Run in parallel**. The web app can't add one, but the CLI can, and the guide has the command.

Multica's worktrees share your clone's git config, so the `plyline.*` settings apply in them. The task and gate worktrees land next to your clone. The default mode, `in_place`, works too: the agent starts in the clone itself and still commits only in the worktree `plyline start` opens. Multica then runs one issue at a time in that directory.

#### By Git URL

The checkouts Multica makes of a repo you link by URL come from [its own cache](https://www.multica.ai/docs/daemon-runtimes), which has none of your clone's settings. An agent there finds `git config plyline.check` empty, skips Plyline and pushes an `agent/...` branch. To turn Plyline on, put the settings in the description of the Multica project, which every run in the project gets to read:

```text
This repository merges through Plyline. Right after `multica repo checkout`, run this in the checkout, before anything else:

    plyline init --base plyline/beta --check "npm test"
```

The settings go into the cache, where later runs find them, and running the command again changes nothing.

Link as many repos that use Plyline as you like, each in a Multica project of its own with its own `plyline init` line. This needs Plyline 0.6.7: before it, the repos of a Multica workspace shared one folder for their worktrees, and only the first of them could merge.

### What to expect

- A run that shows `completed` has only ended. With the instructions above, the agent moved the issue to `in_review` once its task had merged, left it `in_progress` while it waited for an approval, and set it to `blocked` when the checks couldn't pass. The agent sets these statuses itself, so ask Plyline when you need to be sure: the task has merged when `plyline list` no longer shows it and `plyline deliver` lists it.
- When a task loses tests, the agent asks on the issue, in a question card that lists them. Only a member of the workspace can answer the card, and your answer starts a new run, which records it with `plyline approve <branch> --digest <digest>` and merges. The merge names the git user of the clone as the one who approved, whoever answered the card. If the task has to resolve a conflict in a test file first, the digest changes and the agent asks again. You can also run `plyline approve <branch>` at a terminal, in the clone you linked, and trigger the agent again, or let the agent's reason stand for your approval with `plyline init --self-approve`.
- Multica sets [no time limit on a run](https://www.multica.ai/docs/environment-variables), but it stops one that stays silent for 2 hours (`MULTICA_AGENT_IDLE_WATCHDOG`), and the time Claude Code spends waiting for a background command counts as silence. The default `plyline.timeout` of 90 minutes fits under that. If you raise the timeout, raise the watchdog too. A check of 11 minutes ran and merged within one run.
- A daemon runs up to 20 runs at once (`MULTICA_DAEMON_MAX_CONCURRENT_TASKS`). Merges still go [one at a time](how-it-works.md#limits), each taking as long as the checks, and a `wait` that hasn't had its turn after `plyline.timeout` ends with 4.
- An agent on a board can split its issue among subagents as described above. The limits on unattended sessions apply to it, and for Codex, Multica keeps native subagents off by default: a run ends when the parent thread does, and [results the subagents haven't handed back are lost](https://www.multica.ai/docs/daemon-runtimes).

### Workspaces in Vibe Kanban

In [Vibe Kanban](https://github.com/BloopAI/vibe-kanban) you start an agent in a workspace, which gets a worktree from the target branch you pick. It was tried in January 2027 with version 0.1.48 and Claude Code. Merge the `AGENTS.md` section into the integration branch first, as in [setup.md](https://github.com/plyline-flow/Plyline/blob/main/src/plyline/guides/setup.md): without it, the agents didn't know about Plyline until the `pre-commit` hook stopped their commit. Then pick `origin/plyline/beta` as the target branch of each workspace, and leave Vibe Kanban's merge button alone.
