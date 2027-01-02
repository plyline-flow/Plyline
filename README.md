<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
    <img src="docs/logo-light.svg" width="300" alt="Plyline logo: three threads spiral inward along a tilted disk and wind onto a ball of yarn at its center">
  </picture>
</p>

<p align="center">
  <a href="https://pypi.org/project/plyline/"><img src="https://img.shields.io/pypi/v/plyline" alt="PyPI version"></a>
</p>

# Plyline

Run several AI agents on the same repo without them breaking each other's code.

AI coding agents such as Claude Code or Codex can take a while to build a feature, so people often run several at once, each on its own branch. The trouble starts when the branches are merged. Say agent A renames `getUser()` to `fetchUser()`, while agent B, who can't see that change, adds a new file that calls `getUser()`. Each branch passes its own tests. Git merges them without a conflict, because they changed different files, but the merged code is broken.

Plyline combines finished work on a separate branch, `plyline/beta`, one task at a time, and keeps a merge only if your tests pass on the result. Here A merges first. B's merge fails its tests, so B's agent fixes the call and tries again. When you're ready, you review the combined result once.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/example-dark.svg">
    <img src="docs/example-light.svg" width="720" alt="Agents A, B and C work at the same time. Finished tasks are taken one at a time: each is merged with the latest plyline/beta and tested automatically. A passes and joins plyline/beta. B still calls getUser(), which A renamed, so its tests fail and it goes back to its agent, and plyline/beta stays as it was. C passes in the meantime. B's agent changes the call to fetchUser() and B passes. You review all three once.">
  </picture>
  <br>
  <sub>Prefer a video? <a href="https://www.youtube.com/watch?v=XFqS5-m9fPs">Watch it on YouTube</a></sub>
</p>

You set your test command once, give your agents tasks as usual, and review at the end. The agents run Plyline's commands in between.

- **Made for you if** you run two or more agents at once on a project with tests.
- **You don't need it yet if** you run one agent at a time.

