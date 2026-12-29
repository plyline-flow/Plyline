"""What an agent does next is printed by the command at the moment it applies, as the last lines it reads"""
import re
import subprocess
import time
from pathlib import Path

from support import BASE, CORE, PYTHON, TESTS, LockHolder, PlylineTest, git, identify, plyline_command, write

WORKFLOW = {".github/workflows/ci.yml": "on: push\n"}
DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")
RENAME = {"lib.py": "def g(): return 1\n", "feature_core.py": CORE.replace("lib.f()", "lib.g()")}
CALLS_F = {"feature_d.py": "import lib\ndef main():\n    assert lib.f() == 1\n"}


def tail(result, count):
    return "\n".join(result.out.rstrip().splitlines()[-count:])


class NextStepsTest(PlylineTest):
    def merge_command(self):
        return f"git merge {BASE}" if self.SELF else f"git pull --no-rebase origin {BASE}"

    def give_reason(self, worktree):
        stopped = self.plyline(worktree, "wait")
        self.assertExit(stopped, 11)
        digest = re.search(r'--risk "([0-9a-f]{8}) <reason>"', stopped.out)[1]
        self.assertExit(self.plyline(worktree, "status", "--risk", f"{digest} the task needs it"), 0)

    def test_a_merge_ends_with_what_to_tell_the_person_and_the_cleanup_that_works(self):
        worktree = self.start("feat/done", {"feature_done.py": "def main(): pass\n"})
        top = git(worktree, "rev-parse", "--show-toplevel")
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 0, f"merged into {BASE}")
        end = tail(result, 5)
        self.assertIn("tell the person who gave you the task what to try", end)
        self.assertNotIn("nothing tested the merge", result.out)
        self.assertIn(f"  git worktree remove {top}", end)
        self.assertIn("start a new task", result.out.rstrip().splitlines()[-1])
        commands = [line.strip() for line in end.splitlines() if line.startswith("  git ")]
        if self.SELF:
            self.assertNotIn("git branch -D", end)
        else:
            self.assertIn("  git branch -D feat/done", end)
        for command in commands:
            subprocess.run(command.split(), cwd=self.main, check=True, capture_output=True)
        self.assertFalse(Path(top).exists())
        self.assertEqual(git(self.main, "branch", "--list", "feat/done"), "")

    def test_a_merge_without_checks_tells_the_agent_to_say_nothing_tested_it(self):
        git(self.main, "config", "--replace-all", "plyline.check", "none")
        result = self.plyline(self.start("unchecked", {"feature_u.py": "def main(): pass\n"}), "wait")
        self.assertExit(result, 0)
        self.assertIn("nothing tested the merge", tail(result, 5))

    def test_a_failed_check_ends_with_the_three_cases_and_the_merge_command_for_this_remote(self):
        d = self.start("d", CALLS_F)
        a = self.start("a", RENAME)
        self.assertExit(self.plyline(d, "wait"), 0)
        result = self.plyline(a, "wait")
        self.assertExit(result, 2)
        end = tail(result, 5)
        self.assertIn("if your change caused it, fix it", end)
        self.assertIn(f"If a task merged before yours caused it, first merge {BASE} into your branch", end)
        self.assertIn(f"  {self.merge_command()}\n", end)
        self.assertIn("run plyline wait once more without changing anything", end)
        self.assertEqual(result.out.rstrip().splitlines()[-1], "Don't change other tasks' tests to get through.")

    def test_a_conflict_ends_with_the_merge_command_for_this_remote(self):
        c = self.start("c", {"lib.py": "def f(): return 1  # tuned\n"})
        a = self.start("a", RENAME)
        self.assertExit(self.plyline(c, "wait"), 0)
        result = self.plyline(a, "wait")
        self.assertExit(result, 5, f"a conflicts with {BASE}")
        self.assertIn(f"merge {BASE} into your branch, resolve the conflicts, test, commit, push and run plyline"
                      f" wait again:", tail(result, 2))
        self.assertEqual(result.out.rstrip().splitlines()[-1], f"  {self.merge_command()}")

    def test_a_timeout_ends_with_telling_the_person(self):
        worktree = self.start("late", {"feature_late.py": "def main(): pass\n"})
        git(self.main, "config", "plyline.timeout", "3")
        with LockHolder(self.store):
            result = self.plyline(worktree, "wait")
        self.assertExit(result, 4)
        self.assertIn("tell the person who gave you the task", tail(result, 1))

    def test_a_stop_with_8_ends_with_what_to_fix_and_when_to_tell_the_person(self):
        worktree = self.start("dirty", {"feature_dirty.py": "def main(): pass\n"})
        (worktree / "lib.py").write_text("def f(): return 2\n")
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 8, "lib.py")
        end = tail(result, 2)
        self.assertIn("if what it names is yours to fix", end)
        self.assertIn("if it ends with 8 again, tell the person who gave you the task and include the output", end)

    def test_lost_tests_end_with_the_status_to_set_and_to_stop(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        self.give_reason(worktree)
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 10, "test_three")
        end = tail(result, 5)
        self.assertIn('plyline status "waiting: approval"', end)
        self.assertIn("why each test goes or is skipped", end)
        self.assertIn("run this in the background", end)
        self.assertIn("  plyline wait --for-approval\n", end)
        self.assertIn("If they say no, end that command before you change the task", end)
        self.assertIn("If you can't run it in the background, stop until they answer", end)

    def test_risky_changes_end_with_how_to_write_the_reason(self):
        result = self.plyline(self.start("ci", WORKFLOW), "wait")
        self.assertExit(result, 11, ".github/workflows/ci.yml")
        end = tail(result, 2)
        self.assertIn("for the person who reads the merge", end)
        self.assertIn("what each change is for", end)
        self.assertIn("new reason with the new digest", end)

    def started_hours_ago(self, branch, hours):
        date = f"@{int(time.time() - hours * 3600)} +0000"
        aged = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
        result = self.plyline(self.main, "start", branch, f"Task {branch}", f"scope of {branch}", env=aged)
        self.assertExit(result, 0)
        worktree = Path(result.out.split("Worktree: ")[1].splitlines()[0])
        identify(worktree, branch)
        (worktree / f"feature_{branch}.py").write_text("def main(): pass\n")
        git(worktree, "add", "-A")
        git(worktree, "commit", "-q", "-m", f"work of {branch}", env=aged)
        self.push(worktree)

    def test_list_tells_agents_what_a_stalled_task_means_only_when_one_is_stalled(self):
        self.start("busy")
        listed = self.plyline(self.main, "list")
        self.assertExit(listed, 0)
        self.assertNotIn("never take it over", listed.out)
        self.started_hours_ago("quiet", 3)
        listed = self.plyline(self.main, "list")
        end = tail(listed, 2)
        self.assertIn("is still taken: never take it over on your own", end)
        self.assertIn("its branch, status and idle time, once for each such task", end)
        self.assertIn("only they can tell whether its agent is gone", end)
        self.assertEqual(listed.out.count("never take it over"), 1)

    def deliver(self):
        command, environ = plyline_command("deliver")
        return subprocess.run(command, cwd=self.main, env=environ, capture_output=True, text=True, timeout=300)

    def test_deliver_ends_with_the_rules_for_passing_it_on_outside_the_listing(self):
        self.assertExit(self.plyline(self.start("plain", {"feature_p.py": "def main(): pass\n"}), "wait"), 0)
        before = self.deliver()
        worktree = self.start("ci", WORKFLOW)
        self.give_reason(worktree)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        after = self.deliver()
        self.assertEqual(after.returncode, 0, after.stderr)
        # The listing goes to stdout, which the beta-pr workflow puts into the pull request
        self.assertNotIn("pass all of it", after.stdout)
        self.assertTrue(after.stdout.rstrip().splitlines()[-1].startswith("    "), after.stdout)
        self.assertIn("pass all of it on to the person", after.stderr)
        self.assertIn("[risk]", after.stderr)
        self.assertNotIn("[tests]", after.stderr)
        self.assertNotIn("[no check]", after.stderr)
        self.assertIn(f"A person decides when {BASE} goes on, and how", after.stderr)
        self.assertNotIn("[risk]", before.stderr)
        self.assertIn("pass all of it on to the person", before.stderr)

    def test_deliver_names_the_marks_of_an_approved_lost_test_to_the_agent(self):
        worktree = self.start("lost", {"test_lib.py": DROP_THREE})
        self.give_reason(worktree)
        digest = re.search(r"--digest ([0-9a-f]{8})", self.plyline(worktree, "wait").out)[1]
        self.assertExit(self.plyline(worktree, "approve", "lost", "--digest", digest), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertIn("the entries marked [tests] and [approved].", self.deliver().stderr)

    def test_rules_keep_what_no_command_can_print_and_one_merge_paragraph(self):
        rules = self.plyline(self.main, "rules").out
        for kept in ("Continue another task only when the person hands it to you",
                     "Run `plyline start <branch>",
                     "Commit and push each time a step works",
                     "at least hourly while you have nothing to push",
                     "Every feature ships with tests",
                     "run `plyline drop` in its worktree",
                     "commit everything and run `plyline wait` in its worktree, in the background if you can",
                     "run `plyline wait --for-approval` in the background",
                     "ends by printing what to do next: do exactly that",
                     "Never merge the integration branch into any branch but your task's",
                     "run `plyline deliver`",
                     "Never push to the integration branch",
                     "Run `plyline approve` only with `--digest`",
                     "Never approve in `plyline dashboard`",
                     "Don't press its keys for them",
                     "Never rename or move tests",
                     "never touch a lock"):
            self.assertIn(kept, rules)
        merge = rules[rules.index("**Merge**"):rules.index("**Never**")]
        self.assertEqual(len([line for line in merge.splitlines() if line.startswith("-")]), 1, merge)
        self.assertNotIn("  - ", rules)
        self.assertNotIn("[stalled", rules)


class NextStepsWithRemoteTest(PlylineTest):
    def test_a_git_failure_ends_with_the_steps_for_8(self):
        worktree = self.start("cut-off", {"feature_c.py": "def main(): pass\n"})
        git(worktree, "remote", "set-url", "origin", str(self.tmp / "gone.git"))
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 8, "plyline failed")
        self.assertIn("if it ends with 8 again, tell the person who gave you the task", tail(result, 1))

    def during_the_first_check(self, cwd, *git_args):
        """Has the check run git there the first time, so that something moves while the wait checks"""
        script, done = self.tmp / "once.py", self.tmp / "once-done"
        script.write_text("import os, subprocess\n"
                          f"if not os.path.exists({str(done)!r}):\n"
                          f"    open({str(done)!r}, 'w').close()\n"
                          f"    subprocess.run(['git', *{list(git_args)!r}], cwd={str(cwd)!r}, check=True)\n")
        git(self.main, "config", "--add", "plyline.check", f'"{PYTHON}" "{script}"')

    def test_a_merge_that_left_a_later_commit_behind_keeps_the_worktree(self):
        worktree = self.start("late", {"feature_late.py": "def main(): pass\n"})
        checked = git(worktree, "rev-parse", "HEAD")
        self.during_the_first_check(worktree, "commit", "-q", "--allow-empty", "-m", "made during the check")
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 0, f"late merged into {BASE}")
        left = git(worktree, "rev-parse", "HEAD")
        self.assertNotEqual(left, checked)
        self.assertEqual(git(self.store, "rev-parse", f"{BASE}^2"), checked)
        end = tail(result, 2)
        self.assertIn("tell the person who gave you the task what to try now", end)
        self.assertIn(f"The worktree is at {left}, which didn't merge: don't remove the worktree", end)
        self.assertNotIn("git worktree remove", result.out)
        self.assertNotIn("git branch -D", result.out)

    def test_a_worktree_behind_what_merged_can_go(self):
        worktree = self.start("behind", {"feature_behind.py": "def main(): pass\n"})
        other = self.clone("other")
        git(other, "switch", "-q", "behind")
        identify(other, "other")
        newer = write(other, {"feature_newer.py": "def main(): pass\n"}, "pushed from elsewhere")
        self.during_the_first_check(other, "push", "-q", "origin", "HEAD")
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 0, f"behind merged into {BASE}")
        self.assertEqual(git(self.store, "rev-parse", f"{BASE}^2"), newer)
        self.assertNotEqual(git(worktree, "rev-parse", "HEAD"), newer)
        self.assertIn("  git worktree remove ", result.out)


class NextStepsInOneRepoTest(NextStepsTest):
    SELF = True
