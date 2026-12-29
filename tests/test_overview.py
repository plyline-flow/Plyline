"""overview: the tasks, locks and finished merges as data, read from the refs without changing anything"""
import contextlib
import io
import re
import subprocess
import sys
import time

from support import BASE, EMPTY_TREE, SRC, LockHolder, PlylineTest, git, write

sys.path.insert(0, str(SRC))

from plyline import overview, settings, tasks  # noqa: E402
from plyline.git import Git, GitError  # noqa: E402
from plyline.lock import Lock  # noqa: E402
from plyline.overview import Delivery  # noqa: E402


class WatchedGit(Git):
    """Keeps the git commands it ran, as a reader that adds a timeout to each would see them"""

    def __init__(self, *args):
        super().__init__(*args)
        self.ran = []

    def run(self, *args, **options):
        self.ran.append(args)
        return super().run(*args, **options)

    def count(self, command):
        return sum(args[0] == command for args in self.ran)


class OverviewTest(PlylineTest):
    def git_at(self, path=None):
        return WatchedGit(path or self.main, "." if self.SELF else "origin")

    def read(self, path=None, **options):
        reader = self.git_at(path)
        return overview.read(reader, settings.load(reader), **options)

    def base(self, name=BASE, **options):
        return next(base for base in self.read(**options).bases if base.name == name)

    def titles(self, **options):
        return [merge.title for merge in self.base(**options).merges]

    def finish(self, branch, title=None, files=None):
        """A task that plyline wait merged, with its worktree gone as wait asks for"""
        name = re.sub(r"\W", "_", branch)
        worktree = self.start(branch, files or {f"feature_{name}.py": "def main(): pass\n"}, title=title)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        git(self.main, "worktree", "remove", "--force", str(worktree))
        git(self.main, "branch", "-D", branch, check=False)
        return self.sha(f"refs/heads/{BASE}")

    def push_main(self, *options):
        if not self.SELF:
            git(self.main, "push", "-q", *options, "origin", "HEAD:main")

    def deliver_merged(self):
        self.update()
        git(self.main, "merge", "-q", "--no-ff", "-m", "Deliver", self.beta)
        self.push_main()

    def deliver_squashed(self):
        self.update()
        git(self.main, "merge", "-q", "--squash", self.beta)
        git(self.main, "commit", "-q", "-m", "Deliver as one commit")
        self.push_main()

    def update(self):
        if not self.SELF:
            git(self.main, "fetch", "-q", "origin")

    def commit_time(self, sha):
        return int(git(self.store, "log", "-1", "--format=%ct", sha))

    def new_branch(self, name, commit):
        git(self.store, "branch", name, commit)

    def test_a_task_shows_its_record_head_and_last_activity(self):
        worktree = self.start("feat/search", title="Redo search")
        old = f"@{int(time.time()) - 5000} +0000"
        aged = {"GIT_AUTHOR_DATE": old, "GIT_COMMITTER_DATE": old}
        git(worktree, "commit", "-q", "--allow-empty", "-m", "old work", env=aged)
        self.push(worktree)
        self.assertExit(self.plyline(worktree, "status", "writing tests"), 0)
        found = self.read()
        self.assertEqual(found.unread, [])
        task, = found.tasks
        self.assertEqual((task.branch, task.base, task.title, task.scope, task.status),
                         ("feat/search", BASE, "Redo search", "scope of feat/search", "writing tests"))
        self.assertEqual(task.head, git(worktree, "rev-parse", "HEAD"))
        recorded = self.commit_time("refs/plyline/work/feat/search")
        self.assertEqual((task.recorded, task.changed), (recorded, recorded))
        ahead = int(time.time()) + 500
        git(worktree, "commit", "-q", "--allow-empty", "-m", "new work",
            env={"GIT_AUTHOR_DATE": f"@{ahead} +0000", "GIT_COMMITTER_DATE": f"@{ahead} +0000"})
        self.push(worktree)
        task, = self.read().tasks
        self.assertEqual((task.recorded, task.changed), (recorded, ahead))

    def test_an_approval_shows_with_the_time_it_was_given(self):
        self.start("feat/search")
        task, = self.read().tasks
        self.assertIsNone(task.approval)
        note = git(self.store, "-c", "user.name=p", "-c", "user.email=p@example.invalid", "commit-tree", EMPTY_TREE,
                   "-m", "approved 1a2b3c4d", env={"GIT_COMMITTER_DATE": "@1700000000 +0000"})
        git(self.store, "update-ref", "refs/plyline/approved/feat/search", note)
        task, = self.read().tasks
        self.assertEqual(task.approval, overview.Approval(note, 1700000000))

    def test_a_lock_shows_its_holder_since_when_it_holds_it_and_the_last_renewal(self):
        ref = f"refs/plyline/lock/{BASE}"
        self.assertEqual(self.read().locks, [])
        lock = Lock(self.git_at(), BASE, "feat/first", 4)
        self.assertTrue(lock.acquire(None))
        taken = self.sha(ref)
        deadline = time.monotonic() + 60
        while self.commit_time(ref) == self.commit_time(taken) and time.monotonic() < deadline:
            time.sleep(0.1)
        lock.stop_heartbeat()  # as when its process died
        held, = self.read().locks
        self.assertEqual(held, overview.Held(BASE, "feat/first", self.commit_time(taken), self.commit_time(ref)))
        self.assertGreater(held.renewed, held.acquired)

        other = Lock(self.git_at(), BASE, "feat/second", 1)
        self.assertFalse(other.acquire(self.sha(ref)))
        time.sleep(1.5)
        self.assertTrue(other.acquire(self.sha(ref)))
        other.stop_heartbeat()
        held, = self.read().locks
        self.assertEqual(held.holder, "feat/second")
        self.assertGreater(held.acquired, self.commit_time(taken))

    def test_the_bases_are_the_set_one_and_those_of_tasks_and_locks_unless_named(self):
        for name in ("feat/big", "feat/locked"):
            self.new_branch(name, BASE)
        self.assertExit(self.plyline(self.main, "start", "part", "Part", "part", "--base", "feat/big"), 0)
        with LockHolder(self.store, base="feat/locked", renew=False):
            self.assertEqual({base.name for base in self.read().bases}, {BASE, "feat/big", "feat/locked"})
            self.assertEqual([base.name for base in self.read(bases=["feat/big"]).bases], ["feat/big"])

    def test_merges_show_newest_first_and_keep_a_reused_branch_name_apart(self):
        first = self.finish("feat/x", "First")
        second = self.finish("feat/x", "Second", {"feature_y.py": "def main(): pass\n"})
        base = self.base()
        self.assertEqual((base.sha, base.target, base.delivery, base.more), (second, "main", Delivery.KNOWN, False))
        self.assertEqual(base.merges, [overview.Merge(second, "feat/x", BASE, "Second", self.commit_time(second)),
                                       overview.Merge(first, "feat/x", BASE, "First", self.commit_time(first))])

    def test_a_merge_that_ran_no_check_is_told_apart(self):
        self.finish("feat/x", "Checked")
        git(self.main, "config", "--replace-all", "plyline.check", "none")
        self.finish("feat/y", "Unchecked")
        self.assertEqual([(merge.title, merge.unchecked) for merge in self.base().merges],
                         [("Unchecked", True), ("Checked", False)])

    def test_a_dropped_task_and_a_commit_made_around_plyline_dont_count_as_finished(self):
        self.finish("kept", "Kept")
        self.assertExit(self.plyline(self.start("given-up", {"a.txt": "a\n"}), "drop"), 0)
        tree = git(self.store, "rev-parse", f"{BASE}^{{tree}}")
        direct = git(self.store, "-c", "user.name=p", "-c", "user.email=p@example.invalid", "commit-tree", tree, "-p",
                     BASE, "-m", f"Merge pushed into {BASE}\n\nPushed\n\ncheck: true")
        git(self.store, "update-ref", f"refs/heads/{BASE}", direct)
        found = self.read()
        self.assertEqual(found.tasks, [])
        self.assertEqual([merge.title for merge in found.bases[0].merges], ["Kept"])

    def test_merges_are_gone_once_a_merge_commit_delivers_them(self):
        self.finish("one", "One")
        self.deliver_merged()
        self.assertEqual(self.titles(), [])
        self.finish("two", "Two")
        self.assertEqual(self.titles(), ["Two"])

    def test_merges_are_gone_once_a_squash_delivers_them_also_after_both_sides_went_on(self):
        self.finish("one", "One")
        self.finish("two", "Two")
        self.deliver_squashed()
        self.assertEqual(self.titles(), [])
        write(self.main, {"notes.txt": "more\n"}, "work on main alone")
        self.push_main()
        self.finish("three", "Three")
        self.assertEqual(self.titles(), ["Three"])

    def test_merges_are_gone_once_a_target_without_shared_history_holds_the_same_files(self):
        self.finish("one", "One")
        self.finish("two", "Two")
        self.update()
        alone = git(self.main, "commit-tree", f"{self.beta}^{{tree}}", "-m", "Publish")
        empty = git(self.main, "commit-tree", EMPTY_TREE, "-m", "Start over")
        git(self.main, "reset", "-q", "--hard", empty)
        self.push_main("--force")
        self.assertEqual(self.titles(), ["Two", "One"])
        git(self.main, "reset", "-q", "--hard", alone)
        self.push_main("--force")
        self.assertEqual(self.titles(), [])
        self.finish("three", "Three")
        self.assertEqual(self.titles(), ["Three"])

    def revert(self, name):
        """A task that takes back what the finished task of that name brought"""
        self.assertExit(self.plyline(self.main, "start", "undo", f"Revert {name}", "undo"), 0)
        worktree = self.main.with_name(f"{self.main.name}-worktrees") / "undo"
        git(worktree, "config", "user.name", "undo")
        git(worktree, "config", "user.email", "undo@example.invalid")
        write(worktree, {f"feature_{name}.py": None}, f"Revert {name}")
        self.push(worktree)
        self.later()
        self.assertExit(self.plyline(worktree, "wait"), 0)

    def later(self):
        """Past the second of the last commit: git keeps no finer time, and real tasks lie further apart"""
        time.sleep(1.1)

    def test_a_task_that_reverts_work_the_target_had_before_the_fork_shows(self):
        write(self.main, {"feature_p.py": "def main(): pass\n"}, "P")
        self.push_main()
        git(self.store, "update-ref", f"refs/heads/{BASE}", self.sha("refs/heads/main"))
        self.revert("p")
        self.assertEqual(self.titles(), ["Revert p"])

    def test_a_task_that_reverts_what_a_merge_commit_delivered_shows(self):
        self.finish("one", "One")
        self.deliver_merged()
        self.revert("one")
        self.assertEqual(self.titles(), ["Revert one"])

    def test_a_task_that_reverts_what_a_squash_delivered_shows(self):
        self.finish("one", "One")
        self.deliver_squashed()
        self.revert("one")
        self.assertEqual(self.titles(), ["Revert one"])

    def commit_with_undecodable_message(self, parent):
        """Bytes that are neither UTF-8 nor cp1252, so no system reads them"""
        tree = git(self.store, "rev-parse", f"{parent}^{{tree}}")
        parent = git(self.store, "rev-parse", parent)
        who = f"someone <someone@example.invalid> {int(time.time())} +0000"
        text = f"tree {tree}\nparent {parent}\nauthor {who}\ncommitter {who}\n\n".encode() + b"caf\x81\xff\n"
        return subprocess.run(["git", "hash-object", "-t", "commit", "--literally", "-w", "--stdin"], cwd=self.store,
                              input=text, stdout=subprocess.PIPE, check=True).stdout.decode().strip()

    def test_a_commit_message_that_cant_be_decoded_stops_neither_list_nor_the_overview(self):
        self.finish("one", "One")
        self.start("feat/search")
        for branch in ("feat/search", BASE):
            commit = self.commit_with_undecodable_message(branch)
            git(self.store, "update-ref", f"refs/heads/{branch}", commit)
        self.assertExit(self.plyline(self.main, "list"), 0, f"[in progress] feat/search -> {BASE} | Task feat/search")
        found = self.read()
        self.assertEqual([task.branch for task in found.tasks], ["feat/search"])
        self.assertEqual([merge.title for merge in found.bases[0].merges], ["One"])

    def test_a_target_can_be_named(self):
        self.finish("one", "One")
        self.new_branch("release", BASE)
        self.finish("two", "Two")
        self.assertEqual(self.titles(), ["Two", "One"])
        self.assertEqual(self.titles(into="release"), ["Two"])

    def test_more_says_that_older_merges_were_left_out(self):
        self.finish("one", "One")
        self.finish("two", "Two")
        self.addCleanup(setattr, overview, "LOOK_BACK", overview.LOOK_BACK)
        overview.LOOK_BACK = 1
        base = self.base()
        self.assertEqual(([merge.title for merge in base.merges], base.more), (["Two"], True))
        overview.LOOK_BACK = 2
        base = self.base()
        self.assertEqual(([merge.title for merge in base.merges], base.more), (["Two", "One"], False))

    def test_a_missing_base_or_target_and_a_base_that_is_the_target_are_told_apart(self):
        self.finish("one", "One")
        nope = self.base("nope", bases=["nope"])
        self.assertEqual((nope.sha, nope.delivery, nope.merges), (None, Delivery.NO_BASE, []))
        base = self.base(into="nope")
        self.assertEqual((base.target, base.delivery), ("nope", Delivery.NO_TARGET))
        self.assertEqual([merge.title for merge in base.merges], ["One"])
        base = self.base(into=BASE)
        self.assertEqual((base.delivery, base.merges), (Delivery.IS_TARGET, []))

    def test_a_target_that_cant_be_told_is_unknown(self):
        self.finish("one", "One")
        if self.SELF:
            git(self.main, "checkout", "-q", "--detach")
        else:
            # A remote whose HEAD names no branch it has, as one created with another default branch
            git(self.store, "symbolic-ref", "HEAD", "refs/heads/nope")
        base = self.base()
        self.assertEqual((base.target, base.delivery), (None, Delivery.UNKNOWN_TARGET))
        self.assertEqual([merge.title for merge in base.merges], ["One"])

    def test_the_target_is_the_same_from_a_tasks_worktree(self):
        self.finish("one", "One")
        worktree = self.start("feat/search")
        base, = self.read(worktree).bases
        self.assertEqual((base.target, base.delivery), ("main", Delivery.KNOWN))
        self.assertEqual([merge.title for merge in base.merges], ["One"])

    def test_reading_changes_no_ref_setting_worktree_or_fetch_head(self):
        self.finish("one", "One")
        worktree = self.start("feat/search", {"feature_s.py": "def main(): pass\n"})
        reader = self.main if self.SELF else self.clone("reader")
        git(reader, "fetch", "-q", check=False)

        def state():
            head = reader / ".git" / "FETCH_HEAD"
            return (git(reader, "for-each-ref"), self.refs(), git(reader, "config", "--list", "--show-origin"),
                    git(reader, "worktree", "list", "--porcelain"), git(reader, "status", "--porcelain"),
                    head.read_bytes() if head.exists() else None)

        write(worktree, {"feature_t.py": "def main(): pass\n"}, "more")
        self.push(worktree)
        self.assertExit(self.plyline(worktree, "status", "more"), 0)
        before = state()
        with LockHolder(self.store, base="elsewhere", renew=False):
            found = self.read(reader)
        self.assertEqual((len(found.tasks), len(found.locks), len(found.bases)), (1, 1, 2))
        self.assertEqual(state(), before)

    def test_the_refs_come_from_one_look_and_only_what_is_missing_is_fetched(self):
        path = self.main if self.SELF else self.clone("reader")
        self.finish("one", "One")
        self.start("feat/search", {"feature_s.py": "def main(): pass\n"})
        first, second = self.git_at(path), self.git_at(path)
        found = overview.read(first, settings.load(first), into="main")
        self.assertEqual(first.count("ls-remote"), 1)
        self.assertEqual(first.count("fetch"), 0 if self.SELF else 1)
        self.assertEqual(overview.read(second, settings.load(second), into="main"), found)
        self.assertEqual((second.count("ls-remote"), second.count("fetch")), (1, 0))


    def test_a_seen_base_takes_no_look_or_fetch_of_its_own(self):
        path = self.main if self.SELF else self.clone("reader")
        self.new_branch("next", BASE)
        for branch, base in (("one", BASE), ("part", "next")):
            worktree = self.start(branch, {f"feature_{branch}.py": "def main(): pass\n"}, base=base)
            self.assertExit(self.plyline(worktree, "wait"), 0)
        reader = self.git_at(path)
        found = overview.read(reader, settings.load(reader), into="main", seen=["next"])
        self.assertEqual([(base.name, [merge.branch for merge in base.merges]) for base in found.bases],
                         [(BASE, ["one"]), ("next", ["part"])])
        self.assertEqual((reader.count("ls-remote"), reader.count("fetch")), (1, 0 if self.SELF else 1))
        self.assertEqual([base.name for base in self.read(path).bases], [BASE])


