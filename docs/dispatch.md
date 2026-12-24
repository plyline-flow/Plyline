# Ways to run your agents

Part of the [Plyline](../README.md) docs.

Plyline starts no agents. You dispatch them, and however an agent was started, it registers its task with `plyline start` and merges it with `plyline wait`. This page covers three ways to dispatch them and what to watch for in each.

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
- A task that loses tests ends with 10 and waits for your approval. The rules count only a yes you gave in the agent's own conversation, and never another agent's word, so a subagent can't act on the lead's report that you agreed, and the lead can't decide for you. Have the lead show you the listed tests. If you say yes in its conversation, it records that with `plyline approve <branch> --digest <digest>` and tells the subagent to run the same `wait` command again. You can also run `plyline approve <branch>` at a terminal yourself. To let the subagents go on without you, run `plyline init --self-approve` before you start the lead: a subagent's reason then stands for your approval, and `plyline deliver` marks the merge `[self-approved]`; see [Letting agents approve lost tests](commands.md#letting-agents-approve-lost-tests).
- A subagent that ends early leaves its task registered. The rules let another agent continue a task only when you hand it over yourself, so tell the lead which tasks to give to a new subagent and which to drop.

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
3. The lead releases that commit by giving the subagent the whole command, `plyline wait --head <commit>`.

With `--head`, `wait` merges only that commit. When a failed check or a conflict takes a new commit, `wait` tells the subagent to push it and stop again, and the lead reviews and releases the new one; see [Merging only a reviewed commit](commands.md#merging-only-a-reviewed-commit). Nothing but the agents enforces the review: a subagent that runs `plyline wait` without `--head` merges whatever its branch holds.

### Unattended sessions

Claude Code limits background work in a session nobody attends, such as a run with the `-p` flag, and `plyline wait` can run for up to `plyline.timeout`, 90 minutes by default:

- A background command [gets 30 minutes](https://code.claude.com/docs/en/tools-reference#time-limit-for-background-commands) unless the agent asks for more, up to 2 hours. `BASH_DEFAULT_TIMEOUT_MS` changes the default.
- When the run exits, Claude Code stops the commands a background subagent started. The run [waits for background subagents](https://code.claude.com/docs/en/headless#background-tasks-at-exit) for 10 idle minutes at most, which `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS` changes.
- Claude Code [doesn't start agent teams](https://code.claude.com/docs/en/agent-teams) in such a run; it starts ordinary subagents.

A session you work in from a terminal has no time limit on background commands.

## From a board

On a board such as [Multica](https://www.multica.ai/docs), you assign an issue to an agent, and a runtime on a connected computer [starts the coding tool there](https://www.multica.ai/docs/how-multica-works). Nobody has tried Plyline with Multica yet. The points below come from Multica's docs and from how Plyline works.

- Link your clone to the project as a [local directory](https://www.multica.ai/docs/project-resources), in `worktree` mode. The `plyline.*` settings live in a clone's git config, and the checkouts Multica makes of a GitHub repository come from [its own cache](https://www.multica.ai/docs/daemon-runtimes), which has none of them. An agent there finds `git config plyline.check` empty and skips Plyline. `git config --global` reaches those checkouts too, but it turns Plyline on in every repo on that computer.
- With a local directory the agent starts at the root of the repo, and the task and gate worktrees land next to your clone. With a GitHub repository the agent starts in the run's working directory, with the checkout in a folder below it, and the worktrees land next to Multica's cache.
- A run that shows `completed` has only ended. The task has merged when `plyline list` no longer shows it and `plyline deliver` lists it.
- Multica sets [no time limit on a run](https://www.multica.ai/docs/environment-variables), but it stops one that stays silent for 2 hours (`MULTICA_AGENT_IDLE_WATCHDOG`), and the time Claude Code spends waiting for a background command counts as silence. The default `plyline.timeout` of 90 minutes fits under that. If you raise the timeout, raise the watchdog too.
- A daemon runs up to 20 runs at once (`MULTICA_DAEMON_MAX_CONCURRENT_TASKS`). Merges still go [one at a time](how-it-works.md#limits), each taking as long as the checks, and a `wait` that hasn't had its turn after `plyline.timeout` ends with 4.
- A run has no conversation with you, so approve lost tests at a terminal with `plyline approve <branch>`, in the clone you linked, and trigger the agent again. Or run `plyline init --self-approve` in that clone, and the agent's reason stands for your approval.
- An agent on a board can split its issue among subagents as described above. The limits on unattended sessions apply to it, and for Codex, Multica keeps native subagents off by default: a run ends when the parent thread does, and [results the subagents haven't handed back are lost](https://www.multica.ai/docs/daemon-runtimes).
