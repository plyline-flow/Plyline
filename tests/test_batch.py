"""plyline.batch: the tasks that wait at the same time are checked once, together, and merge together"""
import time
import unittest

from batch_case import NEVER, BatchCase, task_files
from support import BASE, LockHolder, git, write


def conflicting(name):
    return {"lib.py": f"def f(): return 1  # {name}\n"}


class BatchTest(BatchCase):
    def test_tasks_in_line_are_checked_once_and_each_gets_its_own_merge(self):
        tasks = {name: self.start(name, task_files(name)) for name in ("a", "b", "c")}
        heads = {name: git(worktree, "rev-parse", "HEAD") for name, worktree in tasks.items()}
        self.assertAllMerged(self.line_up(tasks))

        self.assertBaseSound(self.seeded, 3)
        [check] = self.checks()
        tip = self.sha(f"refs/heads/{BASE}")
        self.assertEqual((check["HEAD"], check["PLYLINE_HEAD_SHA"], check["PLYLINE_BASE_SHA"]), (tip, tip, self.seeded))
        self.assertIn(check["PLYLINE_BRANCH"], tasks)
        merges = self.merges(self.seeded)
        self.assertEqual({git(self.store, "rev-parse", f"{merge}^2") for merge in merges}, set(heads.values()))
        for message in self.messages():
            subject, _, title, _, *fields = message.splitlines()
            self.assertRegex(subject, rf"^Merge [abc] into {BASE}$")
            self.assertEqual(title, f"Task {subject.split()[1]}")
            self.assertEqual([line.partition(":")[0] for line in fields], ["scope", "base", "check", "check", "batch"])
        ids = self.batch_ids()
        self.assertRegex(ids[0][0], "^[0-9a-f]{8}$")
        self.assertEqual(ids, [ids[0]] * 3)
        # None of it stays behind, or a later batch would count on it
        self.assertEqual(self.in_line(), [])

    def test_the_others_merge_in_the_order_they_joined(self):
        tasks = {name: self.start(name, task_files(name)) for name in ("c", "a", "b")}
        self.assertAllMerged(self.line_up_behind("b", tasks))
        self.assertEqual(self.merged_branches(), ["b", "c", "a"])

    def test_a_merged_wait_ends_without_another_look_at_the_remote(self):
        tasks = {name: self.start(name, task_files(name)) for name in ("a", "b")}
        with LockHolder(self.store):
            waits = {"a": self.wait_in_background(tasks["a"], settings={"plyline.every": str(NEVER)})}
            self.wait_for_line("a")
            waits["b"] = self.wait_in_background(tasks["b"])
            self.wait_for_line("b")
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 1)

    def test_a_task_alone_merges_as_without_batches(self):
        alone = self.start("alone", task_files("alone"))
        self.assertExit(self.result(self.wait_in_background(alone)), 0, f"alone merged into {BASE}")
        self.assertBaseSound(self.seeded, 1)
        self.assertEqual(self.batch_ids(), [[]])
        self.assertEqual(self.checks()[0]["PLYLINE_HEAD_SHA"], git(self.store, "rev-parse", f"{BASE}^2"))

    def test_the_check_begins_once_nobody_joined_for_a_while(self):
        first, second = self.start("first", task_files("first")), self.start("second", task_files("second"))
        self.start("busy", task_files("busy"))
        waits = {"first": self.wait_in_background(first, settle=6)}
        self.wait_for_line("first")
        time.sleep(3)
        waits["second"] = self.wait_in_background(second, settle=6)
        self.wait_for_line("second")
        joined = time.monotonic()
        self.until(self.runs.exists, "the check")
        # Counted from the second, not from the first
        self.assertGreater(time.monotonic() - joined, 4)
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 1)

    def test_the_first_one_waits_no_longer_than_the_limit(self):
        worktree = self.start("first", task_files("first"))
        self.start("busy", task_files("busy"))
        wait = self.wait_in_background(worktree, longest=3)
        self.wait_for_line("first")
        joined = time.monotonic()
        self.until(self.runs.exists, "the check")
        self.assertGreater(time.monotonic() - joined, 1)
        self.assertExit(self.result(wait), 0)

    def test_nobody_waits_for_tasks_that_are_stalled_or_need_a_person(self):
        asking = self.start("asking", task_files("asking"))
        self.assertExit(self.plyline(asking, "status", "waiting: approval"), 0)
        other = self.start("other", task_files("other"), base=self.another_base())
        self.assertTrue(other.exists())
        mine = self.start("mine", task_files("mine"))
        # Each settles for ever, as long as it counts one of those as at work
        self.assertExit(self.result(self.wait_in_background(mine)), 0)
        self.assertExit(self.plyline(asking, "status", "at it again"), 0)
        late = self.start("late", task_files("late"))
        time.sleep(3)
        write(late, {"more.txt": "more\n"}, "the only one that did something lately")
        self.assertExit(self.result(self.wait_in_background(late, settings={"plyline.stale": "2"})), 0)

    def another_base(self):
        git(self.store, "branch", "plyline/other", BASE)
        return "plyline/other"

    def test_a_task_that_comes_during_the_check_is_in_the_next_batch(self):
        waits = self.checked_together({name: self.start(name, task_files(name)) for name in ("a", "b")})
        late = {name: self.start(name, task_files(name)) for name in ("late", "later")}
        for name, worktree in late.items():
            waits[name] = self.wait_in_background(worktree)
        self.wait_for_line(*late)
        self.go_on()
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 2)
        first, _, second, _ = [batch for [batch] in self.batch_ids()]
        self.assertEqual(self.batch_ids(), [[first]] * 2 + [[second]] * 2)
        self.assertNotEqual(first, second)
        self.assertEqual(set(self.merged_branches()[:2]), {"a", "b"})

    def test_a_conflicting_task_holds_up_nobody_and_ends_with_5_itself(self):
        tasks = {"one": self.start("one", conflicting("one")), "two": self.start("two", conflicting("two")),
                 "free": self.start("free", task_files("free"))}
        waits = self.line_up(tasks)
        results = {name: self.result(wait) for name, wait in waits.items()}
        self.assertExit(results.pop("free"), 0)
        self.assertEqual(sorted(result.code for result in results.values()), [0, 5], results)
        lost = next(name for name, result in results.items() if result.code == 5)
        self.assertIn(f"{lost} conflicts with {BASE}", results[lost].out)
        self.assertIn(f"refs/heads/{lost}", self.refs())
        self.assertBaseSound(self.seeded, 2)
        self.assertEqual(len(self.checks()), 1)

    def test_a_task_that_waits_for_an_approval_joins_once_it_has_it(self):
        fewer = self.start("fewer", {"test_lib.py": "import unittest\n"})
        reason = self.plyline(fewer, "wait")
        self.assertExit(reason, 11)
        digest = reason.out.split('plyline status --risk "')[1].split()[0]
        self.assertExit(self.plyline(fewer, "status", "--risk", f"{digest} they tested nothing"), 0)
        asking = self.wait_in_background(fewer, "--for-approval")
        self.until(lambda: "Waiting for that approval" in asking.out.read_text(), "the question")
        approval = asking.out.read_text().split("--digest ")[1].split()[0]

        others = {name: self.start(name, task_files(name)) for name in ("a", "b")}
        self.assertAllMerged(self.line_up(others))
        self.assertIsNone(asking.poll())
        self.assertEqual(sorted(self.merged_branches()), ["a", "b"])

        last = self.start("c", task_files("c"))
        with LockHolder(self.store):
            waits = {"c": self.wait_in_background(last), "fewer": asking}
            self.assertExit(self.plyline(self.main, "approve", "fewer", "--digest", approval), 0)
            self.wait_for_line("c", "fewer")
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 2)
        self.assertEqual([message.count("\napproved: ") for message in self.messages()
                          if message.startswith("Merge fewer")], [1])

    def test_an_approval_that_is_gone_keeps_only_that_task_out(self):
        fewer = self.start("fewer", {"test_lib.py": "import unittest\n"})
        digest = self.plyline(fewer, "wait").out.split('plyline status --risk "')[1].split()[0]
        self.assertExit(self.plyline(fewer, "status", "--risk", f"{digest} they tested nothing"), 0)
        approval = self.plyline(fewer, "wait").out.split("--digest ")[1].split()[0]
        self.assertExit(self.plyline(self.main, "approve", "fewer", "--digest", approval), 0)
        others = {name: self.start(name, task_files(name)) for name in ("a", "b")}
        with LockHolder(self.store):
            # Never looks again, so it stands in line with an approval that is no longer there
            self.wait_in_background(fewer, settings={"plyline.every": str(NEVER)})
            waits = {name: self.wait_in_background(worktree) for name, worktree in others.items()}
            self.wait_for_line("fewer", *others)
            git(self.store, "update-ref", "-d", "refs/plyline/approved/fewer")
        self.assertAllMerged(waits)
        self.assertEqual(sorted(self.merged_branches()), ["a", "b"])

    def test_each_task_gets_its_merge_also_when_another_one_holds_its_commits(self):
        inner = self.start("inner", task_files("inner"))
        same = self.start("same")
        outer = self.start("outer", task_files("outer"))
        commit = git(inner, "rev-parse", "HEAD")
        git(same, "merge", "-q", "--ff-only", commit)
        git(outer, "merge", "-q", "--no-edit", commit)
        for worktree in (same, outer):
            self.push(worktree)
        self.assertAllMerged(self.line_up_behind("outer", {"outer": outer, "inner": inner, "same": same}))
        self.assertBaseSound(self.seeded, 3)
        self.assertEqual(len(self.checks()), 1)
        self.assertEqual(self.merged_branches()[2], "outer")
        changed = [git(self.store, "diff", "--name-only", f"{merge}^1", merge) for merge in self.merges(self.seeded)]
        self.assertEqual(changed, ["feature_inner.py", "", "feature_outer.py"])
        listed = self.plyline(self.main, "deliver", "--since", self.seeded).out
        self.assertIn("3 tasks", listed.splitlines()[0])
        for name in ("inner", "same", "outer"):
            self.assertIn(f"Task {name} ({name})", listed)

    def test_a_task_goes_along_with_the_one_that_solved_its_conflict(self):
        inner = self.start("inner", conflicting("inner"))
        first = self.start("first", conflicting("first"))
        outer = self.start("outer", task_files("outer"))
        self.assertExit(self.result(self.wait_in_background(first, settle=0)), 0)
        git(outer, "merge", "-q", "--no-edit", git(inner, "rev-parse", "HEAD"))
        git(outer, "fetch", "-q", str(self.store), BASE)
        git(outer, "merge", "-q", "FETCH_HEAD", check=False)
        write(outer, conflicting("both"), "solve the conflict")
        self.push(outer)
        self.assertAllMerged(self.line_up_behind("outer", {"inner": inner, "outer": outer}))
        self.assertEqual(self.merged_branches(), ["first", "outer", "inner"])
        self.assertBaseSound(self.seeded, 3)
        self.assertEqual(len(self.checks()), 2)

    def test_waits_with_and_without_batches_share_a_base(self):
        tasks = {name: self.start(name, task_files(name)) for name in ("a", "b", "c", "d")}
        off = {"plyline.batch": "false"}
        with LockHolder(self.store):
            waits = {name: self.wait_in_background(tasks[name], settle=2, settings=off if name in "cd" else None)
                     for name in tasks}
            self.wait_for_line("a", "b")
        self.assertAllMerged(waits)
        self.assertBaseSound(self.seeded, 4)
        ids = {branch: batch for branch, batch in zip(self.merged_branches(), self.batch_ids())}
        self.assertEqual((ids["c"], ids["d"]), ([], []))
        self.assertEqual(ids["a"], ids["b"])
        self.assertEqual(len(self.checks()), 3)

    def test_the_head_someone_named_merges_in_a_batch_and_another_one_does_not(self):
        reviewed, moved, other = (self.start(name, task_files(name)) for name in ("reviewed", "moved", "other"))
        heads = {worktree: git(worktree, "rev-parse", "HEAD") for worktree in (reviewed, moved)}
        with LockHolder(self.store):
            waits = {"reviewed": self.wait_in_background(reviewed, "--head", heads[reviewed]),
                     "other": self.wait_in_background(other)}
            stopped = self.wait_in_background(moved, "--head", heads[moved], settings={"plyline.every": "15"})
            self.wait_for_line("reviewed", "other", "moved")
            write(moved, {"more.txt": "more\n"}, "made after the review")
            self.push(moved)
        self.assertAllMerged(waits)
        self.assertExit(self.result(stopped), 8, heads[moved])
        self.assertEqual(sorted(self.merged_branches()), ["other", "reviewed"])

    def test_two_waits_of_one_task_merge_it_once(self):
        twice, other = self.start("twice", task_files("twice")), self.start("other", task_files("other"))
        with LockHolder(self.store):
            waits = [self.wait_in_background(worktree) for worktree in (twice, twice, other)]
            self.wait_for_line("twice", "other")
            self.until(lambda: all("waiting for the lock" in wait.out.read_text() for wait in waits), "the queue")
        for wait in waits:
            self.assertExit(self.result(wait), 0)
        self.assertEqual(sorted(self.merged_branches()), ["other", "twice"])
        self.assertEqual(len(self.checks()), 1)

    def test_a_batch_that_fails_merges_nothing_and_every_agent_reads_why(self):
        breaks = self.start("breaks", {"lib.py": "def f(): return 2\n", "feature_core.py": "def main(): pass\n"})
        relies = self.start("relies", task_files("relies", "import lib\ndef main(): assert lib.f() == 1, 'f changed'\n"))
        tasks = {"breaks": breaks, "relies": relies}
        waits = self.checked_together(tasks)
        late = self.start("late", task_files("late"))
        waiting = self.wait_in_background(late, settle=1)
        self.wait_for_line("late")
        self.go_on()
        for name, wait in waits.items():
            result = self.result(wait)
            self.assertExit(result, 2, "f changed")
            self.assertRegex(result.out, r"Output: .*-check2\.log")
            listed = result.out.split("What each changes:")[1]
            self.assertRegex(listed, r"breaks \w{7}: Task breaks\n    feature_core\.py\n    lib\.py\n")
            self.assertRegex(listed, r"relies \w{7}: Task relies\n    feature_relies\.py\n")
            self.assertIn("Next: ", listed)
            self.assertIn(f"refs/heads/{name}", self.refs())
        self.assertExit(self.result(waiting), 0)
        self.assertEqual(self.merged_branches(), ["late"])
        self.assertEqual(self.in_line(), [])
        shown = self.plyline(self.main, "list").out
        self.assertEqual(shown.count("last wait failed"), 2, shown)

        # Whoever broke nothing comes through once the other is out of the way
        self.assertExit(self.result(self.wait_in_background(relies, settle=1)), 0)
        self.assertBaseSound(self.seeded, 2)

    def test_after_a_failure_a_wait_with_head_says_to_have_a_new_commit_released(self):
        tasks = {name: self.start(name, {**task_files(name), "FAIL": ""} if name == "bad" else task_files(name))
                 for name in ("bad", "good")}
        with LockHolder(self.store):
            waits = [self.wait_in_background(tasks["bad"], "--head", git(tasks["bad"], "rev-parse", "HEAD")),
                     self.wait_in_background(tasks["good"])]
            self.wait_for_line(*tasks)
        bad, good = map(self.result, waits)
        self.assertExit(bad, 2, "FAIL is there")
        self.assertIn("until they release it for --head", bad.out.splitlines()[-1])
        self.assertExit(good, 2, "FAIL is there")
        self.assertNotIn("--head", good.out)

    def test_deliver_ends_at_no_commit_in_the_middle_of_a_batch(self):
        before = self.start("before", task_files("before"))
        self.assertExit(self.result(self.wait_in_background(before)), 0)
        self.assertAllMerged(self.line_up({name: self.start(name, task_files(name)) for name in ("a", "b", "c")}))
        self.assertAllMerged(self.line_up({name: self.start(name, task_files(name)) for name in ("d", "e")}))
        alone, first, second, last, *_ = self.merges(self.seeded)
        for middle in (first, second):
            result = self.plyline(self.main, "deliver", "--since", self.seeded, "--until", middle)
            self.assertExit(result, 8, f"--until {last}")
            self.assertNotIn("Task a", result.out)
        for end, count in ((alone, "1 task"), (last, "4 tasks")):
            result = self.plyline(self.main, "deliver", "--since", self.seeded, "--until", end)
            self.assertExit(result, 0, f"{count}\n")
        self.assertExit(self.plyline(self.main, "deliver", "--since", self.seeded), 0, "6 tasks\n")

    def test_stats_count_every_merge_of_a_batch(self):
        tasks = {name: self.start(name, task_files(name)) for name in ("a", "b", "c")}
        self.assertAllMerged(self.line_up(tasks))
        self.assertIn("Results: merged 3", self.plyline(self.main, "stats").out)