class OverviewInOneRepoTest(OverviewTest):
    SELF = True

    def test_a_tag_named_like_the_checked_out_branch_doesnt_change_the_target(self):
        git(self.main, "tag", "main")
        base = self.base()
        self.assertEqual((base.target, base.delivery), ("main", Delivery.KNOWN))


class Offline(Git):
    """Reads the remote's refs, but gets none of their commits"""

    def fetch(self, *refs):
        return False


class OverviewWithRemoteTest(PlylineTest):
    """What only happens with a remote in between"""

    def test_a_task_that_moved_on_before_the_fetch_is_named_as_unread(self):
        reader = self.clone("reader")
        self.start("feat/search", {"feature_s.py": "def main(): pass\n"})
        outer = self

        class Raced(Git):
            def fetch(self, *refs):
                git(outer.store, "update-ref", "-d", "refs/plyline/work/feat/search")
                return super().fetch(*refs)

        raced = Raced(reader, "origin")
        found = overview.read(raced, settings.load(raced))
        self.assertEqual((found.tasks, found.unread), ([], ["feat/search"]))

    def test_a_seen_base_stays_while_a_task_that_may_be_of_it_is_unread(self):
        reader = self.clone("reader")
        git(self.store, "branch", "next", BASE)
        self.start("feat/search", {"feature_s.py": "def main(): pass\n"}, base="next")
        offline = Offline(reader, "origin")
        found = overview.read(offline, settings.load(offline), seen=["next"])
        self.assertEqual((found.unread, [base.name for base in found.bases]), (["feat/search"], [BASE, "next"]))

    def test_a_base_that_cant_be_fetched_is_unread_and_not_without_merges(self):
        reader = self.clone("reader")
        worktree = self.start("one", {"feature_one.py": "def main(): pass\n"})
        self.assertExit(self.plyline(worktree, "wait"), 0)

        offline = Offline(reader, "origin")
        base, = overview.read(offline, settings.load(offline)).bases
        self.assertEqual((base.sha, base.delivery), (self.sha(f"refs/heads/{BASE}"), Delivery.UNREAD))

    def test_a_lock_that_cant_be_fetched_shows_without_its_holder(self):
        offline = Offline(self.clone("reader"), "origin")
        with LockHolder(self.store, renew=False), contextlib.redirect_stdout(io.StringIO()) as listed:
            tasks.list_tasks(offline, settings.load(offline))
            found = overview.read(offline, settings.load(offline))
        self.assertEqual(listed.getvalue(), f"[merging] ? into {BASE}\n")
        self.assertEqual(found.locks, [overview.Held(BASE, None, None, None)])

    def test_a_remote_out_of_reach_raises_so_the_caller_keeps_what_it_had(self):
        self.remote.rename(self.tmp / "away.git")
        away = Git(self.main, "origin")
        with self.assertRaises(GitError):
            overview.read(away, settings.load(away))
