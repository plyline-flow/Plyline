"""wait --head: merges the commit someone reviewed, and stops when the branch holds another one"""
import re
import subprocess

from support import BASE, CORE, PYTHON, TESTS, LockHolder, PlylineTest, Result, git, identify, plyline_command, write

B = {"feature_b.py": "def main(): pass\n"}
MORE = {"feature_more.py": "def main(): pass\n"}
WORKFLOW = {".github/workflows/ci.yml": "on: push\n"}
DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")
SOMEONE = {f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER")
           for key, value in (("NAME", "someone"), ("EMAIL", "someone@example.invalid"))}


class HeadCase(PlylineTest):
    def head(self, worktree):
        return git(worktree, "rev-parse", "HEAD")

    def commit_on(self, ref, message="made after the review"):
        """A commit on top of the ref that no branch holds yet"""
        return git(self.store, "commit-tree", f"{ref}^{{tree}}", "-p", ref, "-m", message, env=SOMEONE)

    def during_the_first_check(self, *git_args):
        """Has the check run git in the store the first time, so that something moves while the wait checks"""
        script, done = self.tmp / "once.py", self.tmp / "once-done"
        script.write_text("import os, subprocess\n"
                          f"if not os.path.exists({str(done)!r}):\n"
                          f"    open({str(done)!r}, 'w').close()\n"
                          f"    subprocess.run(['git', *{list(git_args)!r}], cwd={str(self.store)!r}, check=True)\n")
        git(self.main, "config", "--add", "plyline.check", f'"{PYTHON}" "{script}"')

    def wait_and_once_queued(self, worktree, head, act):
        """Runs act once the wait says it is queued behind the lock someone else holds"""
        command, environ = plyline_command("wait", "--head", head)
        process = subprocess.Popen(command, cwd=worktree, env=environ, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True)
        out = ""
        for line in process.stdout:
            out += line
            if "waiting for the lock" in line:
                act()
                break
        rest, _ = process.communicate(timeout=120)
        return Result(process.returncode, out + rest)

    def assertStopped(self, result, found, named):
        """It ended with 8, showed both commits, and sent the agent to the person instead of to another try"""
        self.assertExit(result, 8, found)
        self.assertIn(named, result.out)
        self.assertIn("Next: stop and tell the person who gave you the task both commits", result.out.splitlines()[-1])
        self.assertIn("this wait", result.out)
        self.assertNotIn("push it", result.out)
        self.assertNotIn("again", result.out)
        self.assertNotIn("pull", result.out)

    def assertSaysHowToGoOn(self, result, head):
        """The same command while the commit is the same, and a stop until the person releases a new one"""
        # Followed as written, a step to commit and then wait again merges a commit nobody released
        self.assertNotRegex(result.out, r"(?i)\b(commit|fix|undo)\b[^.\n]*\bwait again")
        same, new = result.out.rstrip().splitlines()[-2:]
        self.assertIn(f"without a new commit, use plyline wait --head {head}", same)
        self.assertIn("After a new commit", new)
        self.assertIn("test and push it, tell the person who gave you the task the new commit, and stop", new)

    def assertKeepsTheWorktree(self, result, left):
        """The merge went through, but the worktree holds a commit that removing it would lose"""
        end = "\n".join(result.out.rstrip().splitlines()[-2:])
        self.assertIn("tell the person who gave you the task what to try now", end)
        self.assertIn(f"The worktree is at {left}, which didn't merge: don't remove the worktree", end)
        self.assertIn("start a new task", end)
        self.assertNotIn("git worktree remove", result.out)
        self.assertNotIn("git branch -D", result.out)


