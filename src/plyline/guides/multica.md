# Multica

## Set up Multica

1. Link the clone to the Multica project as a local directory in worktree mode, which shares the clone's `plyline.*` settings. `multica daemon status --output json` prints the daemon's id:

       multica project resource add <project id> --type local_directory --local-path <absolute path of the clone> --daemon-id <daemon id> --execution-mode worktree

   A repo linked by Git URL has none of those settings. There, have the project's description tell agents to run `plyline init` with `--base` and `--check` right after `multica repo checkout`. The text to use is in https://github.com/plyline-flow/Plyline/blob/main/docs/dispatch.md#by-git-url
2. Add this line to the agent's instructions in Multica:

       If `git config plyline.check` prints anything in the repo, it merges through Plyline: before anything else there, run `plyline rules` and `plyline guide multica`, and follow both.

## When you hand out issues

An issue created with `--blocked-by` starts once the issue it waits for is `done`. `in_review` doesn't count. Leave the move to `done` to a person, and tell them which issues wait for it.

## When an issue started you

- Plyline delivers the work, not the `agent/...` branch this run started on. Commit only in the worktree `plyline start` opens, and never copy that work onto the `agent/...` branch: leaving it without commits is correct here.
- Run `plyline wait` as a background command with the longest timeout your tool allows, and end the run only after it has reported back.
- If it says a person has to approve the task, leave out `--for-approval`. Ask on the issue, listing the tests, the branch and the digest, and end the run: the answer starts a new one. Once a member of the workspace says yes there, record it with `plyline approve <branch> --digest <digest>` and run `plyline wait` again.
- Before you end the run, comment on the issue with the line `plyline wait` printed, such as "merged into plyline/beta as <commit>", and move the issue to `in_review`, never to `done`. If it did not merge, say so and why, and do not move it to `in_review`.
