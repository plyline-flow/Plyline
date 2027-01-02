# Gas Town

Tried with gt 1.2.1 and bd 1.0.4. If you are a polecat, only the directive in step 5 is for you.

## Set up Gas Town

1. Add the repo as a rig on the integration branch. A repo on this machine needs a `file://` URL:

       gt rig add <rig> <git url> --branch <integration branch>

2. Give the rig the clone's settings. Every polecat reads them from the repo they share:

       git -C <town>/<rig>/.repo.git config plyline.check "<test command>"
       git -C <town>/<rig>/.repo.git config plyline.base <integration branch>

3. `plyline wait` stops in a shallow repo. If `git -C <town>/<rig>/.repo.git rev-parse --is-shallow-repository` prints true, run `git -C <town>/<rig>/.repo.git fetch --unshallow`.
4. Gas Town writes files of its own into each worktree, and `gt done` refuses to finish while they look like uncommitted work. Add these lines to `<town>/<rig>/.repo.git/info/exclude`, which covers only files the repo doesn't track:

       .beads/
       .claude/
       .runtime/
       CLAUDE.md

5. Write this to `<town>/<rig>/directives/polecat.md`:

```text
This repo merges through Plyline, not through the Refinery. `no_merge: true` on a bead only keeps the Refinery out: you still merge the work yourself. Run `plyline rules` first and follow it; working in the worktree `plyline start` opens is allowed here. Run `gt done` from your own worktree only after `plyline wait` has printed that the task merged. Your polecat branch stays without commits, which is correct here.
```

## When you hand out beads

- Put the line `no_merge: true` in the bead's description, then run `gt sling <bead> <rig> --no-merge --hook-raw-bead`. That keeps the Refinery from merging and leaves out the default formula, whose last steps contradict Plyline.
- Make a bead that needs another one depend on it with `bd dep add <later> <earlier>`, and sling it only once the earlier one is closed.
