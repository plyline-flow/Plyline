# Across several repos

Part of the [Plyline](../README.md) docs.

Plyline works on one repo at a time: the tasks, the lock and the integration branch all live in that repo's refs. When a change in one repo can break another, the checks have to cover both. If the repos can become one, merge them, and Plyline needs nothing more. Otherwise there are two ways, both tried on git 2.53 with two small repos: `lib`, and `app`, which imports it.

## Check against the other repo's integration branch

A check is any command, so it can fetch the other repo's integration branch and test the merge with it. In `app`:

```sh
#!/bin/sh
# Tests this merge with lib's integration branch
set -e
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
git clone -q --depth 1 --branch beta "$LIB_URL" "$dir/lib"
PYTHONPATH="$dir/lib" python3 -m unittest discover -s .
```

Save it as `scripts/check.sh` and set it with `plyline init --check "sh scripts/check.sh"`. The command names the script, so a task that changes it [needs a reason](commands.md#reasons-and-approvals).

- Set such a check in both repos. With the check only in `app`, a task in `lib` that broke `app` merged in `lib`, and the next task in `app`, which had only added a README, ended with 2. Once `lib`'s check also ran `app`'s tests from `app`'s integration branch, the task in `lib` ended with 2 and stayed out.
- With the check in both repos, a change that needs both at once can't merge in either one first. Make it in steps that each pass: `lib` adds the new behavior next to the old, `app` moves to it, and `lib` removes the old.
- Each repo has its own lock. A merge in `lib` and a merge in `app` can run at the same moment, each tested with the other repo's earlier commit.
- Each repo is delivered on its own. Nothing records which commit of `lib` a merge in `app` was tested with, unless the check prints it into its log.

## An umbrella repo

A third repo holds the others as git submodules, each pinned to a commit, and Plyline runs in that repo. A task moves one or more of the pins. The check fetches the pinned commits and runs every repo's tests on them:

```sh
#!/bin/sh
set -e
git submodule update --init
PYTHONPATH=lib python3 -m unittest discover -s lib
PYTHONPATH=lib python3 -m unittest discover -s app
```

The umbrella's integration branch then always names a set of commits that passed together, and `plyline deliver` lists each task that moved a pin.

- A change that needs both repos lands as one merge. A task that moved only `lib`'s pin to a commit that broke `app` ended with 2. A task that moved both pins merged.
- A new task worktree has empty submodule folders. The agent runs `git submodule update --init` in it before it starts. The gate worktree starts empty too, which is why the check runs the same command.
- `git worktree remove <worktree>`, which `plyline wait` tells an agent to run after its task merged, refuses a worktree that holds submodules: `fatal: working trees containing submodules cannot be moved or removed`. Running `git submodule deinit --all` first doesn't change that. `git worktree remove --force <worktree>` removes it, along with any file in it that isn't committed. Tell your agents in the umbrella's `AGENTS.md` to use it there.
- The umbrella tests only the commits a task pins. Work inside `lib` and `app` reaches their own branches by their own process, which can be Plyline as well, and reaches the umbrella when a task moves the pin.
- Sending a set on means sending each repo's pinned commit on in that repo. Like [delivery](how-it-works.md#design-choices) in one repo, that is left to your team.
