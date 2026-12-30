# Status and tests

Part of the [Plyline](../README.md) docs.

Early. The `plyline` command is tested with real git: each test sets up a bare repo as the remote, or a repo with `plyline.remote` set to `.`, and runs the commands in clones and worktrees of it, nothing on the network. CI runs the tests on Ubuntu with Python 3.9 and git 2.31, the oldest versions supported, and on Windows with a recent git, split by `tests/shard.py` into shares that run in parallel. Most tests run both with a remote and in one repo; on Windows, CI runs them with a remote, and in one repo only the main tests of `plyline wait` and those that exist for one repo alone. Another job on each system installs the package and runs `plyline rules`. These run without Textual; the tests in `tests_dashboard/` run last in that job, once the `dashboard` extra is installed. The flow has also run against a test repo on GitHub and on GitLab CE 18.5.

To try the flow with a few agents, use [`playground/`](../playground/).

```bash
python3 -m unittest discover -s tests        # tests of the plyline command; need git, don't touch the network
python3 -m unittest discover -s playground   # playground tests
python3 -m unittest discover -s tests_dashboard   # tests of plyline dashboard; need a Python with textual installed
```

In this repo `plyline wait` hands each merge to CI, as [CI as a check](ci.md) describes. It needs the [GitHub CLI](https://cli.github.com/) (`gh`), logged in:

```bash
plyline init --check "bash scripts/ci-check.sh"
```

`scripts/ci-check.sh` pushes the merge to `plyline-try/<branch>`, waits for the `ci` workflow on it, and deletes the branch. `plyline/beta` then moves to the commit CI ran on, so CI doesn't run again on `plyline/beta`. A merge that changes only `docs/` or `playground/README.md` passes without a run. One that changes `README.md` too, but nothing else, runs only the job on Ubuntu that installs the package. The pull request that sends `plyline/beta` into `main` takes over the result of that commit, as [Releasing](release.md) describes.

CI has no macOS job, and this check runs nothing on your machine. To run the tests of the `plyline` command there in four shares at once:

```bash
seq 4 | xargs -P4 -I{} python3 tests/shard.py {} 4
```
