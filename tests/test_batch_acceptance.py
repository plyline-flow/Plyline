"""plyline.batch as its users see it: real repos, real waits at once, and what the integration branch holds afterwards.

Only the two waiting times are shortened, as attributes of plyline.batching; there is no setting for them.
"""
import json
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

from support import (BASE, CHECK_COMMAND, CORE, INSTALLED, PYTHON, SRC, TESTS, LockHolder, PlylineTest, Result, git,
                     identify, plyline_command, write)

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from plyline import wait_state  # noqa: E402

LONG = 150
# So far beyond what a slow machine needs to start a few waits that a check which begins earlier didn't wait for it
NEVER = 90
# How long a wait gets, once it shows on this machine, until it surely stands in the queue
REGISTERED = 2

# RENAME and CALLER pass alone and break together; RENAME and TUNE change the same line; PLAIN goes with everything
RENAME = {"lib.py": "def g(): return 1\n", "feature_core.py": CORE.replace("lib.f()", "lib.g()")}
CALLER = {"feature_caller.py": "import lib\ndef main():\n    assert lib.f() == 1\n"}
TUNE = {"lib.py": "def f(): return 1  # tuned\n"}
DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")

LAUNCHER = '''import sys
try:
    from plyline import batching
    batching.SETTLE, batching.LONGEST = float(sys.argv[1]), float(sys.argv[2])
except ImportError:  # a plyline without the feature, where the tests have to fail on what it does
    pass
from plyline.cli import main
sys.exit(main(sys.argv[3:]))
'''
# Writes down each run, stays while the hold file is there, then does what the usual check does
COUNTED = '''import json, os, subprocess, sys, time
head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
run = {{"at": time.time(), "head": head, "files": os.listdir("."),
       "env": {{key: value for key, value in os.environ.items() if key.startswith("PLYLINE_")}}}}
with open({log!r}, "a") as log:
    log.write(json.dumps(run) + "\\n")
end = time.monotonic() + {limit}
while os.path.exists({hold!r}) and time.monotonic() < end:
    time.sleep(0.05)
sys.exit(subprocess.call([sys.executable, "check.py"]))
'''


def feature(name):
    return {f"feature_{name}.py": "def main(): pass\n"}


class Run:
    """One run of the check, as the check saw it"""

    def __init__(self, line):
        seen = json.loads(line)
        self.at, self.head, self.env = seen["at"], seen["head"], seen["env"]
        self.features = {name[len("feature_"):-3] for name in seen["files"] if name.startswith("feature_")} - {"core"}

    def __repr__(self):
        return f"{self.env.get('PLYLINE_BRANCH')} checked {sorted(self.features)} at {self.at:.1f}"


