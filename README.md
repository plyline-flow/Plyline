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

A flow for several AI agents developing in the same repo at once, with nothing but git.

- **Agents don't block each other or wait for you.** Each agent works on its own branch. When its task is done, `plyline wait` merges it into the integration branch, `plyline/beta` by default, as soon as your checks pass on the merge. Only a task that removes more tests than it adds, or skips some, waits for your approval first, and `plyline init --self-approve` lets its agent's written reason stand for that while nobody is there.
- **Everything meets on the integration branch.** Each task is merged with everything merged before it and checked there, one at a time, so the branch always holds all the agents' work combined.
- **You review once, not once per task.** When the integration branch is ready to go on, `plyline deliver` lists what it brings, starting with the tasks to read first, such as those that remove tests or change CI files.

Plyline needs no GitHub or GitLab, no rulesets and no CI. Its settings live in git config, and what the agents share, such as who works on what and who is merging, lives in refs on your remote, or in the repo itself when there is no remote. The only thing it writes into your files is a short section in `AGENTS.md` or `CLAUDE.md` that tells agents to follow its rules, and you decide whether to keep it. It runs on Linux, macOS and Windows.

<p align="center">
  <a href="https://www.youtube.com/watch?v=XFqS5-m9fPs"><img src="https://img.youtube.com/vi/XFqS5-m9fPs/maxresdefault.jpg" width="640" alt="Video: Plyline: several AI agents, one repo, nothing but git (YouTube)"></a>
  <br>
  <a href="https://www.youtube.com/watch?v=XFqS5-m9fPs"><b>Watch the video on YouTube</b></a>
</p>

## Why

Two branches can each pass their tests and still break when combined. Without Plyline both merge, and every agent after that builds on a broken branch. With Plyline the second task is merged with the first and checked before the integration branch moves, so its agent finds the break and fixes it.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/flow-dark.svg">
    <img src="docs/flow-light.svg" width="1000" alt="Without Plyline: branch A renames f to g, branch B still calls f, each passes on its own and both merge into main; main breaks, every agent builds on it, and nobody owns the fix. With Plyline: each agent checks who is doing what, registers its task with plyline start and works alone in its own worktree. plyline wait first looks at the changes: the agent writes a reason for risky ones, and a person approves lost tests. Then it takes the lock, merges the task with the latest plyline/beta and runs the checks there. B fails because f is gone, so plyline/beta doesn't move; B's agent fixes it in its worktree and runs plyline wait again, which looks at the changes again. A conflict goes the same way. A person reviews what plyline deliver lists and sends A and B on to main">
  </picture>
</p>

| | Without Plyline | With Plyline |
|---|---|---|
| Who is doing what | Agents work blind and often pick the same task | `plyline start` registers each task before any code; `plyline list` shows scopes, statuses and stalled tasks |
| Integration | Each branch merges once it passes on its own; together they may break | Each task is merged with the latest integration branch and checked there, one at a time |
| Broken integration branch | Nobody owns it | The branch moves only to a merge that passed; a task that fails stays on its own branch for its agent to fix |
| When an agent is stuck | It waits for a person to look | `plyline wait` ends with an exit code that tells it what to do next |
| Long tasks | You split the work, start each agent and check on each one | One agent splits a long task into subtasks and hands each to a subagent on its own branch, starting the next once the ones it depends on have merged. It can run for hours without you, and `plyline list` marks a task stalled after 2 hours without an update. It stops for you only when a subtask really needs to remove or skip tests: its agent is first told to undo the change if the task didn't need it, and a person approves the rest, or the agent's reason does where you ran `plyline init --self-approve` |
| Human review of N features | N reviews, plus a check of the combined result | One review of the combined version, with the tasks to read first at the top |

Without Plyline, a person reviews each branch and then checks the combined result once more. With Plyline, a person reviews only the combined version:

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/reviews-dark.svg">
    <img src="docs/reviews-light.svg" width="1000" alt="Review rounds before a version reaches main, for 1 to 5 features developed at once. Without Plyline: 1, 3, 4, 5 and 6. With Plyline: 1 each time. With one feature at a time there is no difference">
  </picture>
</p>

In this repo, 77 tasks merged through `plyline wait` between December 18 and 22, 2026, and reached `main` in 8 pull requests. The first of those held 48 tasks, the other seven between 1 and 11.

