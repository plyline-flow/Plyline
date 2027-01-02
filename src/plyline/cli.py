"""plyline <command>: the one entry point, the same on Linux, macOS and Windows"""
import argparse
import re
import sys
from importlib import resources
from pathlib import Path

from . import VERSION, agent_section, approval, deliver, hook, settings as settings_module, stats, tasks, update, wait
from .errors import Stop
from .git import Git, GitError
from .guard import invalid_checks

# Exit code for anything plyline itself can't do, so an agent never mistakes it for a red check (2)
FAILED = 8
CI_DOCS = "https://github.com/plyline-flow/Plyline/blob/main/docs/ci.md#keep-ci-from-running-several-times-per-task"
GUIDES = ("orca", "multica", "gastown")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(f"plyline: {message}", file=sys.stderr)
        raise SystemExit(FAILED)


def commit_id(text):
    """Only an id: a name such as HEAD would follow the branch to commits made after the one that was meant"""
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", text):
        raise argparse.ArgumentTypeError(f"{text!r} isn't a commit id: give 7 or more hex digits of it")
    return text.lower()


def day_count(text):
    if not re.fullmatch(r"[1-9][0-9]{0,4}", text):
        raise argparse.ArgumentTypeError(f"{text!r} isn't a number of days from 1 to 99999")
    return int(text)


def build_parser():
    parser = Parser(prog="plyline", description="Several agents, one integration branch, one merge at a time.",
                    epilog="If Orca, Multica or Gas Town starts your agents, plyline guide <tool> prints how to set it"
                           " up and work with it.")
    parser.add_argument("--version", action="version", version=f"plyline {VERSION}")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)

    init = commands.add_parser("init", help="write this repo's settings into git config")
    init.add_argument("--base", help="the integration branch tasks merge into")
    checks = init.add_mutually_exclusive_group()
    checks.add_argument("--check", action="append", default=[], help="a command the merge must pass; repeat for more")
    checks.add_argument("--no-check", action="store_true",
                        help="merge without checks; each merge records that, and deliver marks it [no check]")
    approvals = init.add_mutually_exclusive_group()
    approvals.add_argument("--self-approve", action="store_true",
                           help="let an agent's reason for lost tests stand for a person's approval; deliver marks"
                                " each such merge [self-approved]")
    approvals.add_argument("--no-self-approve", action="store_true",
                           help="have a person approve lost tests again, as by default")
    sharing = init.add_mutually_exclusive_group()
    sharing.add_argument("--share-history", action="store_true",
                         help="send this clone's history of waits to the remote, for plyline stats --all anywhere")
    sharing.add_argument("--no-share-history", action="store_true", help="keep it on this machine again, as by default")
    batching = init.add_mutually_exclusive_group()
    batching.add_argument("--batch", action="store_true",
                          help="check tasks of this clone that wait at the same time once, together, and merge them in"
                               " one go")
    batching.add_argument("--no-batch", action="store_true", help="check each task on its own again, as by default")
    init.add_argument("--remote", help='where the refs live: a remote name, or "." for this repo itself')
    init.add_argument("--rules", action="store_true",
                      help="add the section that points agents to plyline rules and the pre-commit hook, even if"
                           " they were deleted")

    commands.add_parser("rules", help="print the rules agents follow")
    guide = commands.add_parser("guide", help="print how to set up and work with a tool that starts the agents")
    guide.add_argument("tool", choices=GUIDES)
    commands.add_parser("hook", help="for the pre-commit hook: stop a commit made outside a task's worktree")

    start = commands.add_parser("start", help="register a task and open a worktree for it")
    start.add_argument("branch")
    start.add_argument("title")
    start.add_argument("scope")
    start.add_argument("--base", help="merge into this branch instead of plyline.base")

    status = commands.add_parser("status", help="update the status of the task in this worktree")
    status.add_argument("text", nargs="?")
    status.add_argument("--risk", help='"<digest> <reason>": why the task makes the changes plyline wait listed')

    approve = commands.add_parser("approve", help="for a person: approve the tests a task loses")
    approve.add_argument("branch")
    approve.add_argument("--digest", help="for an agent: record the approval its person gave in the conversation"
                                          " for the changes plyline wait listed with this digest")

    commands.add_parser("drop", help="give up the task in this worktree: delete its branch and record")
    listing = commands.add_parser("list", help="show who is doing what, and which tasks stalled")
    listing.add_argument("branch", nargs="?", help="show each update of this task's record instead, oldest first")
    waiting = commands.add_parser("wait", help="merge the task in this worktree into its base once the checks pass")
    waiting.add_argument("--head", type=commit_id, metavar="<commit>",
                         help="merge only this commit, such as one a person reviewed, given as 7 or more hex digits of"
                              " its id: stop with 8 when the worktree or the task's branch is at another one")
    waiting.add_argument("--for-approval", action="store_true",
                         help="when a person has to approve the task first, stay until they do instead of stopping with"
                              " 10; other tasks merge meanwhile, and plyline.timeout doesn't count that time")

    send = commands.add_parser("deliver", help="list what the integration branch brings, to send it on")
    send.add_argument("--base", help="the integration branch, instead of plyline.base")
    send.add_argument("--into", help="the branch it goes to, instead of the remote's default branch")
    send.add_argument("--since", help="list from this commit instead of where the base forked from --into")
    send.add_argument("--until", help="list up to and including this commit instead of up to the tip")

    numbers = commands.add_parser("stats", help="show where plyline wait spent its time in this clone")
    numbers.add_argument("--days", type=day_count, default=14, metavar="<n>",
                         help="count the waits that ended in the last n days, instead of 14")
    numbers.add_argument("--all", action="store_true",
                         help="count the waits of every clone that shares its history on the remote too")
    numbers.add_argument("--json", action="store_true",
                         help="print each of those waits as one line of JSON instead, for other tools")

    board = commands.add_parser("dashboard", help="watch the tasks on a full-screen board; needs plyline[dashboard]")
    board.add_argument("--base", action="append", default=[],
                       help="the integration branch, instead of plyline.base and those of the tasks; repeat for more")
    board.add_argument("--into", help="the branch it goes to, instead of the remote's default branch")
    return parser


