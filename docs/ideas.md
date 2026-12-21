# Future ideas (parked)

These are candidate improvements that fit Plyline's pure-Git, zero-infrastructure model. They are intentionally parked until their trigger condition shows up in real use.

---

## 1. Show touched paths and overlap warnings in `plyline list`

**Trigger:** Running 4+ agents in parallel in the same repo starts causing frequent merge conflicts (`exit 5`) or collisions on shared files (such as `cli.py`, shared types, or numbered database migrations).

**Why ground-truth diffs instead of declared `--paths`:**
Upfront path declarations at `plyline start` are guesswork—agents often discover shared files mid-task or over-declare whole directories, turning warnings into noise. Meanwhile, `plyline list` (`src/plyline/tasks.py`) already fetches every active task's `refs/heads/<branch>` in a single fetch.

**Pure-Git sketch:**
- Also fetch the integration branch (`refs/heads/<base>`) during `plyline list`.
- For each active task, compute the files it actually modified since forking from `<base>` via `git diff --name-only <base>...<branch>`.
- Display a compact path summary (e.g., top directories or first N files) per task, and flag tasks whose touched files overlap with another active task targeting the same integration branch (e.g., `[overlaps: feat/other]`).
- Keep it a soft warning: agents reading `plyline list` before starting or mid-task can avoid colliding files without introducing hard file locks.

**Tradeoffs / edge cases to check:**
- Only pushed commits are visible to other agents (aligns with the existing rule to commit and push after each working step).
- Tasks with no commits yet show no touched files.
- Keep output concise so `plyline list` stays readable when a task touches dozens of files.

---

## 2. Pure-Git Batch + Bisect merge queue

**Trigger:** High concurrency (6+ agents finishing around the same time) combined with slow checks (3–5+ minutes, such as remote CI via `docs/ci.md`), where strict one-at-a-time locking leads to long waits or `exit 4` timeouts.

**Inspiration:** Rust's `bors` rollups and Kubernetes Prow `Tide` batch testing—reducing N check runs to 1 when a batch is green, and ~`1 + ceil(log2 N)` when one task breaks.

**Pure-Git sketch:**
- When `plyline wait` finishes vetting a task and enters the lock queue, record a `ready: <head-sha>` field (and check digest) on `refs/plyline/work/<branch>` so the current lock holder can discover waiting tasks.
- When a `wait` acquires `refs/plyline/lock/<base>` (with batching enabled, e.g. `plyline.batch = true` or a max batch size):
  1. Collect up to `N` waiting `ready` tasks targeting the same `<base>` whose risk reasons/approvals are valid and whose checks match.
  2. In `_gate`, chain them onto `<base>` as individual **two-parent merge commits** (preserving `plyline deliver`'s first-parent listing and single-task `git revert -m 1`), skipping any task that hits a textual conflict (leaving it for its own agent to resolve).
  3. Run the checks once on the combined tip.
  4. **If checks pass:** land the new `<base>` tip and delete the lock plus all batched tasks' branches, work records, and approvals in a single atomic `--force-with-lease` push.
     - Note: `Waiter.gone()` in `src/plyline/wait.py` already detects when a waiting task's commit is an ancestor of `<base>` and exits `0`, so the other waiting processes finish cleanly without extra coordination.
  5. **If checks fail:** bisect the batch in `_gate` to isolate the failing task(s), land the largest passing subset, and leave failing tasks untouched on their branches so their own `plyline wait` runs report `exit 2` with failure logs.

**Tradeoffs / edge cases to check:**
- **Multi-machine heterogeneity:** Batching runs the lock holder's local `plyline.check` against other tasks' code; safest when all agents share the same machine or delegate checks to remote CI (`docs/ci.md`).
- **Lock duration during bisect:** Bisecting a failing batch holds the lock for multiple check rounds; lock heartbeat renewals already keep the lock alive, and `plyline.timeout` bounds total wait time.
- **Partial re-vetting:** Each batched task must still be vetted against `<base>` (reason + approval digest) before inclusion so an unapproved task can never piggyback on a batch.

---

## Explicit non-goals

Kept out intentionally to preserve Plyline's simplicity and zero-infrastructure footprint:

- **Built-in agent orchestration or watchdog daemons** (e.g., spawning or restarting agents): Plyline stays dispatch-agnostic (`docs/dispatch.md`).
- **External databases or coordination servers** (Redis, Postgres, Dolt): all shared state stays in Git refs.
- **Speculative merge trees / out-of-order landing:** overkill for client-side Git; Batch + Bisect captures most of the throughput gain at a fraction of the complexity.
- **Rewriting `plyline/beta` to drop individual tasks:** breaks active worktrees and leases; single-task undo remains `git revert -m 1` as a normal task (`docs/commands.md#undoing-a-task`).