With one feature at a time there is nothing to combine, so Plyline saves no review and you don't need it. Fewer rounds still leave the same amount of code to read; see [Limits](#limits).

A merge queue, such as GitHub's merge queue or GitLab's merge trains, tests pull requests in order after a person has already reviewed each one, and needs that forge and CI. Plyline runs before review with nothing but git: agents register their scopes, merge checked tasks into one branch while Plyline checks for risky changes and lost tests, and you review the combined result once. See [Compared with a merge queue](docs/how-it-works.md#compared-with-a-merge-queue).

## How it works

The name comes from plying yarn: single strands are spun one by one, then twisted together into one yarn that is stronger than any of them.

| Stage | In yarn | Here |
|---|---|---|
| **Spin** | Each single strand is spun on its own | `plyline start` registers the task with its title and scope, creates its branch from the integration branch and opens a worktree for it. The agent works there and keeps its status up to date |
| **Ply** | The strands are twisted together, one turn at a time | `plyline wait` takes the integration branch's lock, merges the task with the latest integration branch, runs your checks on the merge, and moves the branch to that merge only if they pass |
| **Deliver** | A finished length is wound off, ready for use | `plyline deliver` lists what the integration branch brings. Sending it on, such as a pull request into `main`, is up to your team |

Only one task merges into an integration branch at a time, and each waits for the lock in turn. The integration branch only ever receives merges that passed the checks on top of it. That holds as long as everyone merges through `plyline wait` and nobody changes the checks: Plyline runs on your machine and can't stop anyone who goes around it. [How it works](docs/how-it-works.md) has the details.

## Install

Python 3.9 or later and git 2.31 or later. Plyline needs no other Python packages. CI tests it on Linux and Windows, but not on macOS yet. With [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/):

```bash
uv tool install plyline
pipx install plyline
```

Either gives you a `plyline` command. To try what is on `plyline/beta` before it is released, install from git instead: `uv tool install git+https://github.com/plyline-flow/Plyline@plyline/beta`.

Installing from PyPI over a `plyline` you installed from git leaves the git version in place: uv keeps it because it already counts as `plyline`, and pipx says it is already installed. To move to the release, reinstall it: `uv tool install --reinstall plyline`, or `pipx uninstall plyline` and then `pipx install plyline`.

To upgrade, run `uv tool upgrade plyline` or `pipx upgrade plyline`. `plyline list` and `plyline start` print a line when PyPI has a newer release than the one installed. They look it up at most once a day, and without a network they print nothing. To pin a version, turn the lookup off with `git config --global plyline.updateCheck false`.

## Set up a repo

In the repo, set the checks every merge must pass:

```bash
plyline init --check "npm run lint" --check "npm test"
```

The integration branch is `plyline/beta` unless you pick another with `--base`, and it has to exist first: `git push origin main:plyline/beta`. The default has a name of its own so that it doesn't collide with a `beta` the rest of your team uses. Don't pick a branch people push to without Plyline: their commits would reach it unchecked. Agents in worktrees of one clone with no remote can keep everything in the repo itself with `--remote .`. In a repo with no commits, make the first commit and then create the integration branch with `git branch plyline/beta`.

`plyline init` looks the integration branch up on the remote and warns, with the command that creates it, when it isn't there yet.

In a new repo the check often needs something the integration branch doesn't have yet, such as a Makefile, a script or a test runner config. Until a task brings it, the check fails on every merge, so no task can merge. Land it first, in a task of its own, then start the others. `plyline wait` points this out when a check fails before anything has merged through it, or when the check command isn't found.

A repo with no tests yet can start with `plyline init --no-check`: tasks then merge one at a time without anything testing them, and each merge is marked as unchecked; see [Merging without checks](docs/commands.md#merging-without-checks). The checks run on the merge, in a worktree Plyline keeps on your machine. To have CI decide instead, see [CI as a check](docs/ci.md). [Commands and settings](docs/commands.md) lists every setting.

## Tell your agents

`plyline rules` prints the rules agents follow. The first `plyline init` in a repo adds a short section to `AGENTS.md` and `CLAUDE.md`, whichever the repo has, or creates `AGENTS.md` when it has neither. It leaves a `CLAUDE.md` that imports `@AGENTS.md` alone when `AGENTS.md` exists; without that import, Claude Code reads only `CLAUDE.md` when both exist. If there is no `AGENTS.md`, the section goes into `CLAUDE.md`. The section tells agents to run `plyline rules` and follow them when `git config plyline.check` is set in their clone. The rules they get then match the installed version, and the agents of teammates who don't use Plyline skip the section.

`plyline init` commits nothing. While the integration branch lacks the section, `plyline start` copies it from your checkout into the new task's worktree, and that task commits it and brings it to the integration branch, unless its scope leaves it out: then the next task carries it. Agents in task worktrees read the copy on the integration branch. Once the section reaches the branch your checkout pulls, delete the untracked copy `init` left there first, or `git pull` refuses to overwrite it. To leave it out, delete it: a later `plyline init` only updates the section where it already is once a `plyline.*` setting exists (an `init` without `--check` in a new repo sets none, so the next one still counts as the first), and `plyline init --rules` adds it again.

Without the section, put one line in your global agent instructions instead, for example in `~/.claude/CLAUDE.md`:

> In a repo where `git config plyline.check` is set, run `plyline rules` first and follow them.

After that, give your agents tasks; the rules and what each command prints tell them the rest.

## Day to day

Each agent works like this:

```bash
plyline list                                       # who is doing what; stalled tasks; who is merging
plyline start feat/search "Redo search" "search"   # register the task, open its worktree
cd ../<repo>-worktrees/feat-search                  # work here from now on

# ... code, test, commit, push ...
plyline status "writing tests"                     # update the status, at least hourly when there is nothing to push

plyline wait                                       # done: merge once the checks pass on the merge
```

`plyline wait` ends with an exit code that tells the agent what to do next, such as fixing a check that failed on the merge or resolving a conflict. A task that changes risky files, such as CI files or the checks' own scripts, needs a reason from its agent first, and one that loses tests needs your approval, which you give the agent in the conversation or at a terminal with `plyline approve <branch>`. For agents that run while you are away, `plyline init --self-approve` lets the agent's reason stand for your approval, and `plyline deliver` marks those merges `[self-approved]`. See [Commands and settings](docs/commands.md).

When you want to send the integration branch on, ask an agent or run:

```bash
plyline deliver
```

It lists each task merged since the branch forked from the remote's default branch, with its size, title, scope, reason and approval. Above that list it names the ones to read first: commits that reached the branch without `plyline wait`, such as a direct push, merges that ran no check or other checks than yours, and merges that lost tests with your approval or on the agent's reason alone. Merges that change risky files (`[risk]`) or weaken tests in other ways (`[tests]`) come next.

## Ways to use it

| Way | When | For example |
|---|---|---|
| [One agent per task](docs/dispatch.md#one-agent-per-task) | You hand out tasks as you think of them | A terminal per agent, Conductor, Claude Squad |
| [One agent that splits a task among subagents](docs/dispatch.md#one-agent-that-splits-a-task-among-subagents) | A long task has parts that don't depend on each other | Claude Code subagents |
| [From a board](docs/dispatch.md#from-a-board) | You assign issues and the agents run in the background | Multica, which nobody has tried with Plyline yet |
| [Across several repos](docs/multi-repo.md) | A change in one repo can break another | A check that fetches the other repo, or an umbrella repo with submodules |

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

- [Commands and settings](docs/commands.md), with every exit code
- [How it works](docs/how-it-works.md): design choices, comparison with a merge queue and limits
- [Ways to run your agents](docs/dispatch.md): one agent per task, a lead with subagents, or a board
- [Across several repos](docs/multi-repo.md): a check against the other repo, or an umbrella repo
- [CI as a check](docs/ci.md): letting GitHub Actions or GitLab CI decide
- [Server-side guardrails](docs/server-guardrails.md): optional GitHub rulesets, GitLab branch protection and Git `pre-receive` hooks
- [Moving from the scripts](docs/upgrading.md): for repos that ran Plyline's scripts in `plyline/`
- [Status and tests](docs/status.md)

## Status

Early. The `plyline` command is tested with real git repos on Linux and Windows, and has run against a repo on GitHub and one on GitLab; see [Status and tests](docs/status.md).
