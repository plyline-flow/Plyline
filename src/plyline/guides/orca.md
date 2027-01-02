# Orca

The command is `orca-ide` on Linux and `orca` elsewhere. If you are a worker, follow your task spec: the rest is for the lead.

## Set up Orca

Orca hides the worktrees Plyline makes. Find the repo's id with `orca-ide repo list --json`, then show them:

    orca-ide repo set --repo id:<repo id> --external-worktree-visibility show

## When you are the lead

- Use Orca's orchestration skill, one task per part. Start every worker with `--worktree current`: it opens its own worktree with `plyline start`. Make a part that needs another one depend on it with `--deps`.
- The workers you start are your subagents in the Plyline rules. What those rules say to tell the person, a worker tells you, and you pass it on. Only the person's own yes approves lost tests: show them the tests the worker lists, and once they say yes, record it with `plyline approve <branch> --digest <digest>`.
- Review each task before it merges: when a worker asks, run `git fetch <remote> <integration branch>`, read `git diff FETCH_HEAD...<commit>`, then reply with what to fix, or with `plyline wait --head <commit>`.
- Leave Orca's pull request and merge buttons alone.
- End each task spec with this text, with the integration branch filled in:

```text
This repo merges through Plyline into <integration branch>. Run `plyline rules` first, then `plyline start`, and commit only in the worktree it prints. When the work is done and tested, push, `ask` your coordinator to review the commit, naming its full hash, and end your turn. When the answer releases a commit, run the `plyline wait --head <commit>` it gives you in the background. Send worker_done only after it prints that the task merged, because worker_done starts the tasks that depend on yours. If it ends any other way, `ask` with its output instead.
```
