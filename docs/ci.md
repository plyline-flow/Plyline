# CI as a check

Part of the [Plyline](../README.md) docs.

A check is any command, so it can hand the merge to CI and wait for the verdict: push the merge commit to a branch your CI runs on, wait for the run, and exit with 0 only if it passed. Use a branch: pushes to `refs/plyline/` trigger no workflow or pipeline.

The lock is held for the whole CI run, so the other tasks wait that long too. A check on your own machine is usually faster; CI as a check pays off when the tests need what only CI has, such as other platforms or secrets.

The two scripts below are examples to copy and adapt. They aren't part of the `plyline` command, and nothing tests them. Both run in the gate worktree, where `HEAD` is the merge being checked, and delete the branch they pushed when they end.

## GitHub Actions

Needs the [GitHub CLI](https://cli.github.com/) (`gh`), logged in. Have the workflow run on pushes to the branches the script pushes:

```yaml
on:
  push:
    branches: ["plyline-try/**"]
```

`scripts/ci-check.sh`:

```bash
#!/usr/bin/env bash
# Pushes the merge plyline is checking to a branch CI runs on, and passes only if that run passes
set -euo pipefail
workflow=ci.yml
branch="plyline-try/$PLYLINE_BRANCH"
sha=$(git rev-parse HEAD)
git push -q --force origin "HEAD:refs/heads/$branch"
trap 'git push -q origin --delete "$branch"' EXIT

# The run shows up a few seconds after the push
run=
for _ in $(seq 60); do
  run=$(gh run list --workflow "$workflow" --branch "$branch" --commit "$sha" --json databaseId --jq '.[0].databaseId')
  [ -n "$run" ] && break
  sleep 5
done
[ -n "$run" ] || { echo "no $workflow run started for $sha on $branch" >&2; exit 1; }
gh run watch "$run" --exit-status --interval 15
```

```bash
plyline init --check "bash scripts/ci-check.sh"
```

## GitLab CI

Needs [`glab`](https://gitlab.com/gitlab-org/cli), logged in, and Python 3 to read its output. GitLab runs a pipeline for every pushed branch unless the `workflow:rules` in `.gitlab-ci.yml` leave `plyline-try/` branches out.

`scripts/ci-check.sh`:

```bash
#!/usr/bin/env bash
# Pushes the merge plyline is checking to a branch CI runs on, and passes only if that pipeline passes
set -euo pipefail
branch="plyline-try/$PLYLINE_BRANCH"
sha=$(git rev-parse HEAD)
git push -q --force origin "HEAD:refs/heads/$branch"
trap 'git push -q origin --delete "$branch"' EXIT

missing=0
while :; do
  status=$(glab api "projects/:fullpath/pipelines?ref=$branch&sha=$sha" |
    python3 -c 'import json, sys; found = json.load(sys.stdin); print(found[0]["status"] if found else "none")')
  case "$status" in
    success) exit 0 ;;
    failed|canceled|skipped) echo "pipeline for $sha on $branch: $status" >&2; exit 1 ;;
    none)
      missing=$((missing + 1))
      [ "$missing" -le 60 ] || { echo "no pipeline started for $sha on $branch" >&2; exit 1; }
      ;;
  esac
  sleep 10
done
```

```bash
plyline init --check "bash scripts/ci-check.sh"
```

## Keep CI from running several times per task

If your CI starts on a push to any branch, such as with `on: push`, one task starts it when `plyline start` makes the branch, before anything changed, again at each push, and once more when the merge reaches the integration branch. With CI as a check there is also the run that decides the merge. `plyline wait` tests every merge anyway, so let CI start only where it adds something.

`plyline init` asks agents to look at this in a repo that has CI. They suggest the change and leave it to you, since others on the repo may count on those runs.

On GitHub, name the branches in each workflow that runs the tests:

```yaml
on:
  push:
    branches: [main]  # with CI as a check: [main, "plyline-try/**"]
  pull_request:
```

On GitLab, do it once for the whole pipeline in `.gitlab-ci.yml`:

```yaml
workflow:
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
    - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
    - if: $CI_COMMIT_BRANCH =~ /^plyline-try\//  # only with CI as a check
```

A task then starts no run, or only the one that decides its merge. Before you change it:

- Look for jobs that run nowhere else, such as integration tests that `plyline.check` leaves out. Add the integration branch, `plyline/beta` by default, to the branches of that workflow, and they run once per merge, after it.
- If tags start your CI, for example to publish a release, keep that: add `tags: ["v*"]` under `push` on GitHub, or a rule `- if: $CI_COMMIT_TAG` on GitLab. Both examples leave tags out.
- Teammates who push a branch without a pull or merge request no longer get a run. If they need it, start agents' branches with a prefix, such as `agent/`, and leave out only those and the integration branch: `branches-ignore: ["agent/**", "plyline/**"]` instead of `branches` on GitHub, or the rule `- if: $CI_COMMIT_BRANCH =~ /^(agent|plyline)\//` with `when: never` on GitLab, before a last rule `- when: always`.
- A pull request from the integration branch into `main` runs CI again at every merge while it is open. Open it when you are ready to send the work on.

## Notes

- The scripts push to `origin`. If your `plyline.remote` is another remote, change it there too; with `plyline.remote` set to `.` there is no CI to push to.
- `scripts/ci-check.sh` is a file the check command names, so a task that changes it needs a reason before it merges, like a change to the CI files themselves.
- If a script or workflow decides from the changed files what to run, compare the commit with the integration branch: `git diff "$PLYLINE_BASE_SHA" HEAD` in the check script, or `git diff "$(git merge-base HEAD origin/plyline/beta)" HEAD` in CI, with enough history fetched. `HEAD^1` shows only the last task when `plyline.batch` is on and several are checked together, so what the others need would be skipped.
- When the lock is lost during the run, Plyline kills the script and everything it started, so its `trap` doesn't run and the branch stays. The task's next try pushes over it and deletes it when it ends; branches of tasks that never try again, you delete by hand.
- Both scripts give up after about five minutes with no run or pipeline for the commit, for example when the workflow doesn't run on those branches.
