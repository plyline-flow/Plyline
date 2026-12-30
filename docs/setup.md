# Installing and setting up

Part of the [Plyline](../README.md) docs.

The [README](../README.md#install) has the steps most repos need. This page has the rest.

## Installing and upgrading

To try what is on `plyline/beta` before it is released, install from git instead: `uv tool install git+https://github.com/plyline-flow/Plyline@plyline/beta`.

Installing from PyPI over a `plyline` you installed from git leaves the git version in place: uv keeps it because it already counts as `plyline`, and pipx says it is already installed. To move to the release, reinstall it: `uv tool install --reinstall plyline`, or `pipx uninstall plyline` and then `pipx install plyline`.

To upgrade, run `uv tool upgrade plyline` or `pipx upgrade plyline`. `plyline list` and `plyline start` print a line when PyPI has a newer release than the one installed. They look it up at most once a day, and without a network they print nothing. To pin a version, turn the lookup off with `git config --global plyline.updateCheck false`.

### Installing the dashboard

[`plyline dashboard`](dashboard.md) needs a few more Python packages, which come with the `dashboard` extra. Installing just `plyline` adds none of them, and every other command works without them. Use the line for whatever you install Plyline with:

```bash
uv tool install "plyline[dashboard]"
pipx install --force "plyline[dashboard]"
python -m pip install --upgrade "plyline[dashboard]"
```

If `uv` warns that `plyline` doesn't have an extra named `dashboard`, it kept an installed version from before the dashboard. Run `uv tool upgrade plyline`, which then adds the extra too.

To try the dashboard from `plyline/beta` before it is released: `uv tool install "plyline[dashboard] @ git+https://github.com/plyline-flow/Plyline@plyline/beta"`.

## The integration branch

The integration branch is `plyline/beta` unless you pick another with `--base`. The default has a name of its own so that it doesn't collide with a `beta` the rest of your team uses. Don't pick a branch people push to without Plyline: their commits would reach it unchecked. In a repo with no commits, make the first commit and then create the integration branch with `git branch plyline/beta`.

`plyline init` looks the integration branch up on the remote and warns, with the command that creates it, when it isn't there yet.

Agents in worktrees of one clone with no remote can keep everything in the repo itself with `plyline init --remote .`.

## The checks

In a new repo the check often needs something the integration branch doesn't have yet, such as a Makefile, a script or a test runner config. Until a task brings it, the check fails on every merge, so no task can merge. Land it first, in a task of its own, then start the others. `plyline wait` points this out when a check fails before anything has merged through it, or when the check command isn't found.

A repo with no tests yet can start with `plyline init --no-check`: tasks then merge one at a time without anything testing them, and each merge is marked as unchecked; see [Merging without checks](commands.md#merging-without-checks). The checks run on the merge, in a worktree Plyline keeps on your machine. To have CI decide instead, see [CI as a check](ci.md). If the repo has CI that starts on every push, each task starts it several times: see [how to keep it from doing so](ci.md#keep-ci-from-running-several-times-per-task). [Commands and settings](commands.md) lists every setting.

## Tell your agents

`plyline rules` prints the rules agents follow. The first `plyline init` in a repo adds a short section to `AGENTS.md` and `CLAUDE.md`, whichever the repo has, or creates `AGENTS.md` when it has neither. It leaves a `CLAUDE.md` that imports `@AGENTS.md` alone when `AGENTS.md` exists; without that import, Claude Code reads only `CLAUDE.md` when both exist. If there is no `AGENTS.md`, the section goes into `CLAUDE.md`. The section tells agents to run `plyline rules` and follow them when `git config plyline.check` is set in their clone. The rules they get then match the installed version, and the agents of teammates who don't use Plyline skip the section.

`plyline init` commits nothing. While the integration branch lacks the section, `plyline start` copies it from your checkout into the new task's worktree, and that task commits it and brings it to the integration branch, unless its scope leaves it out: then the next task carries it. Agents in task worktrees read the copy on the integration branch. Once the section reaches the branch your checkout pulls, delete the untracked copy `init` left there first, or `git pull` refuses to overwrite it. To leave it out, delete it: a later `plyline init` only updates the section where it already is once a `plyline.*` setting exists (an `init` without `--check` in a new repo sets none, so the next one still counts as the first), and `plyline init --rules` adds it again.

Without the section, put one line in your global agent instructions instead, for example in `~/.claude/CLAUDE.md`:

> In a repo where `git config plyline.check` is set, run `plyline rules` first and follow them.