class BatchCase(PlylineTest):
    settle, longest = 20, 60
    batch = True

    def setUp(self):
        super().setUp()
        # Every commit the integration branch ever pointed to, also in a bare repo
        git(self.store, "config", "core.logAllRefUpdates", "always")
        self.seeded = self.sha(f"refs/heads/{BASE}")
        self.log, self.held, self.launcher = (self.tmp / name for name in ("runs.jsonl", "hold", "launcher.py"))
        counted = self.tmp / "counted.py"
        counted.write_text(COUNTED.format(log=str(self.log), hold=str(self.held), limit=LONG))
        self.launcher.write_text(LAUNCHER)
        self.check_command = f'"{PYTHON}" "{counted}"'
        self.set_up_batch(self.main)

    def set_up_batch(self, clone):
        git(clone, "config", "--replace-all", "plyline.check", self.check_command)
        if self.batch:
            git(clone, "config", "plyline.batch", "true")

    # Running waits

    def background(self, worktree, *args):
        _, environ = plyline_command()
        python = PYTHON
        if INSTALLED:
            python = Path(INSTALLED).resolve().parent / ("python.exe" if sys.platform == "win32" else "python")
        process = subprocess.Popen(
            [str(python), str(self.launcher), str(self.settle), str(self.longest), "wait", *args], cwd=worktree,
            env=environ, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        process.started = time.time()

        self.addCleanup(self.kill, process)
        return process

    def kill(self, wait):
        """As kill -9 does, which Windows has no signal for"""
        wait.kill()
        if not wait.stdout.closed:
            wait.communicate()

    def ended(self, wait, code=None, *texts):
        out, _ = wait.communicate(timeout=LONG)
        result = Result(wait.returncode, out)
        if code is not None:
            self.assertExit(result, code)
        for text in texts:
            self.assertIn(text, out)
        return result

    def until(self, holds, what):
        deadline = time.monotonic() + LONG
        while not holds():
            self.assertLess(time.monotonic(), deadline, f"{what}; the check ran: {self.runs()}")
            time.sleep(0.05)

    def waiting(self):
        """The branches with a wait that runs in the person's clone"""
        return {state.branch for state in wait_state.read(self.main / ".git") if state.running}

    def queue(self, worktree, branch, *args):
        """A wait that stands in the queue by the time this returns"""
        wait = self.background(worktree, *args)
        self.until(lambda: wait.poll() is not None or branch in self.waiting(), f"{branch} never queued")
        time.sleep(REGISTERED)
        return wait

    def queue_together(self, trees):
        """Waits for these worktrees that all stand in the queue before any of them can have its turn"""
        with LockHolder(self.store):
            waits = {name: self.background(tree) for name, tree in trees.items()}
            self.until(lambda: self.waiting() >= set(trees), "not every wait queued")
            time.sleep(REGISTERED)
        return waits

    def queue_and_hold(self, trees):
        """As queue_together, with the first check at work until let_go(). Returns the waits and the checker's branch"""
        self.held.write_text("")
        waits = self.queue_together(trees)
        self.until(self.runs, "no check began")
        return waits, self.runs()[0].env["PLYLINE_BRANCH"]

    def let_go(self):
        self.held.unlink()

    def runs(self):
        if not self.log.exists():
            return []
        # The last piece is empty, or a line still being written
        return [Run(line) for line in self.log.read_text().split("\n")[:-1]]

    def start_plain(self, *names):
        return {name: self.start(name, feature(name)) for name in names}

    # What the integration branch holds

    def published(self):
        """The commits the integration branch pointed to since the seed, oldest first"""
        if self.sha(f"refs/heads/{BASE}") == self.seeded:
            return []
        pointed = git(self.store, "log", "-g", "--format=%H", BASE).split()[::-1]
        return [sha for sha in pointed if sha != self.seeded]

    def assertPublishedSound(self, moves=None):
        """The branch moved this many times, if that is given, only ever to commits the check ran on and that pass
        it, and nobody holds its lock"""
        commits = self.published()
        if moves is not None:
            self.assertEqual(len(commits), moves, commits)
        self.assertLessEqual(set(commits), {run.head for run in self.runs()})
        probe = self.tmp / "probe"
        git(self.store, "worktree", "add", "-q", "--detach", str(probe), BASE)
        for sha in commits:
            git(probe, "checkout", "-q", "--detach", "--force", sha)
            git(probe, "clean", "-fdxq")
            checked = subprocess.run([PYTHON, "check.py"], cwd=probe, capture_output=True, text=True,
                                     env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
            self.assertEqual(checked.returncode, 0, f"{BASE} was at {sha}, which fails:\n{checked.stderr}")
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def message(self, sha):
        return git(self.store, "log", "-1", "--format=%B", sha)

    def merged(self):
        """{branch: batch id or None} for each commit on the first-parent line, each of them a merge of one task"""
        found = {}
        for sha in self.merges(self.seeded):
            self.assertEqual(len(git(self.store, "log", "-1", "--format=%P", sha).split()), 2, self.message(sha))
            subject, _, body = self.message(sha).partition("\n")
            named = re.fullmatch(rf"Merge (\S+) into {re.escape(BASE)}", subject)
            self.assertIsNotNone(named, subject)
            self.assertNotIn(named[1], found, "merged twice")
            self.assertIn(f"Task {named[1]}", body)
            self.assertIn(f"check: {self.check_command}", body.splitlines())
            ids = re.findall(r"^batch: (\S+)$", body, re.MULTILINE)
            self.assertLessEqual(len(ids), 1, body)
            found[named[1]] = ids[0] if ids else None
        return found

    def assertOneBatch(self, names):
        """These, and only these, merged under one batch id"""
        merged = self.merged()
        ids = {merged.get(name) for name in names}
        self.assertEqual(len(ids), 1, merged)
        self.assertNotIn(None, ids, merged)
        self.assertEqual({name for name, batch in merged.items() if batch in ids}, set(names))

    def assertCleanedUp(self, *names):
        left = [ref for ref in self.refs() if ref.startswith(("refs/heads/", "refs/plyline/")) and ref.endswith(names)]
        self.assertEqual(left, [])

    def assertStillThere(self, name, head):
        self.assertEqual(self.sha(f"refs/heads/{name}"), head)
        self.assertIn(f"refs/plyline/work/{name}", self.refs())
        self.assertNotIn(name, self.merged())

    def task_refs(self):
        """The branches, and what plyline keeps about tasks and the lock where everyone sees it"""
        return {**self.refs("refs/heads/"), **self.refs("refs/plyline/work/"), **self.refs("refs/plyline/lock/")}

    def base_files(self):
        return git(self.store, "ls-tree", "--name-only", BASE).split()


class BatchTest(BatchCase):
    def test_tasks_that_queue_at_once_are_checked_once_and_each_gets_its_own_merge(self):
        self.settle = self.longest = NEVER
        names = ("one", "two", "three", "four")
        trees = self.start_plain(*names)
        waits = {name: self.background(tree) for name, tree in trees.items()}
        for name, wait in waits.items():
            self.ended(wait, 0, f"{name} merged into {BASE}")
        self.assertEqual(len(self.runs()), 1, self.runs())
        run, tip = self.runs()[0], self.sha(f"refs/heads/{BASE}")
        # All of them had come, so there was nothing to wait for
        self.assertLess(run.at - min(wait.started for wait in waits.values()), NEVER)
        self.assertEqual(run.features, set(names))
        self.assertEqual((run.head, run.env["PLYLINE_HEAD_SHA"], run.env["PLYLINE_BASE_SHA"]), (tip, tip, self.seeded))
        self.assertIn(run.env["PLYLINE_BRANCH"], names)
        self.assertEqual(len(self.merged()), 4)
        self.assertOneBatch(names)
        self.assertPublishedSound(moves=1)
        self.assertCleanedUp(*names)

    def test_a_task_that_comes_during_a_check_goes_into_the_next_batch(self):
        trees = self.start_plain("one", "two", "late", "later")
        # The late ones are still at work as the first two are picked
        self.settle = 6
        waits, _ = self.queue_and_hold({name: trees[name] for name in ("one", "two")})
        for name in ("late", "later"):
            waits[name] = self.queue(trees[name], name)
        self.let_go()
        for wait in waits.values():
            self.ended(wait, 0)
        self.assertEqual([run.features for run in self.runs()], [{"one", "two"}, {"one", "two", "late", "later"}])
        self.assertOneBatch(("one", "two"))
        self.assertOneBatch(("late", "later"))
        self.assertPublishedSound(moves=2)

    def test_a_task_without_approval_stays_out_and_holds_up_nobody(self):
        fewer = self.start("fewer", {"test_lib.py": DROP_THREE})
        digest = self.plyline(fewer, "wait").out.split('--risk "')[1].split()[0]
        self.assertExit(self.plyline(fewer, "status", "--risk", f"{digest} two covers it"), 0)
        refused = self.plyline(fewer, "wait")
        self.assertExit(refused, 10)
        head = git(fewer, "rev-parse", "HEAD")
        stays = self.queue(fewer, "fewer", "--for-approval")
        # A task that waits for a person isn't one the batch could wait for
        self.settle = self.longest = NEVER
        trees = self.start_plain("one", "two")
        began = time.time()
        for wait in self.queue_together(trees).values():
            self.ended(wait, 0)
        self.assertLess(self.runs()[0].at - began, NEVER)
        self.assertEqual(len(self.runs()), 1, self.runs())
        self.assertOneBatch(("one", "two"))
        self.assertIsNone(stays.poll())
        self.assertStillThere("fewer", head)
        approve = refused.out.split("--digest ")[1].split()[0]
        self.assertExit(self.plyline(fewer, "approve", "fewer", "--digest", approve), 0)
        self.ended(stays, 0, f"fewer merged into {BASE}")
        self.assertIsNone(self.merged()["fewer"])
        self.assertIn(f"approved: {approve}", self.message(BASE))
        self.assertPublishedSound(moves=2)

    def test_a_commit_that_comes_during_the_check_is_vetted_and_neither_merges_unseen_nor_holds_up_the_others(self):
        trees = self.start_plain("one", "two", "three")
        self.settle = 6
        waits, checker = self.queue_and_hold(trees)
        moved = next(name for name in trees if name != checker)
        self.assertEqual(self.runs()[0].features, set(trees))
        # It takes a test away, which nobody gave a reason for
        head = write(trees[moved], {"test_lib.py": DROP_THREE}, "one test fewer")
        self.push(trees[moved])
        self.let_go()
        self.ended(waits.pop(moved), 11, "test_three")
        for wait in waits.values():
            self.ended(wait, 0)
        self.assertEqual(set(self.merged()), set(waits))
        self.assertStillThere(moved, head)
        self.assertIn("test_three", git(self.store, "show", f"{BASE}:test_lib.py"))
        self.assertPublishedSound()

    def test_a_commit_that_comes_during_the_check_and_needs_nobody_merges_too(self):
        trees = self.start_plain("one", "two", "three")
        waits, checker = self.queue_and_hold(trees)
        moved = next(name for name in trees if name != checker)
        self.assertEqual(self.runs()[0].features, set(trees))
        head = write(trees[moved], feature("extra"), "came late")
        self.push(trees[moved])
        self.let_go()
        for wait in waits.values():
            self.ended(wait, 0)
        self.assertEqual(set(self.merged()), set(trees))
        self.assertIn("feature_extra.py", self.base_files())
        self.assertEqual(git(self.store, "merge-base", head, BASE), head)
        self.assertPublishedSound()

    def test_of_two_that_conflict_one_merges_with_the_others_and_the_other_ends_with_5(self):
        trees = {"rename": self.start("rename", RENAME), "tune": self.start("tune", TUNE), **self.start_plain("one")}
        results = {name: self.ended(wait) for name, wait in self.queue_together(trees).items()}
        codes = {name: result.code for name, result in results.items()}
        self.assertEqual(codes.pop("one"), 0, results)
        self.assertEqual(sorted(codes.values()), [0, 5], results)
        lost = next(name for name, code in codes.items() if code == 5)
        self.assertIn(f"{lost} conflicts with {BASE}", results[lost].out)
        self.assertIn("lib.py", results[lost].out)
        self.assertEqual(len(self.runs()), 1, self.runs())
        self.assertOneBatch({"one", "rename", "tune"} - {lost})
        self.assertStillThere(lost, git(trees[lost], "rev-parse", "HEAD"))
        self.assertPublishedSound(moves=1)

    def test_a_batch_that_fails_merges_nothing_ends_every_wait_with_2_and_leaves_the_queue_free(self):
        trees = {"rename": self.start("rename", RENAME), "caller": self.start("caller", CALLER),
                 **self.start_plain("one")}
        refs = self.task_refs()
        for wait in self.queue_together(trees).values():
            self.ended(wait, 2, "has no attribute 'f'", *trees, "lib.py", "feature_core.py", "feature_caller.py",
                       "feature_one.py")
        self.assertEqual(len(self.runs()), 1, self.runs())
        # Every branch, record and the base are as they were, and the lock is free
        self.assertEqual(self.task_refs(), refs)
        self.settle = 2
        later = self.start("later", feature("later"))
        self.ended(self.background(later), 0, f"later merged into {BASE}")
        self.ended(self.background(trees["one"]), 0, f"one merged into {BASE}")
        self.assertEqual(self.merged(), {"later": None, "one": None})
        self.assertPublishedSound(moves=2)

    def test_a_member_killed_in_the_queue_is_left_out_and_can_come_again(self):
        trees = self.start_plain("one", "two", "three")
        self.settle = 6
        with LockHolder(self.store):
            waits = {name: self.queue(tree, name) for name, tree in trees.items()}
            self.kill(waits.pop("two"))
        for wait in waits.values():
            self.ended(wait, 0)
        self.assertEqual([run.features for run in self.runs()], [{"one", "three"}])
        self.assertOneBatch(("one", "three"))
        self.assertStillThere("two", git(trees["two"], "rev-parse", "HEAD"))
        self.ended(self.background(trees["two"]), 0, f"two merged into {BASE}")
        self.assertPublishedSound(moves=2)

    def test_when_the_checker_is_killed_during_the_check_the_others_go_on_together(self):
        trees = self.start_plain("one", "two", "three")
        self.settle = 6
        waits, checker = self.queue_and_hold(trees)
        self.kill(waits.pop(checker))
        self.let_go()
        for wait in waits.values():
            self.ended(wait, 0)
        self.assertEqual([run.features for run in self.runs()], [set(trees), set(waits)])
        self.assertOneBatch(waits)
        self.assertStillThere(checker, git(trees[checker], "rev-parse", "HEAD"))
        self.ended(self.background(trees[checker]), 0, f"{checker} merged into {BASE}")
        self.assertPublishedSound(moves=2)

    def test_a_member_killed_during_the_check_is_taken_out_and_the_others_still_merge(self):
        trees = self.start_plain("one", "two", "three")
        self.settle = 6
        waits, checker = self.queue_and_hold(trees)
        killed = next(name for name in trees if name != checker)
        self.kill(waits.pop(killed))
        self.let_go()
        for wait in waits.values():
            self.ended(wait, 0)
        self.assertEqual([run.features for run in self.runs()], [set(trees), set(waits)])
        self.assertOneBatch(waits)
        self.assertStillThere(killed, git(trees[killed], "rev-parse", "HEAD"))
        self.assertPublishedSound(moves=1)

    def test_when_the_one_that_waits_for_others_to_come_is_killed_the_next_takes_over(self):
        trees = self.start_plain("one", "two", "busy")
        self.settle = self.longest = NEVER
        gathers = self.background(trees["one"])
        self.until(lambda: self.refs("refs/plyline/lock/"), "nobody took the lock")
        time.sleep(REGISTERED)
        self.assertEqual(self.runs(), [], "it didn't wait for the tasks still at work")
        self.kill(gathers)
        self.settle = 3
        self.ended(self.background(trees["two"]), 0, f"two merged into {BASE}")
        self.assertEqual([run.features for run in self.runs()], [{"two"}])
        self.assertEqual(self.merged(), {"two": None})
        self.assertStillThere("one", git(trees["one"], "rev-parse", "HEAD"))
        self.assertPublishedSound(moves=1)

    def test_a_status_written_during_the_check_costs_no_second_check(self):
        trees = self.start_plain("one", "two", "three")
        waits, _ = self.queue_and_hold(trees)
        for name, tree in trees.items():
            self.assertExit(self.plyline(tree, "status", f"{name} is in the queue"), 0)
        self.let_go()
        for wait in waits.values():
            self.ended(wait, 0)
        self.assertEqual(len(self.runs()), 1, self.runs())
        self.assertOneBatch(trees)
        self.assertPublishedSound(moves=1)
        self.assertCleanedUp(*trees)

    def assertBothMergeThoughOneHoldsTheOther(self, first, second):
        inner = self.start("inner", feature("inner"))
        outer = self.start("outer")
        head = git(inner, "rev-parse", "HEAD")
        git(outer, "merge", "-q", "--no-edit", head)
        write(outer, feature("outer"), "work of outer")
        self.push(outer)
        trees = {"inner": inner, "outer": outer}
        self.settle = NEVER
        # The first has the lock, and so its own task goes first, unless plyline puts them in order
        waits = [self.queue(trees[first], first), self.background(trees[second])]
        for wait in waits:
            self.ended(wait, 0, f"merged into {BASE}")
        self.assertEqual(len(self.runs()), 1, self.runs())
        self.assertEqual(set(self.merged()), {"inner", "outer"})
        self.assertOneBatch(("inner", "outer"))
        self.assertPublishedSound(moves=1)
        self.assertCleanedUp("inner", "outer")

    def test_a_branch_that_another_member_holds_gets_its_own_merge_when_it_queues_first(self):
        self.assertBothMergeThoughOneHoldsTheOther("inner", "outer")

    def test_a_branch_that_another_member_holds_gets_its_own_merge_when_it_queues_last(self):
        self.assertBothMergeThoughOneHoldsTheOther("outer", "inner")

    def test_deliver_lists_every_task_and_ends_only_where_a_checked_commit_is(self):
        trees = self.start_plain("one", "two", "three")
        for wait in self.queue_together(trees).values():
            self.ended(wait, 0)
        self.ended(self.background(self.start("after", feature("after"))), 0)
        first, second, last, after = self.merges(self.seeded)
        self.assertExit(self.plyline(self.main, "deliver"), 0, "4 tasks")
        for inside in (first, second):
            refused = self.plyline(self.main, "deliver", "--until", inside)
            self.assertExit(refused, 8, last[:7])
        for fine, tasks in ((last, "3 tasks"), (after, "4 tasks")):
            self.assertExit(self.plyline(self.main, "deliver", "--until", fine), 0, tasks)

    def test_two_waits_for_one_branch_in_a_batch_merge_it_once(self):
        trees = self.start_plain("one", "two")
        with LockHolder(self.store):
            waits = [self.queue(trees["one"], "one"), self.background(trees["one"]), self.queue(trees["two"], "two")]
        for wait in waits:
            self.ended(wait, 0)
        self.assertEqual(len(self.runs()), 1, self.runs())
        self.assertOneBatch(("one", "two"))
        self.assertPublishedSound(moves=1)

    def test_a_task_alone_ends_as_it_does_without_batches(self):
        self.settle = self.longest = NEVER
        outs, messages = [], []
        for name, setting in (("solo-a", "true"), ("solo-b", "false")):
            git(self.main, "config", "plyline.batch", setting)
            worktree = self.start(name, feature(name.replace("-", "_")))
            head = git(worktree, "rev-parse", "HEAD")
            wait = self.background(worktree)
            out = self.ended(wait, 0).out
            run = self.runs()[-1]
            self.assertLess(run.at - wait.started, NEVER)
            self.assertEqual(run.env["PLYLINE_HEAD_SHA"], head)
            for texts, text in ((outs, out), (messages, self.message(BASE))):
                text = re.sub(r"\b[0-9a-f]{7,40}\b", "<sha>", text.replace(name, "<name>"))
                texts.append(re.sub(r"\b\d+:\d\d\b|\b\d+[smh]\b", "<time>", text))
        self.assertEqual(outs[0], outs[1])
        self.assertEqual(messages[0], messages[1])

    def test_a_task_alone_that_fails_or_conflicts_ends_as_before(self):
        fails = self.start("fails", {"FAIL": "x"})
        self.settle = 1
        out = self.ended(self.background(fails), 2, "check failed: ", "FAIL is there").out
        self.assertIn("run plyline wait again", out)
        rename, tune = self.start("rename", RENAME), self.start("tune", TUNE)
        self.ended(self.background(rename), 0)
        self.ended(self.background(tune), 5, f"tune conflicts with {BASE}")
        self.assertEqual(self.merged(), {"rename": None})


class BatchInOneRepoTest(BatchTest):
    SELF = True

    def test_a_merged_branch_whose_wait_was_killed_before_it_cleaned_up_is_known_as_merged(self):
        trees = self.start_plain("one", "two")
        heads = {name: git(tree, "rev-parse", "HEAD") for name, tree in trees.items()}
        for wait in self.queue_together(trees).values():
            self.ended(wait, 0)
        # What the kill leaves: the checker took the record away, and the branch is still checked out in its worktree
        git(trees["one"], "switch", "-q", "-c", "one", heads["one"])
        self.ended(self.background(trees["one"]), 0, f"one is already merged into {BASE}")
        self.assertEqual(len(self.runs()), 1, self.runs())


class BatchWithRemoteTest(BatchCase):
    """What only happens with a remote in between, and the waiting times, which are the same without one"""

    def test_a_local_commit_made_after_the_wait_began_is_neither_reported_as_merged_nor_lost(self):
        trees = self.start_plain("one", "two", "three")
        waits, _ = self.queue_and_hold(trees)
        # In the checker's worktree as well as in the others'
        new = {name: write(tree, feature(f"{name}_more"), "not pushed") for name, tree in trees.items()}
        self.let_go()
        for name, wait in waits.items():
            out = self.ended(wait, 0, f"{name} merged into {BASE}", new[name], "don't remove the worktree").out
            self.assertNotIn("git worktree remove", out)
            self.assertEqual(git(trees[name], "rev-parse", "HEAD"), new[name])
            self.assertEqual(git(trees[name], "rev-parse", "refs/heads/" + name), new[name])
        self.assertEqual(len(self.runs()), 1, self.runs())
        self.assertOneBatch(trees)
        self.assertEqual([name for name in self.base_files() if "more" in name], [])

    def test_a_wait_that_names_its_commit_merges_that_one_or_nothing(self):
        trees = self.start_plain("one", "two", "three")
        heads = {name: git(tree, "rev-parse", "HEAD") for name, tree in trees.items()}
        self.settle = 6
        self.held.write_text("")
        with LockHolder(self.store):
            waits = {name: self.queue(tree, name, "--head", heads[name]) for name, tree in trees.items()}
        self.until(self.runs, "no check began")
        self.assertEqual(self.runs()[0].features, set(trees))
        checker = self.runs()[0].env["PLYLINE_BRANCH"]
        moved = next(name for name in trees if name != checker)
        head = write(trees[moved], feature("unreleased"), "nobody released this")
        self.push(trees[moved])
        self.let_go()
        self.ended(waits.pop(moved), 8, head, heads[moved])
        for wait in waits.values():
            self.ended(wait, 0)
        self.assertEqual(set(self.merged()), set(waits))
        self.assertNotIn("feature_unreleased.py", self.base_files())
        self.assertStillThere(moved, head)

    def test_a_task_from_another_clone_takes_its_own_turn(self):
        trees = self.start_plain("one", "two")
        other = self.clone("other")
        self.set_up_batch(other)
        identify(other, "other")
        elsewhere = self.start("elsewhere", feature("elsewhere"), where=other)
        self.settle = 6
        with LockHolder(self.store):
            waits = [self.queue(tree, name) for name, tree in trees.items()] + [self.background(elsewhere)]
            time.sleep(3 * REGISTERED)
        for wait in waits:
            self.ended(wait, 0)
        self.assertOneBatch(("one", "two"))
        self.assertIsNone(self.merged()["elsewhere"])
        self.assertEqual(len(self.runs()), 2, self.runs())
        self.assertPublishedSound(moves=2)

    def test_the_time_to_wait_starts_again_with_each_task_that_comes(self):
        self.settle, self.longest = 12, NEVER
        # The last one never comes, so there is always someone to wait for
        trees = self.start_plain("one", "two", "three", "busy")
        waits = []
        for name in ("one", "two", "three"):
            if waits:
                time.sleep(5)
            waits.append(self.queue(trees[name], name))
        for wait in waits:
            self.ended(wait, 0)
        # The third came more than one waiting time after the first
        self.assertGreater(waits[2].started - waits[0].started, self.settle)
        run = self.runs()[0]
        self.assertEqual(run.features, {"one", "two", "three"}, self.runs())
        self.assertGreaterEqual(run.at - waits[2].started, self.settle)
        self.assertLess(run.at - waits[0].started, NEVER)
        self.assertEqual(len(self.runs()), 1, self.runs())

    def test_the_first_to_come_sets_the_longest_time_to_wait(self):
        self.settle, self.longest = NEVER, 16
        trees = self.start_plain("one", "two", "busy")
        first = self.background(trees["one"])
        time.sleep(10)
        second = self.background(trees["two"])
        for wait in (first, second):
            self.ended(wait, 0)
        run = self.runs()[0]
        self.assertEqual(run.features, {"one", "two"}, self.runs())
        self.assertGreaterEqual(run.at - first.started, self.longest)
        self.assertLess(run.at - second.started, self.longest)

    def test_a_task_nobody_worked_on_for_long_is_not_waited_for(self):
        self.settle = self.longest = NEVER
        self.start("stalled", feature("stalled"))
        time.sleep(4)
        git(self.main, "config", "plyline.stale", "3")
        wait = self.background(self.start("one", feature("one")))
        self.ended(wait, 0)
        self.assertEqual(self.merged(), {"one": None})
        self.assertLess(self.runs()[0].at - wait.started, NEVER)


class WaitingTimesTest(unittest.TestCase):
    def test_it_waits_10_seconds_after_the_last_and_60_after_the_first(self):
        command = [PYTHON, "-c", "from plyline import batching; print(batching.SETTLE, batching.LONGEST)"]
        shown = subprocess.run(command, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(SRC)})
        self.assertEqual(shown.stdout.split(), ["10", "60"], shown.stderr)


class BatchSettingTest(PlylineTest):
    def setting(self):
        return git(self.main, "config", "--type=bool", "--get", "plyline.batch", check=False)

    def test_init_turns_it_on_and_off_and_leaves_it_alone_otherwise(self):
        self.assertExit(self.plyline(self.main, "init", "--check", CHECK_COMMAND), 0)
        self.assertEqual(self.setting(), "")
        self.assertExit(self.plyline(self.main, "init", "--batch"), 0)
        self.assertEqual(self.setting(), "true")
        self.assertExit(self.plyline(self.main, "init", "--check", CHECK_COMMAND), 0)
        self.assertEqual(self.setting(), "true")
        self.assertExit(self.plyline(self.main, "init", "--no-batch"), 0)
        self.assertIn(self.setting(), ("", "false"))


class WithoutBatchTest(BatchCase):
    """Unless someone turns it on, everything is as before"""
    batch = False

    def assertOneByOne(self):
        self.settle = self.longest = NEVER
        names = ("one", "two", "three")
        # The last one is still at work, and nobody waits for it
        trees = self.start_plain(*names, "busy")
        waits = self.queue_together({name: trees[name] for name in names})
        for name, wait in waits.items():
            self.ended(wait, 0, f"{name} merged into {BASE}")
        self.assertEqual([len(run.features) for run in self.runs()], [1, 2, 3])
        self.assertLess(self.runs()[0].at - waits["one"].started, NEVER)
        self.assertEqual(self.merged(), dict.fromkeys(names))
        self.assertEqual([run.env["PLYLINE_HEAD_SHA"] for run in self.runs()],
                         [git(trees[run.env["PLYLINE_BRANCH"]], "rev-parse", "HEAD") for run in self.runs()])
        self.assertBaseSound(self.seeded, 3)
        self.assertEqual(len(self.published()), 3)
        self.assertFalse((self.main / ".git" / "plyline" / "batch").exists())

    def test_tasks_merge_one_by_one_when_nothing_is_set(self):
        self.assertOneByOne()

    def test_tasks_merge_one_by_one_when_it_is_set_to_false(self):
        git(self.main, "config", "plyline.batch", "false")
        self.assertOneByOne()

    def test_a_failing_task_ends_alone(self):
        fails, fine = self.start("fails", {"FAIL": "x"}), self.start("one", feature("one"))
        waits = self.queue_together({"fails": fails, "one": fine})
        self.ended(waits["one"], 0, f"one merged into {BASE}")
        self.assertNotIn("feature_one.py", self.ended(waits["fails"], 2, "FAIL is there").out)


class WithoutBatchInOneRepoTest(WithoutBatchTest):
    SELF = True


if __name__ == "__main__":
    unittest.main()