class WaitHeadTest(HeadCase):
    def test_a_reviewed_commit_merges_and_one_made_after_the_review_waits_for_its_own(self):
        seeded = self.sha(f"refs/heads/{BASE}")
        worktree = self.start("feat/b", B)
        reviewed = self.head(worktree)
        later = write(worktree, MORE, "made after the review")
        self.assertStopped(self.plyline(worktree, "wait", "--head", reviewed), later, reviewed)
        self.assertEqual(self.sha(f"refs/heads/{BASE}"), seeded)
        self.push(worktree)
        self.assertStopped(self.plyline(worktree, "wait", "--head", reviewed), later, reviewed)
        self.assertExit(self.plyline(worktree, "wait", "--head", later), 0, f"merged into {BASE}")
        self.assertEqual(git(self.store, "rev-parse", f"{BASE}^2"), later)
        self.assertBaseSound(seeded, 1)

    def test_another_head_ends_with_8_before_anything_is_pushed(self):
        worktree = self.start("moved", B)
        reviewed = self.head(worktree)
        later = write(worktree, MORE, "not pushed")
        before = self.refs()
        self.assertStopped(self.plyline(worktree, "wait", "--head", reviewed), later, reviewed)
        self.assertEqual(self.refs(), before)

    def test_a_short_id_in_capitals_names_the_commit(self):
        worktree = self.start("short", B)
        self.assertExit(self.plyline(worktree, "wait", "--head", self.head(worktree)[:7].upper()), 0, "merged into")

    def test_anything_but_a_commit_id_is_refused(self):
        worktree = self.start("named", B)
        head = self.head(worktree)
        before = self.refs()
        for value in ("HEAD", "named", head[:6], f"{head[:7]}^0", f"{head}\n", ""):
            with self.subTest(value=value):
                self.assertExit(self.plyline(worktree, "wait", "--head", value), 8, "7 or more hex digits")
                self.assertEqual(self.refs(), before)

    def test_the_branch_moving_while_queued_ends_with_8(self):
        worktree = self.start("queued", B)
        seeded, reviewed = self.sha(f"refs/heads/{BASE}"), self.head(worktree)
        later = self.commit_on(reviewed)
        with LockHolder(self.store):
            result = self.wait_and_once_queued(
                worktree, reviewed, lambda: git(self.store, "update-ref", "refs/heads/queued", later))
        self.assertStopped(result, later, reviewed)
        self.assertNotIn("Checking", result.out)
        self.assertEqual(self.sha(f"refs/heads/{BASE}"), seeded)
        self.assertEqual(self.sha("refs/heads/queued"), later)
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_the_branch_moving_as_the_lock_is_taken_ends_with_8_and_gives_the_lock_back(self):
        worktree = self.start("taken", B)
        seeded, reviewed = self.sha(f"refs/heads/{BASE}"), self.head(worktree)
        later = self.commit_on(reviewed)
        hook = self.store / ("hooks" if self.store == self.remote else ".git/hooks") / "post-receive"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text('#!/bin/sh\nwhile read old new ref; do\n  case "$ref" in refs/plyline/lock/*)\n'
                        f'    git update-ref refs/heads/taken {later} ;;\n  esac\ndone\n')
        hook.chmod(0o755)
        result = self.plyline(worktree, "wait", "--head", reviewed)
        self.assertStopped(result, later, reviewed)
        self.assertNotIn("Checking", result.out)
        self.assertEqual(self.sha(f"refs/heads/{BASE}"), seeded)
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_the_branch_moving_during_the_check_ends_with_8_and_gives_the_lock_back(self):
        worktree = self.start("late", B)
        seeded, reviewed = self.sha(f"refs/heads/{BASE}"), self.head(worktree)
        later = self.commit_on(reviewed)
        self.during_the_first_check("update-ref", "refs/heads/late", later)
        result = self.plyline(worktree, "wait", "--head", reviewed)
        self.assertExit(result, 8, later)
        self.assertIn(reviewed, result.out)
        self.assertIn("tell the person who gave you the task both commits", result.out.splitlines()[-1])
        self.assertEqual(result.out.count("Checking late"), 1, result)
        self.assertEqual(self.sha(f"refs/heads/{BASE}"), seeded)
        self.assertEqual(self.sha("refs/heads/late"), later)
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_the_integration_branch_moving_during_the_check_queues_again_and_merges(self):
        worktree = self.start("steady", B)
        reviewed = self.head(worktree)
        newer = self.commit_on(BASE, "another task")
        self.during_the_first_check("update-ref", f"refs/heads/{BASE}", newer)
        result = self.plyline(worktree, "wait", "--head", reviewed)
        self.assertExit(result, 0, "queueing again")
        self.assertEqual(result.out.count("Checking steady"), 2, result)
        self.assertEqual(git(self.store, "rev-parse", f"{BASE}^1", f"{BASE}^2").split(), [newer, reviewed])
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_a_failed_check_ends_with_the_same_command_or_a_stop_for_a_new_commit(self):
        worktree = self.start("broken", {"FAIL": "x"})
        head = self.head(worktree)
        result = self.plyline(worktree, "wait", "--head", head)
        self.assertExit(result, 2, "FAIL is there")
        self.assertSaysHowToGoOn(result, head)
        self.assertNotIn("push and run plyline wait again", result.out)

    def test_a_conflict_ends_with_a_stop_for_the_commit_that_resolves_it(self):
        c = self.start("c", {"lib.py": "def f(): return 1  # tuned\n"})
        a = self.start("a", {"lib.py": "def g(): return 1\n", "feature_core.py": CORE.replace("lib.f()", "lib.g()")})
        self.assertExit(self.plyline(c, "wait"), 0)
        head = self.head(a)
        result = self.plyline(a, "wait", "--head", head)
        self.assertExit(result, 5, f"merge {BASE}")
        self.assertSaysHowToGoOn(result, head)
        self.assertNotIn("push and run plyline wait again", result.out)

    def test_a_timeout_ends_with_the_same_command(self):
        worktree = self.start("patient", B)
        git(self.main, "config", "plyline.timeout", "3")
        with LockHolder(self.store):
            result = self.plyline(worktree, "wait", "--head", self.head(worktree))
        self.assertExit(result, 4, "timed out")
        self.assertSaysHowToGoOn(result, self.head(worktree))

    def test_uncommitted_changes_end_with_a_stop_for_the_commit_that_takes_them_in(self):
        worktree = self.start("dirty", B)
        (worktree / "lib.py").write_text("def f(): return 2\n")
        result = self.plyline(worktree, "wait", "--head", self.head(worktree))
        self.assertExit(result, 8, "lib.py")
        self.assertIn("Commit them, or stash them.\n", result.out)
        self.assertSaysHowToGoOn(result, self.head(worktree))

    def test_a_reason_and_an_approval_need_no_new_commit(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE, **WORKFLOW})
        head = self.head(worktree)
        result = self.plyline(worktree, "wait", "--head", head)
        self.assertExit(result, 11, "ci.yml")
        self.assertIn("undo them and commit. Otherwise write why", result.out)
        self.assertSaysHowToGoOn(result, head)
        digest = re.search(r'--risk "([0-9a-f]{8}) <reason>"', result.out)[1]
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} the task needs it"), 0)
        result = self.plyline(worktree, "wait", "--head", head)
        self.assertExit(result, 10, "test_three")
        self.assertIn("undo them and commit. Otherwise, once", result.out)
        self.assertSaysHowToGoOn(result, head)
        digest = re.search(r"--digest ([0-9a-f]{8})", result.out)[1]
        self.assertExit(self.plyline(worktree, "approve", "lost", "--digest", digest), 0)
        self.assertExit(self.plyline(worktree, "wait", "--head", head), 0)

    def test_a_check_that_cant_run_ends_with_the_command_that_names_the_commit(self):
        worktree = self.start("task", B)
        git(self.main, "config", "--replace-all", "plyline.check", "true && true")
        head = self.head(worktree)
        result = self.plyline(worktree, "wait", "--head", head)
        self.assertExit(result, 8, "shell syntax")
        self.assertIn(f"run plyline wait --head {head} again once they say", result.out.splitlines()[-1])

    def test_help_says_what_head_does(self):
        result = self.plyline(self.main, "wait", "--help")
        self.assertExit(result, 0, "--head")
        self.assertIn("merge only this commit", " ".join(result.out.split()))