Plyline starts no agents itself, so it works with the tools that do. [Orca, Multica, Gas Town and Vibe Kanban](#tools-tried-with-plyline) have been tried with it.

## The dashboard

`plyline dashboard` shows the work on one page in your terminal: what waits for you, which task is being checked, what each Claude Code subagent does, and what is done but not in `main` yet.

<p align="center">
  <img src="docs/dashboard.gif" width="840" alt="Animation of the dashboard in a terminal with three tasks. Drop the CSV export removed a test, so it turns gold and waits for you. Add a wishlist merges in the meantime. Enter opens the page of the gold task: the agent's reason, the test that was removed and the change to the test file. The keys a and y approve it, and Esc goes back. The task then moves to the Merge box, is checked there and merges, and so does the last one, Split up checkout. The dashboard says QUEST COMPLETE, 3 tasks merged.">
</p>

Here a task removed a test, so it waits for your approval while another one merges. You open its page, read what changed and press `a` and `y` to [approve it](docs/dashboard.md#approving-a-task). The task then goes on to its checks. Apart from approvals, the dashboard changes nothing.

It is optional: see [how to install it](#watch-the-tasks).

## Why

Without Plyline, both A and B from the example at the top merge, and every agent after that builds on a broken branch. With Plyline, the broken combination never reaches `plyline/beta`, which the docs call the integration branch.

| | Without Plyline | With Plyline |
|---|---|---|
| Combining work | Each branch merges once it passes on its own; together they may break | Each task is merged with everything merged before it and tested there, one at a time. If that fails, its agent fixes it |
| Who is doing what | Agents can't see each other's work and often pick the same task | Each agent registers its task before writing code, and `plyline list` shows them all |
| Human review of N features | N reviews, plus a check of the combined result | One review of the combined version, with the tasks to read first at the top |

Without Plyline, a person reviews each branch and then checks the combined result once more. With Plyline, a person reviews only the combined version:

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/reviews-dark.svg">
    <img src="docs/reviews-light.svg" width="1000" alt="Review rounds before a version reaches main, for 1 to 5 features developed at once. Without Plyline: 1, 3, 4, 5 and 6. With Plyline: 1 each time. With one feature at a time there is no difference">
  </picture>
</p>

In this repo, 77 tasks merged through `plyline wait` between December 18 and 22, 2026, and reached `main` in 8 pull requests. The first of those held 48 tasks, the other seven between 1 and 11.

Fewer rounds still leave the same amount of code to read; see [Limits](#limits).

If you already use a merge queue, such as GitHub's: it tests pull requests after a person has reviewed each one, while Plyline combines the work before anyone reviews it. See [Compared with a merge queue](docs/how-it-works.md#compared-with-a-merge-queue).

## How it works

1. `plyline start` registers an agent's task and opens a worktree for it: a second working folder of the same repo, on a branch of its own. Agents don't touch each other's files.
2. `plyline wait` merges the finished task with the latest integration branch and runs your checks, usually your test command, on the merge. The integration branch moves to that merge only if they pass.
3. `plyline deliver` lists what the integration branch brings, for you to review. Sending it on, such as a pull request into `main`, is up to your team.

The name comes from plying yarn: twisting single strands together into one that is stronger than any of them.

Plyline needs only git: no GitHub or GitLab, and no CI. The only thing it writes into your files is a short section in `AGENTS.md` or `CLAUDE.md` that tells agents to follow its rules, and you decide whether to keep it. It runs on Linux, macOS and Windows.

The integration branch only ever receives merges that passed the checks on top of it. That holds as long as everyone merges through `plyline wait` and nobody changes the checks: Plyline runs on your machine and can't stop anyone who goes around it. [How it works](docs/how-it-works.md) has the full flow and the details.

## Install

Python 3.9 or later and git 2.31 or later. Plyline needs no other Python packages, except for `plyline dashboard`. CI tests it on Linux and Windows, but not on macOS yet. With [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/):

```bash
uv tool install plyline    # or: pipx install plyline
```

That gives you a `plyline` command. [Installing and setting up](docs/setup.md#installing-and-upgrading) covers upgrades and unreleased versions.

## Set up a repo

1. Create the integration branch from `main`. Nobody should push to it except through Plyline:

   ```bash
   git push origin main:plyline/beta
   ```

2. Set the checks every merge must pass, usually your test command. Repeat `--check` for more than one:

   ```bash
   plyline init --check "npm test"
   ```

   This also adds a short section to `AGENTS.md` or `CLAUDE.md` that tells your agents to follow Plyline's rules. You don't have to commit it: the first task does.

3. Give your agents tasks.

If your test setup isn't on `main` yet, make it the first task and let it merge before you start others, because every merge fails until it is there. A repo with no tests can start with `plyline init --no-check`, but then nothing catches a break like the one above. [Installing and setting up](docs/setup.md) covers both, along with other branch names, repos without a remote and what goes into `AGENTS.md`.

## Day to day

You talk to your agents as you would without Plyline, for example in two terminals:

> **You, to agent A:** Rename `getUser()` to `fetchUser()`.
>
> **You, to agent B:** Add a profile page.

Each agent registers its task, does the work and merges it once the checks pass. When both are done, ask either one:

> **You:** What's ready for review?

It runs `plyline deliver` and shows you the merged tasks, with the ones to read first at the top. You can run it yourself too. [Deliver](docs/commands.md#deliver) explains the list.

These are the commands each agent runs on its own:

```bash
plyline list                                       # who is doing what; stalled tasks; who is merging
plyline start feat/search "Redo search" "search"   # register the task, open its worktree
cd ../<repo>-worktrees/feat-search                  # work here from now on

# ... code, test, commit, push ...
plyline status "writing tests"                     # update the status, at least hourly when there is nothing to push

plyline wait                                       # done: merge once the checks pass on the merge
```

`plyline wait` ends with an exit code that tells the agent what to do next, such as fixing a check that failed on the merge or resolving a conflict. Changes to risky files, such as CI files, need a written reason from the agent, and a task that loses tests waits for your approval while the others go on merging. See [Reasons and approvals](docs/commands.md#reasons-and-approvals), also for agents that run while you are away.

### Watch the tasks

[The dashboard](#the-dashboard) comes with an extra. Install that, run the dashboard in the repo or any of its worktrees, and press `q` to close it:

```bash
uv tool install "plyline[dashboard]"    # or: pipx install --force "plyline[dashboard]"
plyline dashboard
```

[Its own page](docs/dashboard.md) explains the stages, the keys and what it can't see.

## Ways to use it

| Way | When | For example |
|---|---|---|
| [One agent per task](docs/dispatch.md#one-agent-per-task) | You hand out tasks as you think of them | A terminal per agent, Conductor, Claude Squad |
| [One agent that splits a task among subagents](docs/dispatch.md#one-agent-that-splits-a-task-among-subagents) | A long task has parts that don't depend on each other | Claude Code subagents, Orca workers, Gas Town |
| [From a board](docs/dispatch.md#from-a-board) | You assign issues and the agents run in the background | Multica |
| [Across several repos](docs/multi-repo.md) | A change in one repo can break another | A check that fetches the other repo, or an umbrella repo with submodules |

### Tools tried with Plyline

Each of these started Claude Code agents whose tasks merged through Plyline, in January 2027. Other coding agents haven't been tried with them.

| Tool | How work starts | Version tried | Setup |
|---|---|---|---|
| [Orca](https://github.com/stablyai/orca) | A lead agent starts workers | 1.4.330, on Linux without the desktop app | `plyline guide orca` ([notes](docs/dispatch.md#workers-in-orca)) |
| [Multica](https://github.com/multica-ai/multica) | You assign issues on a board | 0.19.2, self-hosted | `plyline guide multica` ([notes](docs/dispatch.md#from-a-board)) |
| [Gas Town](https://github.com/gastownhall/gastown) | A lead agent hands beads to workers called polecats | 1.2.1 | `plyline guide gastown` ([notes](docs/dispatch.md#workers-in-gas-town)) |
| [Vibe Kanban](https://github.com/BloopAI/vibe-kanban) | You start an agent in a workspace | 0.1.48 | By hand ([notes](docs/dispatch.md#workspaces-in-vibe-kanban)) |

`plyline guide <tool>` prints steps written for an agent, so you can ask yours: "Set this repo up for Plyline and Orca. Start with `plyline guide orca`."

## Limits

- One review means fewer rounds, not less code.
- Plyline can't stop anyone who goes around it.
- Checks run on the machine that runs `plyline wait`, one merge at a time.
- An agent writes its own reasons, and nothing but the rules stops it from approving its own task.
- Most weakened tests are only recorded.
- Test settings in files that hold other settings aren't checked by default.
- Problems without tests go unnoticed.
- Numbered files such as database migrations collide.

[How it works](docs/how-it-works.md#limits) explains each one and what to do about it.

## Docs

- [Installing and setting up](docs/setup.md): upgrades, other branch names, new repos and agent rules
- [Commands and settings](docs/commands.md), with every exit code
- [The dashboard](docs/dashboard.md): keys, stages and limits
- [How it works](docs/how-it-works.md): design choices, comparison with a merge queue and limits
- [Ways to run your agents](docs/dispatch.md): one agent per task, a lead with subagents, or a board
- [Skills](https://github.com/plyline-flow/skills): for Claude Code, a lead that splits a long task among subagents
- [Across several repos](docs/multi-repo.md): a check against the other repo, or an umbrella repo
- [CI as a check](docs/ci.md): letting GitHub Actions or GitLab CI decide
- [Server-side guardrails](docs/server-guardrails.md): optional GitHub rulesets, GitLab branch protection and Git `pre-receive` hooks
- [Moving from the scripts](docs/upgrading.md): for repos that ran Plyline's scripts in `plyline/`
- [Status and tests](docs/status.md)

## Status

Early. The `plyline` command is tested with real git repos on Linux and Windows, and has run against a repo on GitHub and one on GitLab; see [Status and tests](docs/status.md).