def init(git: Git, args):
    invalid = invalid_checks(args.check)
    if invalid:
        raise Stop(1, "\n  ".join(["plyline init wrote nothing, since a --check can't run as written:", *invalid]))
    # Only the first init adds the section, so deleting it is how a person says they don't want it
    first = not git.run("config", "--get-regexp", r"^plyline\.", check=False).stdout.strip()
    first_check = not git.config_all("plyline.check") and args.check
    if args.base:
        git.run("config", "plyline.base", args.base)
    elif not git.config("plyline.base"):
        # Agents look the branch up in the settings, and take it for main when they find none
        git.run("config", "plyline.base", settings_module.DEFAULTS["base"])
    if args.remote:
        git.run("config", "plyline.remote", args.remote)
    commands = [settings_module.NO_CHECK] if args.no_check else args.check
    if commands:
        git.run("config", "--unset-all", "plyline.check", check=False)
        for command in commands:
            git.run("config", "--add", "plyline.check", command)
    if args.self_approve:
        git.run("config", settings_module.SELF_APPROVE, "true")
    if args.no_self_approve:
        git.run("config", "--unset-all", settings_module.SELF_APPROVE, check=False)
    if args.share_history:
        git.run("config", settings_module.SHARE_HISTORY, "true")
    if args.no_share_history:
        git.run("config", "--unset-all", settings_module.SHARE_HISTORY, check=False)
    if args.batch:
        git.run("config", settings_module.BATCH, "true")
    if args.no_batch:
        git.run("config", "--unset-all", settings_module.BATCH, check=False)
    # git config --get-regexp ends with 1 when nothing matches, as in a repo where init set nothing
    print(git.run("config", "--get-regexp", r"^plyline\.", check=False).stdout, end="")
    if not git.config_all("plyline.check"):
        print('\nNo check is set, so Plyline stays off for agents. Set one with: plyline init --check "<command>"')
    elif git.config_all("plyline.check") == [settings_module.NO_CHECK]:
        print("\nplyline.check is none: tasks merge without anything testing them, and plyline deliver marks each [no check]")
    if settings_module.self_approve(git):
        print(f"\n{settings_module.SELF_APPROVE} is true: a task that loses tests or adds markers that skip them merges"
              " once its agent wrote the reason, without a person's approval, and plyline deliver marks each"
              " [self-approved]")
    if settings_module.share_history(git):
        print(f"\n{settings_module.SHARE_HISTORY} is true: after each plyline wait, this clone's history of waits, branch"
              " names among it, goes to the remote, where everyone who can read the repo can read it")
    if settings_module.batch(git):
        print(f"\n{settings_module.BATCH} is true: tasks of this clone that wait at the same time are checked once,"
              " together, and merge in one go. When that check fails, none of them merges")
    base = git.config("plyline.base", settings_module.DEFAULTS["base"])
    check_base(Git(git.cwd, git.config("plyline.remote", settings_module.DEFAULTS["remote"])), base)
    if first_check:
        print(f"\nIf {base} can't run the check yet, because the Makefile, script or test runner config it needs isn't"
              " on it, land that first in a task of its own before starting others: no task merges until it does.")
    root = Path(git.out("rev-parse", "--show-toplevel"))
    # Without a remote nothing is pushed, so no CI starts
    if has_ci(root) and git.config("plyline.remote", settings_module.DEFAULTS["remote"]) != ".":
        print(f"\nThis repo has CI. If a push to any branch starts it, each task starts it several times: when plyline start"
              " makes the branch, at each push and at the merge. Agents: read what triggers it. If tasks would, tell the"
              f" person and suggest the change in {CI_DOCS}. Don't change it on your own.")
    changed = agent_section.update(root, add=first or args.rules)
    if changed:
        print(f"\nWrote the section that points agents to `plyline rules` into {' and '.join(changed)}.")
        print(f"The next plyline start copies it into its task's worktree, for that task to commit and bring to {base}.")
        for line in Git(root).out("status", "--porcelain", "--", *changed).splitlines():
            name = line[3:]
            # Once the section comes back through a pull, git won't overwrite the copy init left here
            if line.startswith("??"):
                print(f"{name} isn't tracked here: once the section reaches the branch this checkout pulls, delete"
                      f" {name} here first, or git pull refuses to overwrite it.")
            else:
                print(f"{name} has changes here that aren't committed, the section among them: once the section"
                      f" reaches the branch this checkout pulls, undo them here first, or git pull refuses to"
                      f" overwrite {name}.")
        print("To leave it out, delete it. plyline init adds it again only with --rules.")
    hook.install(Git(root), add=first or args.rules)
    if first or args.rules:
        print("\nIf Orca, Multica or Gas Town starts your agents, plyline guide <tool> prints the rest of the setup:"
              f" {', '.join(GUIDES)}.")


