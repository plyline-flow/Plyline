#!/usr/bin/env bash
# The check plyline wait runs in this repo. It pushes the merge being checked to a branch CI runs on and passes
# only if that run passes. plyline/beta then moves to the commit CI ran on, so CI doesn't run again after the merge
set -euo pipefail
workflow=ci.yml
branch="plyline-try/$PLYLINE_BRANCH"
sha=$(git rev-parse HEAD)

# Nothing the tests, the package or `plyline rules` read. README.md is not excluded because setup.py makes it the
# package's readme, which `pip install .` reads
if git diff --quiet "$PLYLINE_BASE_SHA" "$sha" -- . ':(exclude)docs' ':(exclude)playground/README.md'; then
  echo "The merge changes only docs: no CI run"
  exit 0
fi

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

if ! gh run watch "$run" --exit-status --interval 15; then
  # plyline wait prints the end of this output, so the failed steps and the link come last
  gh run view "$run" --log-failed | tail -n 15
  gh run view "$run" --json url --jq .url
  exit 1
fi
