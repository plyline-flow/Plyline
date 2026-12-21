# Moving from the scripts

Part of the [Plyline](../README.md) docs.

Up to version 0.5.0, Plyline was a set of scripts copied into a repo's `plyline/` folder. They ran the flow on pull requests, with GitHub or GitLab branch rules and auto-merge doing the merging and CI as the check. Version 0.6.0 replaced them with the `plyline` command, which needs only git.

A repo can keep the scripts it has: they don't depend on this repo and keep working. `plyline/start.py` will announce 0.6.0, but `plyline/update.py` refuses it, since it no longer has scripts to install. The docs of 0.5.0 are at [the v0.5.0 tag](https://github.com/plyline-flow/Plyline/tree/v0.5.0).

## What replaced each script

| 0.5.0 | Now |
|---|---|
| `start.py` | `plyline start`, and `plyline list` to see who is working on what. Both announce a newer release, as `start.py` did |
| `wait.py` | `plyline wait`, with its own [exit codes](commands.md#exit-codes) |
| `pr-line.py` | `plyline status` |
| `risk.py` | Built into `plyline wait` and `plyline deliver` |
| `promote.py` | `plyline deliver` lists what the integration branch brings; you open the pull request into `main` yourself |
| `hotfix.py` | Your own pull request into `main`, then [Bringing in a fix made on main](commands.md#bringing-in-a-fix-made-on-main) |
| `setup.py` | Steps 2 to 4 below, and `plyline init` |
| `update.py` | `uv tool upgrade plyline` or `pipx upgrade plyline` |
| `watch.py` | None: `plyline list` marks a stalled task, but nothing opens an issue |
| Handling a red integration branch, `FROM_TIP` | None: the integration branch moves only to a merge that passed, so it isn't red because of a task |

## Moving a repo over

The scripts' branch rules keep everyone off the integration branch, `plyline wait` included, so the two can't run on one branch. In the repo:

1. Let open Plyline PRs finish with `plyline/wait.py`, or close them.
2. Delete the ruleset `plyline-base: <base>`, or `moirai-base` from Moirai (Settings, Rules, Rulesets). On GitLab, unprotect the integration branch, or allow pushes to it. Do this before your first `plyline wait`: with the ruleset in place, `plyline wait` ends with 8 because the remote refuses its push, but only after it ran the checks, which can take minutes.
3. Undo the repo settings `setup.py` turned on, unless something else needs them: auto-merge, and "Automatically delete head branches". Turn the second off in any case: the ruleset deleted in step 2 was what kept a pull request from the integration branch into `main` from deleting the integration branch when it merges. On GitLab, `setup.py` set "Merge commit with semi-linear history", "Pipelines must succeed" and "Enable 'Delete source branch' option by default"; turn the last one off for the same reason.
4. Keep the ruleset `plyline-prod: <prod>` if you want `main` protected, and give it a name of your own: it already requires a pull request that passes the check and merges with a merge commit, and keeps `main` from being deleted or force-pushed. Otherwise delete it too. Leave the integration branch without a ruleset: `plyline wait` pushes to it.
5. [Install](../README.md#install) the `plyline` command, then start the task that makes the rest of the move, so it reaches the integration branch through the checks. `start` needs no check yet, and `--base` names the integration branch you used, which `init` hasn't set:

   ```bash
   plyline start --base <base> drop-scripts "Move to the plyline command" "plyline/ folder, agent rules"
   cd <the worktree it printed>
   ```

6. In that worktree, set the checks and delete the scripts:

   ```bash
   plyline init --base <base> --check "<command>"
   git rm -r plyline            # and the watch workflow, if there is one
   ```

   - `init` writes the settings into git config, which your clone and its worktrees share. It also rewrites the section between `<!-- plyline:start -->` and `<!-- plyline:end -->` in `AGENTS.md` and `CLAUDE.md` with its own, shorter one, in the worktree's copies of the files, so your clone stays as it was. It writes the section into both files unless `CLAUDE.md` imports `@AGENTS.md`, so a repo with both and no import gets it twice.
   - A check runs in a worktree Plyline keeps for the integration branch, so a CI job that creates a venv or runs `npm ci` becomes a check that does that too, installing only when dependencies changed: see [Checks](commands.md#checks). Path filters don't carry over. The check runs in full for every task, so a docs-only task also runs the suites CI skipped for it. A suite that CI ran on every pull request into the integration branch runs before a merge only if the check includes it. Keep the CI job: it can stay as a check on pull requests into `main`, or the check can hand the merge to it, see [CI as a check](ci.md).

   Then search the repo for `plyline/`: `AGENTS.md`, `CLAUDE.md`, the README and contributing docs may name scripts such as `plyline/promote.py` or `plyline/wait.py` in the repo's own workflow, and CI files or `.gitignore` may name the folder. Point each at the command in the table above, or remove it. (`plyline/beta`, the default integration branch, matches too.) Commit, push and run `plyline wait`. Deleting a workflow file is a change to a risky path, so `plyline wait` may end with 11 until `plyline status --risk` records why: see [Reasons and approvals](commands.md#reasons-and-approvals).
7. [Tell your agents](../README.md#tell-your-agents): the section from step 6 is what they read once it is on the integration branch.

`plyline wait` ends with a merge commit on the integration branch, as the scripts did, so `main` can keep receiving that branch the way it did.

Until the integration branch next goes into `main`, `plyline deliver` marks the merges the scripts made on it `[without plyline wait]`, because no `plyline wait` checked them. They passed CI on their pull requests, so you can deliver them as before. Once that branch is in `main`, `plyline deliver` no longer lists them.