def packaged(*path):
    return resources.files("plyline").joinpath(*path).read_text(encoding="utf-8")


def has_ci(root: Path):
    return (root / ".gitlab-ci.yml").is_file() or any((root / ".github" / "workflows").glob("*.y*ml"))


def check_base(git: Git, base):
    """init writes the settings either way; plyline start is what needs the base, and it stops without it"""
    try:
        found = git.remote_sha(f"refs/heads/{base}")
    except GitError as error:
        print(f"\nWarning: can't check whether {base} exists on {git.remote}, which plyline start needs:\n{error}")
        return
    if found:
        return
    if git.local:
        create = f"create it with git branch {base}"
        if not git.ok("rev-parse", "--verify", "-q", "HEAD"):
            create += " after the first commit"
    else:
        target = deliver.default_target(git)
        create = (f"create it from {target} with git push {git.remote} {target}:{base}" if target
                  else f"create it by pushing a branch to it: git push {git.remote} <branch>:{base}")
    print(f"\nWarning: {base} doesn't exist on {git.remote}, and plyline start needs it; {create}")


def dashboard(git: Git, settings, bases, into):
    try:
        from .dashboard.background_git import BackgroundGit
        from .dashboard.feed import Feed
        from .dashboard.screen import Dashboard
        from .dashboard.stopping import ended_by_signals
    except ModuleNotFoundError as error:
        # Anything else missing is a broken install, which the extra wouldn't fix
        if error.name != "textual":
            raise
        raise Stop(FAILED, "plyline dashboard needs Textual, which comes with the dashboard extra. Install it with"
                           " whichever installed plyline:\n"
                           '  uv tool install "plyline[dashboard]"\n'
                           '  pipx install --force "plyline[dashboard]"')
    # Without stdin no key would end it, and Textual draws on stderr except on Windows
    for name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, name)
        if not (stream and stream.isatty()):
            raise Stop(FAILED, f"plyline dashboard needs a terminal to draw on, and {name} isn't one; for the tasks as"
                               " text, run plyline list")
    # Not from the folder this runs in: a task's worktree goes once the task is merged
    repo = git.main_checkout() or Path(git.common_dir())
    feed = Feed(BackgroundGit(repo, git.remote), settings, bases, into)
    screen = sys.__stdout__ if sys.platform == "win32" else sys.__stderr__
    app = Dashboard(feed, repo.name, encoding=getattr(screen, "encoding", None) or "utf-8")
    with ended_by_signals(app):
        try:
            app.run()
        finally:
            feed.stop()
    # Textual prints what went wrong itself when the app crashes, and returns as if it had been closed
    return FAILED if app.return_code else 0