class BatchInOneRepoTest(BatchTest):
    SELF = True


class BatchSettingTest(BatchCase):
    def test_init_turns_batches_on_and_off(self):
        git(self.main, "config", "--unset", "plyline.batch")
        self.assertNotIn("batch", self.plyline(self.main, "init").out)
        result = self.plyline(self.main, "init", "--batch")
        self.assertExit(result, 0, "plyline.batch true")
        self.assertIn("plyline.batch is true: tasks of this clone that wait at the same time", result.out)
        self.assertEqual(git(self.main, "config", "plyline.batch"), "true")
        result = self.plyline(self.main, "init", "--no-batch")
        self.assertExit(result, 0)
        self.assertNotIn("batch", result.out)
        self.assertExit(self.plyline(self.main, "init", "--batch", "--no-batch"), 8, "not allowed with")

    def test_a_value_that_is_no_boolean_says_how_to_correct_it(self):
        git(self.main, "config", "plyline.batch", "maybe")
        self.assertExit(self.plyline(self.main, "list"), 8, "plyline.batch is neither true nor false")

    def test_with_no_check_to_share_each_task_merges_on_its_own_at_once(self):
        git(self.main, "config", "--unset-all", "plyline.check")
        git(self.main, "config", "plyline.check", "none")
        worktree = self.start("a", task_files("a"))
        self.start("busy", task_files("busy"))
        self.assertExit(self.result(self.wait_in_background(worktree)), 0, "nothing tests a")
        self.assertEqual(self.batch_ids(), [[]])

    def test_without_the_setting_each_task_is_checked_alone(self):
        git(self.main, "config", "--unset", "plyline.batch")
        tasks = {name: self.start(name, task_files(name)) for name in ("a", "b")}
        with LockHolder(self.store):
            waits = {name: self.wait_in_background(worktree) for name, worktree in tasks.items()}
            self.until(lambda: all("waiting for the lock" in wait.out.read_text() for wait in waits.values()), "the queue")
        self.assertAllMerged(waits)
        self.assertEqual(len(self.checks()), 2)
        self.assertEqual(self.batch_ids(), [[], []])
        self.assertFalse((self.main / ".git" / "plyline" / "batch").exists())


if __name__ == "__main__":
    unittest.main()
