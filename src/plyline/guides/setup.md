# Plyline with a tool that starts the agents

The tool starts the agents, Plyline merges their work. "Set up" is for whoever connects the two, once per clone. If the tool started you to work on a task, skip every "Set up" part.

`<integration branch>` stands for what `git config plyline.base` prints, and `<remote>` for what `git config plyline.remote` prints, or `origin` if it prints nothing. If the remote is `.`, skip each `git fetch` and put `<integration branch>` where a command says `FETCH_HEAD`.

## Set up Plyline

Do these before you hand out any task:

1. If `git config plyline.check` prints nothing, run `plyline init --check "<test command>"`. If only `git config plyline.base` prints nothing, run `plyline init` without `--check`. Keep the default integration branch, `plyline/beta`, unless the person named another one for `--base`. Never pick a branch they release from, such as main, on your own: tasks merge before a person has looked at them.
2. If init says the integration branch doesn't exist, create it with the command init prints.
3. Check that `AGENTS.md` or `CLAUDE.md` on the integration branch has the section that starts with `<!-- plyline:start -->`. These tools open worktrees from that branch, and without the section an agent there doesn't know about Plyline:

       git fetch <remote> <integration branch>
       git grep "plyline:start" FETCH_HEAD -- AGENTS.md CLAUDE.md

   If that finds nothing, merge the section with a Plyline task of your own: run `plyline start`, which copies the section into the worktree it prints, then commit, push and run `plyline wait` there. If the worktree doesn't have the section either, run `plyline init --rules` in it before you commit.

   After the merge, keep the section in the clone's own `AGENTS.md` or `CLAUDE.md`, even if the file is untracked: agents that start in the clone, such as a lead, read that copy. What init prints about deleting or undoing it is for later, right before a pull that brings the section to the branch checked out there.
