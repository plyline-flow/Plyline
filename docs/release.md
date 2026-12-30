# Releasing

Part of the [Plyline](../README.md) docs.

A release is a version of `plyline/beta` sent into `main` with a higher `VERSION` in `src/plyline/__init__.py`. The release workflow then tags it `v<VERSION>`, publishes a GitHub release and uploads the package to PyPI, which is where users install it from. The upload uses PyPI's trusted publishing for `release.yml` in the `pypi` environment, so the repo holds no PyPI token.

## Before

When a person asks an agent to release, the agent runs `release/candidate.py` before and `release/smoke.py` after the release itself, and passes on what they printed.

1. `VERSION` is raised, without a `.dev` suffix: the workflow releases whatever `VERSION` reaches `main`. PyPI takes each version once, so a release that went out wrong can only be fixed by a higher one. If users have to do anything by hand to update, [Moving from the scripts](upgrading.md) or the [release notes](#release-notes) say what.
2. CI passed on the `plyline/beta` commit you send. `tests-passed` covers the tests on Ubuntu with Python 3.9 and on Windows, the playground's tests, installing the package, and the tests of `plyline dashboard` with its extra installed. `plyline wait` runs it on each merge before `plyline/beta` moves to it, except a merge that changes only `docs/` or `playground/README.md`. A merge that changes `README.md` too, but nothing else, runs only the Ubuntu job that installs the package. The pull request into `main` runs the tests only when that commit has no such run, or when `main` has changes `plyline/beta` lacks. Otherwise it takes over the result and passes within a minute or two.
3. When the release changes how `plyline` talks to a remote (pushes, fetches, the refs under `refs/plyline/`, the lock), run `release/remote.py` on GitHub and on GitLab. The tests run against a bare repo on disk, so this is the only check of what a real forge does: accept and list the refs under `refs/plyline/`, renew the lock under real latency, and refuse a push to a protected base. It runs eleven scenarios from two clones: start, list and drop, two tasks waiting at once with a conflict, a red check, a risk reason, a lost test approved at a terminal, another merged on its agent's reason with `plyline.selfApprove` on, two clones that share their history of waits and a third that reads it, a check longer than `plyline.turn` with another task queued behind it, an unpushed and a stalled task, `plyline deliver`, and a base the forge protects. It prints PASS or FAIL with the time for each and ends with 0 only when all pass.

   It tests the `plyline` on `PATH`, or the executable `--plyline` names, such as the one `uv tool install` put in a throwaway `UV_TOOL_BIN_DIR`. Each run makes its own base and deliver target, named after the time it started, and touches no other branch. At the end it deletes every branch and ref it made and removes the protection it added, also when a scenario fails. It takes about five minutes on GitHub and two on GitLab, most of it in the slow check.

   On GitHub the repo is `plyline-flow/Plyline-e2e`, or the one `PLYLINE_E2E_GITHUB_REPO` names. `gh` has to be logged in with admin rights on it, to add and delete a ruleset, and git has to push to it over HTTPS, such as through `gh auth setup-git`:

   ```bash
   python3 release/remote.py github --plyline "$UV_TOOL_BIN_DIR/plyline"
   ```

   On GitLab, `gitlab_env.py` starts GitLab CE 18.5 in the Kubernetes namespace `plyline-release` and deletes the namespace afterwards. It needs `kubectl` with `$KUBECONFIG` pointing at a cluster whose NodePorts answer on localhost, such as k3s, and about 8 GiB of memory. `PLYLINE_GITLAB_NAMESPACE` and `PLYLINE_GITLAB_PORT` set another namespace and port. `up` keeps root's token in `~/.cache/plyline-release`, or the folder `PLYLINE_GITLAB_DIR` names, and `down` deletes it:

   ```bash
   python3 release/gitlab_env.py up      # a few minutes
   python3 release/remote.py gitlab --plyline "$UV_TOOL_BIN_DIR/plyline"
   python3 release/gitlab_env.py down
   ```

4. Run `python3 release/candidate.py` in a clone of the repo. It needs git, uv and the network. It checks `origin/plyline/beta`, or the commit you name: `VERSION` must be X.Y.Z, or X.Y.ZrcN for a [release candidate](#release-candidates), above the newest `v*` tag, release candidates included, and not on PyPI yet. A release candidate counts below its release: `0.6.0rc2` comes after `0.6.0rc1` and before `0.6.0`. It then builds the sdist and the wheel from that commit with the builder `release.yml` uses, and checks the description PyPI will show: `setup.py` points the README's relative links at the files as the tag `v<VERSION>` will have them, and each must be pinned to that tag and name a file or folder the commit has. It installs each package with `uv tool install` into a throwaway folder, checks that `plyline --version` and `plyline rules` print the commit's version and `rules.md`, that `plyline dashboard` ends with 8 and says how to install its extra, and runs the commit's tests against the installed wheel's `plyline`, which takes about five minutes. The tests in `tests_dashboard/` run against a second install of the wheel, with the `dashboard` extra. It ends with `pass`, or lists what failed and keeps its files to look at. The tests run against any installed `plyline` the same way when `PLYLINE_EXECUTABLE` holds its path.

## Release notes

The workflow generates the notes of a release from the pull requests since the previous release. Write them by hand instead when readers have to do something the pull request titles don't say, such as moving from the scripts. Put them in `release/notes/v<VERSION>.md` before the release reaches `main`, or before the tag of a release candidate; the workflow publishes that file when it exists. It only reads the file when it creates the release, so a release that is already published keeps its notes: change them with `gh release edit v<VERSION> --notes-file <file>`.

Links in the notes lead from the release page, so make them absolute, pinned to the tag, as for the README. Link `docs/upgrading.md` rather than describe the steps, and add a compare link from the previous release: the generated "Full Changelog" link is wrong when that release isn't an ancestor of the new one.

## Sending it

Open a pull request from `plyline/beta` into `main` and merge it with a merge commit. A squash would make the two branches diverge, and the next release would conflict. `tests-passed` refuses a pull request into `main` with commits `plyline/beta` doesn't have.

## After

Once the release workflow has finished, run `python3 release/smoke.py <VERSION>`. It needs git, gh signed in to GitHub, uv and the network. It installs `plyline==<VERSION>` from PyPI as users do, into a throwaway folder, and retries for up to 10 minutes (`--wait` changes that) because PyPI can take a few minutes to serve a new upload. It checks that `--version` prints that version and `plyline rules` prints `rules.md` as the tag `v<VERSION>` has it, that the tag holds that `VERSION` and that GitHub has the release `v<VERSION>`.

If the upload to PyPI failed, rerun the release workflow: it skips the GitHub release and any file PyPI already has.

## Release candidates

A release candidate puts what `plyline/beta` holds on PyPI for people to try before the release, without changing `plyline/beta` or `main`. Its version is the coming release's with `rc<N>`, such as `0.6.0rc1`. `pip install plyline` and `uv tool install plyline` skip it once a release is on PyPI, and install it only when asked for, such as `uv tool install plyline==0.6.0rc1`. While PyPI has no release yet, both take the newest release candidate. Whoever installed one hears of the release from `plyline list` and `plyline start`, with the command that upgrades to it: `uv tool upgrade` keeps to the version named at the install.

It goes out from a tag on a commit of its own, made on top of `plyline/beta`, that only changes `VERSION`. The commit is on no branch, so `plyline/beta` keeps the coming release's `VERSION`. In a clone of the repo:

```bash
git fetch origin
git worktree add --detach ../plyline-rc origin/plyline/beta
cd ../plyline-rc
# set VERSION = "0.6.0rc1" in src/plyline/__init__.py
git commit -am "Release 0.6.0rc1"
python3 release/candidate.py HEAD
git tag v0.6.0rc1
git push origin v0.6.0rc1
```

Pushing the tag starts the release workflow. It ends with an error, and uploads nothing, unless the tag is `v<VERSION>` of the commit it is on and that `VERSION` is a release candidate; for the same reason, a release candidate's `VERSION` that reaches `main` ends the workflow with an error. It publishes the GitHub release as a pre-release, so the latest release stays the one before, and uploads the package to PyPI as for a release. Then run `python3 release/smoke.py 0.6.0rc1`, which also checks that GitHub shows it as a pre-release, and remove the worktree.

The release that follows the candidates is sent into `main` as usual, with the `VERSION` that `plyline/beta` has.