def main(argv=None):
    # Agents often read plyline wait from one pipe or log in the background: a block-buffered stdout would hold back
    # each step until the end, after the stderr it led to, and leave a long wait looking silent.
    # A title or test name that stdout can't encode, as on Windows, must not end the command
    sys.stdout.reconfigure(line_buffering=True, errors="backslashreplace")
    args = build_parser().parse_args(argv)
    try:
        if args.command == "rules":
            print(packaged("rules.md"))
            return 0
        if args.command == "guide":
            print(packaged("guides", "setup.md"))
            print(packaged("guides", f"{args.tool}.md"))
            return 0
        Git(".").require_version()
        if not Git(".").ok("rev-parse", "--git-dir"):
            raise Stop(FAILED, "not a git repository; run git init first")
        settings = settings_module.load(Git("."))
        git = Git(".", settings.remote)
        if args.command == "init":
            init(git, args)
        elif args.command == "start":
            tasks.start(git, settings, args.branch, args.title, args.scope, args.base or settings.base)
            update.notice(settings)
        elif args.command == "status":
            fields = {key: value for key, value in (("status", args.text), ("risk", args.risk)) if value}
            if not fields:
                raise Stop(8, "give a status, --risk, or both")
            tasks.set_status(git, tasks.current_task(git), **fields)
        elif args.command == "approve":
            approval.approve(git, settings, args.branch, args.digest)
        elif args.command == "drop":
            tasks.drop(git, tasks.current_task(git))
        elif args.command == "list":
            if args.branch:
                tasks.history(git, args.branch)
            else:
                tasks.list_tasks(git, settings)
            update.notice(settings)
        elif args.command == "wait":
            return wait.run(git, settings, args.head, args.for_approval)
        elif args.command == "hook":
            hook.check(git, settings)
        elif args.command == "deliver":
            deliver.deliver(git, settings, args.base or settings.base, args.since, args.into, args.until)
        elif args.command == "stats":
            stats.show(git, args.days, args.json, args.all)
        elif args.command == "dashboard":
            return dashboard(git, settings, args.base, args.into)
        return 0
    except Stop as stop:
        print(stop.message, file=sys.stderr if stop.code else sys.stdout)
        return stop.code
    except (GitError, ValueError) as error:
        print(f"plyline failed: {error}", file=sys.stderr)
        return FAILED
