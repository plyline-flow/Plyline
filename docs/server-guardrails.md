# Server-side guardrails

Part of the [Plyline](../README.md) docs.

Plyline runs on the agent's machine with the agent's credentials and touches no repository settings. Nothing on the client stops a process from pushing straight to the integration branch, skipping `plyline wait`, or weakening checks—only `plyline deliver` flags those commits after the fact.

Teams that want hard enforcement on the remote can layer server-side rules on top without changing how Plyline works. The goal is two-fold:

1. **Keep `main` protected** so agent credentials can never push or merge straight into it; only a person (or a reviewed pull request from the integration branch) moves `main`.
2. **Constrain the integration branch** (`plyline/beta` by default) against force-pushes, deletions, and non-Plyline commits, while still allowing `plyline wait` to push directly to it.

> [!IMPORTANT]
> Do not turn on "Require a pull request before merging" on the integration branch itself: `plyline wait` pushes merge commits directly to the integration branch and stops with exit code 8 if the remote blocks direct pushes. Put the pull-request rule on `main`, not on `plyline/beta`.

## GitHub Rulesets

Create two rulesets under **Settings → Rules → Rulesets** (or import the JSON below via the GitHub API).

### 1. Protect `main` (human delivery gate)

- **Target branches:** Default branch (`main`)
- **Rules:**
  - Restrict deletions
  - Block force pushes
  - Require a pull request before merging (with at least 1 approval, and "Require review from Code Owners" if you use `CODEOWNERS`)
  - Require status checks to pass before merging (your CI workflow)

Pair this with a `.github/CODEOWNERS` entry covering CI and test configs so any change to them needs an explicit owner review when `plyline/beta` is delivered to `main`:

```text
/.github/              @your-org/maintainers
/scripts/ci-check.sh   @your-org/maintainers
**/pytest.ini          @your-org/maintainers
**/conftest.py         @your-org/maintainers
**/jest.config.*       @your-org/maintainers
**/vitest.config.*     @your-org/maintainers
```

If agents authenticate with a dedicated fine-grained personal access token or GitHub App, omit the `Workflows: write` permission so the remote refuses any push that modifies `.github/workflows/`.

### 2. Constrain `plyline/beta` (allow `plyline wait`, block history rewrites)

A minimal ruleset for `plyline/beta` that works with `plyline wait`:

```json
{
  "name": "plyline-integration",
  "target": "branch",
  "enforcement": "active",
  "conditions": {
    "ref_name": {
      "include": ["refs/heads/plyline/beta"],
      "exclude": []
    }
  },
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    {
      "type": "commit_message_pattern",
      "parameters": {
        "name": "Plyline merge subject",
        "operator": "regex",
        "pattern": "^Merge .+ into plyline/beta\\n",
        "negate": false
      }
    }
  ]
}
```

> [!NOTE]
> GitHub's `commit_message_pattern` rule checks every commit in a push, including the individual commits inside a task branch when they are first introduced to the integration branch. If your agents make normal feature commits on their task branches (which do not start with `Merge ...`), omit `commit_message_pattern` on GitHub and keep only `deletion` and `non_fast_forward`, or enforce merge-only first-parent pushes via a `pre-receive` hook (below) or GitHub Actions on `plyline/beta`.

## GitLab Protected Branches

Under **Settings → Repository → Protected branches**:

- **`main`:** Allowed to merge: Maintainers; Allowed to push and merge: No one; Allow force push: Off.
- **`plyline/beta`:** Allowed to push and merge: Developers + Maintainers (or the agent bot role); Allow force push: Off.

To verify that checks actually ran on the server rather than trusting local check output, combine this with [CI as a check](ci.md) so `plyline wait` waits for GitLab CI on `plyline-try/<branch>` before moving `plyline/beta`.

## Self-hosted Git `pre-receive` hook

On a bare Git server (or GitLab/GitHub Enterprise Server custom hooks), a `pre-receive` hook can enforce the exact structural invariant that `plyline deliver` checks on the first-parent line of `plyline/beta`:

- No deletion and no non-fast-forward update to `refs/heads/plyline/beta`.
- Every new first-parent commit on `refs/heads/plyline/beta` must be a two-parent merge commit whose subject matches `Merge <branch> into <base>` and whose body carries at least one `check: ` line.

Save as `hooks/pre-receive` (executable) on the bare remote:

```sh
#!/bin/sh
# Enforce Plyline's integration branch invariants on the server.
# Adapts BASE to your plyline.base setting (default: plyline/beta).
set -eu

BASE="${PLYLINE_GUARD_BASE:-plyline/beta}"
TARGET="refs/heads/$BASE"
ZERO="0000000000000000000000000000000000000000"

while read -r old new ref; do
    [ "$ref" = "$TARGET" ] || continue

    if [ "$new" = "$ZERO" ]; then
        echo "plyline guard: deleting $BASE is not allowed" >&2
        exit 1
    fi

    if [ "$old" != "$ZERO" ] && ! git merge-base --is-ancestor "$old" "$new"; then
        echo "plyline guard: force-pushing $BASE is not allowed" >&2
        exit 1
    fi

    range="$new"
    [ "$old" != "$ZERO" ] && range="$old..$new"

    for commit in $(git rev-list --first-parent "$range"); do
        parents=$(git rev-list --parents -n 1 "$commit" | wc -w)
        # rev-list --parents prints: <commit> <parent1> <parent2> (3 words for a 2-parent merge)
        if [ "$parents" -ne 3 ]; then
            echo "plyline guard: $commit on $BASE is not a 2-parent merge; use plyline wait" >&2
            exit 1
        fi

        subject=$(git log -1 --format=%s "$commit")
        case "$subject" in
            "Merge "*" into $BASE") ;;
            *)
                echo "plyline guard: $commit subject must be 'Merge <branch> into $BASE'" >&2
                exit 1
                ;;
        esac

        if ! git log -1 --format=%b "$commit" | grep -q '^check: '; then
            echo "plyline guard: $commit on $BASE has no 'check:' record; use plyline wait" >&2
            exit 1
        fi
    done
done
```

## What server-side rules can and cannot enforce

| Invariant | Client rules (`plyline`) | Server-side guardrails |
|---|---|---|
| Agents cannot push or merge directly to `main` | Soft (rules only) | **Hard** (branch protection / ruleset on `main`) |
| Agents cannot force-push or delete `plyline/beta` | Soft (rules only) | **Hard** (block force-push and deletion) |
| Agents cannot edit `.github/workflows/` | Flagged in `wait` & `deliver` | **Hard** (token without `workflows` scope + `CODEOWNERS`) |
| Every commit on `plyline/beta` is a Plyline-shaped merge | Flagged as `[without plyline wait]` in `deliver` | **Hard** (with `pre-receive` hook) |
| Checks actually ran in a trusted environment | Local checks run on the agent's machine | **Hard** when combined with [CI as a check](ci.md) + required CI checks on `main` |

Note that a `pre-receive` hook alone still trusts the `check:` trailer written by the client; for untrusted or fully unattended agents, pair protected `main` with CI required status checks so no code reaches `main` without remote CI passing on the final tree.