class WaitHeadWithRemoteTest(HeadCase):
    """What only happens with a remote in between"""

    def test_a_commit_made_while_it_waits_is_not_pushed(self):
        worktree = self.start("unpushed")
        reviewed = write(worktree, B, "reviewed, not pushed yet")
        # git runs this for each look at the remote; the first comes after wait compared the commits
        script, done = self.tmp / "upload-pack.sh", self.tmp / "committed"
        script.write_text(f'if [ ! -e "{done.as_posix()}" ]; then\n  : > "{done.as_posix()}"\n'
                          f'  git -C "{worktree.as_posix()}" commit -q --allow-empty -m late >&2\nfi\n'
                          'exec git-upload-pack "$@"\n')
        git(worktree, "config", "remote.origin.uploadpack", f"sh '{script.as_posix()}'")
        result = self.plyline(worktree, "wait", "--head", reviewed)
        self.assertExit(result, 0, f"Pushed unpushed {reviewed[:7]}")
        self.assertNotEqual(self.head(worktree), reviewed)
        self.assertKeepsTheWorktree(result, self.head(worktree))
        self.assertEqual(git(self.store, "rev-parse", f"{BASE}^2"), reviewed)

    def test_commits_on_the_remote_branch_the_worktree_lacks_end_with_a_stop_not_a_pull(self):
        worktree = self.start("ahead")
        other = self.clone("other")
        git(other, "switch", "-q", "ahead")
        identify(other, "other")
        found = write(other, MORE, "pushed from elsewhere")
        git(other, "push", "-q", "origin", "HEAD")
        reviewed = write(worktree, B, "not pushed yet")
        before = self.refs()
        self.assertStopped(self.plyline(worktree, "wait", "--head", reviewed), found, reviewed)
        self.assertEqual(self.refs(), before)

    def test_a_refused_push_ends_with_the_remotes_reason_and_how_to_go_on(self):
        worktree = self.start("guarded")
        hook = self.remote / "hooks" / "pre-receive"
        hook.write_text('#!/bin/sh\necho "token lacks the workflow scope"\nexit 1\n')
        hook.chmod(0o755)
        reviewed = write(worktree, B, "not pushed yet")
        result = self.plyline(worktree, "wait", "--head", reviewed)
        self.assertExit(result, 8, "token lacks the workflow scope")
        self.assertSaysHowToGoOn(result, reviewed)

    def test_the_same_command_after_the_merge_says_it_is_already_merged(self):
        worktree = self.start("done", B)
        reviewed = self.head(worktree)
        for text in (f"merged into {BASE} as", f"done is already merged into {BASE}"):
            result = self.plyline(worktree, "wait", "--head", reviewed)
            self.assertExit(result, 0, text)
            self.assertIn("  git worktree remove ", result.out)
            self.assertIn("  git branch -D done", result.out)

    def test_the_same_command_after_the_merge_and_a_new_commit_stops_without_asking_for_a_push(self):
        worktree = self.start("after", B)
        reviewed = self.head(worktree)
        self.assertExit(self.plyline(worktree, "wait", "--head", reviewed), 0)
        later = write(worktree, MORE, "made after the merge")
        before = self.refs()
        self.assertStopped(self.plyline(worktree, "wait", "--head", reviewed), later, reviewed)
        self.assertEqual(self.refs(), before)

    def test_the_commit_merged_by_another_wait_counts_though_the_worktree_moved_on(self):
        worktree = self.start("twice", B)
        reviewed = self.head(worktree)
        merge = git(self.store, "commit-tree", f"{reviewed}^{{tree}}", "-p", BASE, "-p", reviewed, "-m", "merged",
                    env=SOMEONE)

        def merged_elsewhere():
            write(worktree, MORE, "made after the merge")
            git(self.store, "update-ref", f"refs/heads/{BASE}", merge)
            git(self.store, "update-ref", "-d", "refs/heads/twice")
            git(self.store, "update-ref", "-d", "refs/plyline/work/twice")

        # Dead, so the wait takes the lock over after plyline.turn
        with LockHolder(self.store, renew=False):
            result = self.wait_and_once_queued(worktree, reviewed, merged_elsewhere)
        self.assertExit(result, 0, f"twice is already merged into {BASE}")
        self.assertKeepsTheWorktree(result, self.head(worktree))


class WaitHeadInOneRepoTest(WaitHeadTest):
    SELF = True
