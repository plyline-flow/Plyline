"""The dashboard's data, put together from made-up tasks, waits and agents"""
import random
import sys
import unittest

from support import SRC

sys.path.insert(0, str(SRC))

from plyline.dashboard import board  # noqa: E402
from plyline.dashboard.board import EventKind, LockStatus, Stage, Step  # noqa: E402
from plyline.dashboard.claude_source import Agent, Snapshot  # noqa: E402
from plyline.dashboard.claude_source import State as AgentState  # noqa: E402
from plyline.overview import Approval, Base, Delivery, Held, Merge, Overview, Task  # noqa: E402
from plyline.wait_state import APPROVAL, CHECKING, ENDED, WAITING, State  # noqa: E402
from plyline.wait_status import Failure, duration  # noqa: E402

NOW = 1_700_000_000
MINUTE, HOUR = 60, 3600
STALE, TURN = 2 * HOUR, 60
BASE = "plyline/beta"


def ago(seconds):
    return NOW - seconds


def task(branch="feat/login", base=BASE, title="Login", status="", head="aaa", changed=ago(MINUTE), recorded=None,
         approval=None):
    return Task(branch, base, title, "src/", status, changed if recorded is None else recorded, head, changed, approval)


def merge(branch="feat/login", commit="m1", at=ago(HOUR), title="Login", into=BASE, unchecked=False):
    return Merge(commit, branch, into, title, at, unchecked)


def base(*merges, name=BASE, target="main", delivery=Delivery.KNOWN, more=False):
    return Base(name, "b1", target, "t1", delivery, list(merges), more)


def held(holder="feat/login", acquired=ago(3 * MINUTE), renewed=ago(10), name=BASE):
    return Held(name, holder, acquired, renewed)


def wait(phase=ENDED, code=None, branch="feat/login", head="aaa", since=ago(5 * MINUTE), reason=None, running=False,
         log=None, refused=None, digest=None, began=None):
    return State(branch, BASE, head, phase, since, 42, code, reason, log, running, refused, digest, began)


def agent(name="a1", branch="feat/login", state=AgentState.RUNNING, started=ago(30 * MINUTE), active=ago(5),
          description="Build the login page", action="Edit: login.py", kind="implementer", elsewhere=False):
    return Agent(name, "s1", kind, description, "some-model", started, active, action, state, branch, elsewhere)


def build(tasks=(), waits=(), agents=(), locks=(), bases=None, unread=(), now=NOW, read_at=NOW, problem=None,
          left_out=0):
    overview = Overview(list(tasks), list(unread), list(locks), [base()] if bases is None else list(bases))
    return board.build(overview, read_at, list(waits), Snapshot(tuple(agents), problem, left_out), now, STALE, TURN)


def steps(row):
    return {name: state for name, state in row.steps}


class BoardTest(unittest.TestCase):
    def row(self, *args, **options):
        rows = build(*args, **options).tasks
        self.assertEqual(len(rows), 1)
        return rows[0]

    def assertStage(self, stage, *args, **options):
        row = self.row(*args, **options)
        self.assertIs(row.stage, stage)
        return row


class ApprovalTest(BoardTest):
    """AC4: a task that needs the person shows until they approve or the task is waited for again"""

    def test_a_wait_that_ended_with_10_asks_for_the_person(self):
        found = build([task()], [wait(code=10, reason="feat/login removes more tests than it adds")])
        self.assertIs(found.tasks[0].stage, Stage.APPROVAL)
        [item] = found.attention
        self.assertEqual((item.key, item.branch), (found.tasks[0].key, "feat/login"))
        self.assertIn("removes more tests", item.text)
        self.assertEqual(item.next_step, board.READ_AND_APPROVE)

    def test_an_approval_after_the_wait_ended_clears_it(self):
        found = build([task(approval=Approval("p1", ago(4 * MINUTE)))], [wait(code=10)])
        self.assertIs(found.tasks[0].stage, Stage.IDLE)
        self.assertEqual(found.attention, ())

    def test_an_approval_in_the_second_the_wait_ended_clears_it(self):
        """Git keeps whole seconds, the wait's file parts of them"""
        given = task(approval=Approval("p1", ago(5 * MINUTE)))
        self.assertStage(Stage.IDLE, [given], [wait(code=10, since=ago(5 * MINUTE) + 0.7)])

    def test_an_approval_of_earlier_changes_does_not_clear_it(self):
        self.assertStage(Stage.APPROVAL, [task(approval=Approval("p1", ago(HOUR)))], [wait(code=10)])

    def test_an_approval_that_could_not_be_read_does_not_count_as_one(self):
        self.assertStage(Stage.APPROVAL, [task(approval=Approval("p1", None))], [wait(code=10)])
        self.assertStage(Stage.APPROVAL, [task(status="waiting: approval", approval=Approval("p1", None))])

    def test_waiting_again_clears_it_though_the_status_still_asks(self):
        found = build([task(status="waiting: approval")], [wait(WAITING, running=True)])
        self.assertIs(found.tasks[0].stage, Stage.QUEUED)
        self.assertEqual(found.attention, ())

    def test_without_a_state_of_the_wait_the_status_tells(self):
        self.assertStage(Stage.APPROVAL, [task(status="waiting: approval")])
        self.assertStage(Stage.APPROVAL, [task(status="waiting: approval", recorded=ago(MINUTE),
                                               approval=Approval("p1", ago(MINUTE)))])
        self.assertStage(Stage.IDLE, [task(status="waiting: approval", recorded=ago(MINUTE),
                                           approval=Approval("p1", ago(30)))])

    def test_a_status_set_after_the_wait_failed_asks_too(self):
        for code in (8, 11):
            with self.subTest(code):
                found = build([task(status="waiting: approval", recorded=ago(MINUTE))], [wait(code=code)])
                self.assertIs(found.tasks[0].stage, Stage.APPROVAL)
                self.assertEqual([item.branch for item in found.attention], ["feat/login"])
        self.assertStage(Stage.APPROVAL, [task(status="waiting: approval", recorded=ago(MINUTE))],
                         [wait(code=8, since=ago(MINUTE) + 0.4)])

    def test_a_status_older_than_the_last_wait_no_longer_asks(self):
        old = dict(status="waiting: approval", recorded=ago(HOUR))
        self.assertStage(Stage.FAILED, [task(**old)], [wait(code=2)])
        self.assertStage(Stage.IDLE, [task(head="bbb", **old)], [wait(code=2)])

    def test_an_approval_after_the_status_clears_it_whatever_the_wait_ended_with(self):
        given = task(status="waiting: approval", recorded=ago(2 * MINUTE), approval=Approval("p1", ago(MINUTE)))
        self.assertStage(Stage.IDLE, [given], [wait(code=10)])
        self.assertStage(Stage.FAILED, [given], [wait(code=11)])

    def test_a_new_commit_does_not_clear_it(self):
        self.assertStage(Stage.APPROVAL, [task(head="bbb")], [wait(code=10)])
        self.assertStage(Stage.APPROVAL, [task(head="bbb", status="waiting: approval", recorded=ago(MINUTE))],
                         [wait(code=11)])

    def test_a_check_that_began_later_clears_it(self):
        lock = [held(acquired=ago(30))]
        for given in (([task()], [wait(code=10)]), ([task(status="waiting: approval")], []),
                      ([task(status="waiting: approval", recorded=ago(MINUTE))], [wait(code=11)])):
            with self.subTest(given):
                found = build(*given, locks=lock)
                self.assertIs(found.tasks[0].stage, Stage.CHECKING)
                self.assertEqual(found.attention, ())

    def test_a_lock_from_before_it_asked_does_not_clear_it(self):
        self.assertStage(Stage.APPROVAL, [task()], [wait(code=10)], locks=[held(acquired=ago(HOUR))])

    def test_the_status_may_say_more_and_in_any_case(self):
        for text in ("Waiting: approval", "waiting: approval of the removed tests", " WAITING: APPROVAL"):
            with self.subTest(text):
                self.assertStage(Stage.APPROVAL, [task(status=text)])
        self.assertStage(Stage.IDLE, [task(status="still waiting: approval")])

    def test_a_task_whose_record_moved_still_asks(self):
        found = build(waits=[wait(code=10, reason="feat/login adds markers")], unread=["feat/login"])
        [item] = found.attention
        self.assertEqual((item.key, item.branch, item.base), ("task:feat/login", "feat/login", BASE))
        self.assertIn("adds markers", item.text)
        self.assertEqual(build(waits=[wait(code=2)], unread=["feat/login"]).attention, ())
        self.assertEqual(build(waits=[wait(code=10)], unread=["feat/login"],
                               locks=[held(acquired=ago(30))]).attention, ())


class DeliverTest(BoardTest):
    """AC4: once every task is merged, the person is asked to look at them"""

    def test_all_tasks_merged_asks_the_person_to_deliver(self):
        [item] = build(bases=[base(merge(), merge("feat/search", "m2"))]).attention
        self.assertEqual(item.base, BASE)
        self.assertIn("2 tasks", item.text)
        self.assertIn("main", item.text)
        self.assertIn("conversation", item.next_step)

    def test_merges_without_a_check_are_counted_apart(self):
        found = build(bases=[base(merge(), merge("feat/a", "m2", unchecked=True), merge("feat/b", "m3"))])
        self.assertIn("3 tasks", found.attention[0].text)
        self.assertIn("1 of them without a check", found.attention[0].text)
        self.assertNotIn("without", build(bases=[base(merge())]).attention[0].text)

    def test_a_task_in_progress_on_the_base_holds_it_back(self):
        self.assertEqual(build([task("feat/search")], bases=[base(merge())]).attention, ())

    def test_a_task_on_another_base_does_not(self):
        found = build([task("feat/search", base="next")], bases=[base(merge()), base(name="next")])
        self.assertEqual([item.base for item in found.attention], [BASE])

    def test_a_task_whose_base_is_not_known_holds_it_back(self):
        self.assertEqual(build(unread=["feat/search"], bases=[base(merge())]).attention, ())
        self.assertEqual(build([task("feat/search", base=None)], bases=[base(merge())]).attention, ())

    def test_nothing_is_asked_when_nobody_can_tell_what_is_left(self):
        for delivery in Delivery:
            if delivery is not Delivery.KNOWN:
                with self.subTest(delivery):
                    self.assertEqual(build(bases=[base(merge(), delivery=delivery)]).attention, ())


class FailureTest(BoardTest):
    """AC3: a failed task tells why until it has a new commit, waits again or merges"""

    def test_each_way_to_fail_can_be_told_apart(self):
        for code, failure in {2: Failure.CHECK, 4: Failure.TIMEOUT, 5: Failure.CONFLICT, 8: Failure.OTHER,
                              11: Failure.REASON, 130: Failure.INTERRUPTED, 143: Failure.INTERRUPTED,
                              1: Failure.OTHER}.items():
            with self.subTest(code):
                row = self.assertStage(Stage.FAILED, [task()], [wait(code=code, reason="why it ended")])
                self.assertIs(row.failure, failure)
                self.assertEqual(row.reason, "why it ended")
                self.assertIn("why it ended", row.note)

    def test_it_names_the_output_of_the_check(self):
        row = self.row([task()], [wait(code=2, reason="check failed: make test", log="/tmp/check.log")])
        self.assertEqual(row.log, "/tmp/check.log")

    def test_a_wait_that_was_killed_counts_as_failed(self):
        for phase, said in ((CHECKING, "check"), (WAITING, "lock")):
            with self.subTest(phase):
                row = self.assertStage(Stage.FAILED, [task()], [wait(phase)])
                self.assertIs(row.failure, Failure.INTERRUPTED)
                self.assertIn("killed", row.reason)
                self.assertIn(said, row.reason)

    def test_a_new_commit_clears_it(self):
        self.assertStage(Stage.IDLE, [task(head="bbb")], [wait(code=2)])
        self.assertStage(Stage.IDLE, [task(head="bbb")], [wait(CHECKING)])

    def test_a_failure_newer_than_what_was_read_of_the_remote_counts(self):
        self.assertStage(Stage.FAILED, [task(head="old")], [wait(code=2, since=ago(1))], read_at=ago(8))

    def test_a_wait_that_never_read_the_commit_still_shows_its_failure(self):
        self.assertStage(Stage.FAILED, [task()], [wait(code=8, head=None)])

    def test_waiting_again_clears_it(self):
        self.assertStage(Stage.CHECKING, [task()], [wait(CHECKING, running=True)])

    def test_a_check_that_began_later_clears_it(self):
        """Another machine or an older plyline leaves this machine's state as it was"""
        for state in (wait(code=2), wait(CHECKING)):
            with self.subTest(state.phase):
                row = self.assertStage(Stage.CHECKING, [task()], [state], locks=[held(acquired=ago(30))])
                self.assertEqual((row.failure, row.reason), (None, None))

    def test_a_check_that_began_in_the_same_second_clears_it(self):
        """git keeps whole seconds, so the lock looks a moment older than the state"""
        lock = [held(acquired=ago(30))]
        self.assertStage(Stage.CHECKING, [task()], [wait(code=8, since=ago(30) + 0.4)], locks=lock)
        self.assertStage(Stage.CHECKING, [task(status="waiting: approval", recorded=ago(30))], locks=lock)
        # Read before the wait ended, the lock is still the one that wait had
        self.assertStage(Stage.FAILED, [task()], [wait(code=2, since=ago(30) + 0.4)], locks=lock, read_at=ago(30))

    def test_a_killed_check_whose_lock_is_still_there_counts_as_failed(self):
        self.assertStage(Stage.FAILED, [task()], [wait(CHECKING, since=ago(200) + 0.4)],
                         locks=[held(acquired=ago(200))])

    def test_a_state_without_a_task_shows_nowhere(self):
        found = build(waits=[wait(code=2)])
        self.assertEqual((found.tasks, found.events, found.attention), ((), (), ()))

    def test_an_agent_at_work_on_it_shows_what_it_does(self):
        row = self.assertStage(Stage.FAILED, [task()], [wait(code=2, reason="check failed: make test")], [agent()])
        self.assertIn("check failed: make test", row.note)
        self.assertIn("Edit: login.py", row.note)


class StalledTest(BoardTest):
    """AC3: a task without any sign of work for plyline.stale counts as stalled"""

    def test_a_task_nobody_touched_for_long_is_stalled(self):
        row = self.assertStage(Stage.STALLED, [task(changed=ago(STALE + 5 * MINUTE))])
        self.assertEqual(row.idle, STALE + 5 * MINUTE)
        self.assertIn("2h05m", row.note)

    def test_the_newest_of_commit_and_agents_counts(self):
        old = [task(changed=ago(3 * HOUR))]
        quiet = agent("a1", state=AgentState.FINISHED, active=ago(150 * MINUTE))
        self.assertStage(Stage.STALLED, old, agents=[quiet])
        self.assertStage(Stage.IDLE, old, agents=[quiet, agent("a2", state=AgentState.FINISHED, active=ago(HOUR))])
        self.assertStage(Stage.IDLE, [task(changed=ago(HOUR))], agents=[quiet])

    def test_an_agent_that_runs_but_does_nothing_is_stalled(self):
        self.assertStage(Stage.STALLED, [task(changed=ago(5 * HOUR))], agents=[agent(active=ago(3 * HOUR))])

    def test_exactly_the_limit_is_not_stalled_yet(self):
        self.assertStage(Stage.IDLE, [task(changed=ago(STALE))])

    def test_a_task_in_a_check_or_waiting_for_the_lock_is_not_stalled(self):
        old = [task(changed=ago(3 * HOUR))]
        self.assertStage(Stage.CHECKING, old, locks=[held()])
        self.assertStage(Stage.QUEUED, old, [wait(WAITING, running=True)], locks=[held("feat/search")])


class LockTest(BoardTest):
    """AC2: the holder is the one plyline list calls [merging]; who waits is known on this machine only"""

    def test_one_task_checks_and_the_other_waits_for_the_lock(self):
        found = build([task(), task("feat/search")],
                      [wait(CHECKING, running=True), wait(WAITING, branch="feat/search", running=True)],
                      locks=[held()])
        self.assertEqual({row.branch: row.stage for row in found.tasks},
                         {"feat/login": Stage.CHECKING, "feat/search": Stage.QUEUED})
        [lock] = found.locks
        self.assertEqual((lock.status, lock.holder, lock.held, lock.waiting),
                         (LockStatus.HELD, "feat/login", 3 * MINUTE, ("feat/search",)))
        self.assertFalse(lock.maybe_gone)

    def test_the_lock_in_git_decides_over_the_state_file(self):
        found = build([task(), task("feat/search")],
                      [wait(CHECKING, branch="feat/search", running=True)], locks=[held()])
        self.assertEqual({row.branch: row.stage for row in found.tasks},
                         {"feat/login": Stage.CHECKING, "feat/search": Stage.QUEUED})
        self.assertEqual(found.locks[0].holder, "feat/login")

    def test_a_check_that_began_after_the_remote_was_read_shows_already(self):
        found = build([task()], [wait(CHECKING, since=ago(4), running=True)], read_at=ago(9))
        self.assertIs(found.tasks[0].stage, Stage.CHECKING)
        self.assertEqual((found.locks[0].holder, found.locks[0].held), ("feat/login", 4))

    def test_a_lock_handed_over_since_the_remote_was_read_shows_with_its_new_holder(self):
        found = build([task(), task("feat/search")],
                      [wait(code=2, since=ago(5)), wait(CHECKING, branch="feat/search", since=ago(4), running=True)],
                      locks=[held(acquired=ago(300))], read_at=ago(9))
        self.assertEqual({row.branch: row.stage for row in found.tasks},
                         {"feat/login": Stage.FAILED, "feat/search": Stage.CHECKING})
        self.assertEqual((found.locks[0].holder, found.locks[0].held), ("feat/search", 4))

    def test_a_wait_behind_the_lock_its_last_run_left_is_queued(self):
        found = build([task()], [wait(WAITING, since=ago(30), running=True)],
                      locks=[held(acquired=ago(200), renewed=ago(90))])
        self.assertIs(found.tasks[0].stage, Stage.QUEUED)
        self.assertIn("own", found.tasks[0].note)
        self.assertEqual((found.locks[0].holder, found.locks[0].waiting), ("feat/login", ("feat/login",)))

    def test_a_wait_that_got_the_lock_since_its_state_was_written_checks(self):
        self.assertStage(Stage.CHECKING, [task()], [wait(WAITING, since=ago(30), running=True)],
                         locks=[held(acquired=ago(3))])

    def test_a_lock_on_another_base_says_nothing_about_the_task(self):
        found = build([task(), task("feat/search", base="next")], locks=[held("feat/search", name="next")],
                      bases=[base(), base(name="next")])
        self.assertEqual({row.branch: row.stage for row in found.tasks},
                         {"feat/search": Stage.CHECKING, "feat/login": Stage.IDLE})
        self.assertEqual([(lock.base, lock.status) for lock in found.locks],
                         [(BASE, LockStatus.FREE), ("next", LockStatus.HELD)])

    def test_a_holder_that_stopped_renewing_may_be_gone(self):
        self.assertTrue(build([task()], locks=[held(renewed=ago(TURN + 1))]).locks[0].maybe_gone)

    def test_a_remote_out_of_reach_does_not_make_the_holder_look_gone(self):
        self.assertFalse(build([task()], locks=[held(renewed=ago(HOUR + 10))], read_at=ago(HOUR)).locks[0].maybe_gone)

    def test_a_lock_that_cannot_be_read_is_not_free(self):
        [lock] = build([task()], locks=[Held(BASE, None, None, None)]).locks
        self.assertEqual((lock.status, lock.holder, lock.held, lock.maybe_gone),
                         (LockStatus.UNREADABLE, None, None, False))

    def test_a_lock_on_a_base_that_is_not_shown_still_shows(self):
        found = build(locks=[held("feat/x", name="next")])
        self.assertEqual([lock.base for lock in found.locks], [BASE, "next"])


class HandoverTest(BoardTest):
    """What shows between two reads of the remote, when the next task already has the lock"""
    tasks = [task("feat/a"), task("feat/b")]
    given = dict(locks=[held("feat/a", ago(5 * MINUTE))], read_at=ago(20))
    next_one = wait(CHECKING, None, "feat/b", since=ago(5), running=True)

    def stages(self, *waits):
        return {row.branch: row.stage for row in build(self.tasks, waits, **self.given).tasks}

    def test_a_check_that_is_over_goes_on_until_the_remote_tells_how_it_went(self):
        found = build(self.tasks, [self.next_one], **self.given)
        self.assertEqual([row.branch for row in found.checking], ["feat/b", "feat/a"])
        self.assertEqual([row.note for row in found.checking], ["checking for 5s", "checking for 5m"])
        self.assertEqual(found.locks[0].holder, "feat/b")

    def test_one_that_is_known_to_have_failed_does_not(self):
        self.assertEqual(self.stages(self.next_one, wait(code=2, branch="feat/a", since=ago(10))),
                         {"feat/a": Stage.FAILED, "feat/b": Stage.CHECKING})
        self.assertEqual(self.stages(self.next_one, wait(WAITING, None, "feat/a", since=ago(1), running=True)),
                         {"feat/a": Stage.QUEUED, "feat/b": Stage.CHECKING})


class AgentStageTest(BoardTest):
    """AC1: the stage follows what the agents do"""

    def test_a_running_agent_codes(self):
        row = self.assertStage(Stage.CODING, [task()], agents=[agent()])
        self.assertEqual((row.note, row.agent.kind, row.elapsed), ("Edit: login.py", "implementer", 30 * MINUTE))

    def test_a_description_that_speaks_of_a_review_means_review(self):
        for text in ("Review the login page", "Re-review D4", "Security audit", "審查 D4 的改動", "合併前檢視"):
            with self.subTest(text):
                row = self.assertStage(Stage.REVIEW, [task()], agents=[
                    agent("a1", state=AgentState.FINISHED), agent("a2", description=text, kind="senior")])
                self.assertEqual(row.agent.kind, "senior")
        self.assertStage(Stage.CODING, [task()], agents=[agent(description="Add a preview pane")])

    def test_a_finished_agent_leaves_the_task_idle(self):
        row = self.assertStage(Stage.IDLE, [task(changed=ago(20 * MINUTE))],
                               agents=[agent(state=AgentState.FINISHED, active=ago(10 * MINUTE))])
        self.assertEqual((row.idle, row.unsure), (10 * MINUTE, False))
        self.assertIn("10m", row.note)

    def test_an_interrupted_agent_does_not_count_as_running(self):
        found = build([task()], agents=[agent(state=AgentState.SESSION_GONE)])
        self.assertIs(found.tasks[0].stage, Stage.IDLE)
        self.assertEqual(found.running, 0)

    def test_an_agent_nobody_can_tell_about_counts_as_running_while_it_does_things(self):
        found = build([task()], agents=[agent(state=AgentState.UNKNOWN, active=ago(2 * MINUTE))])
        row = found.tasks[0]
        self.assertEqual((row.stage, row.unsure, found.running), (Stage.CODING, True, 1))
        self.assertIs(steps(row)["code"], Step.ACTIVE)
        self.assertStage(Stage.REVIEW, [task()], agents=[agent(state=AgentState.UNKNOWN, description="Review it")])
        self.assertFalse(self.row([task()], agents=[agent(), agent("a2", state=AgentState.UNKNOWN)]).unsure)

    def test_a_quiet_agent_nobody_can_tell_about_counts_as_neither_running_nor_finished(self):
        found = build([task()], agents=[agent(state=AgentState.UNKNOWN, active=ago(2 * MINUTE + 1))])
        self.assertIs(found.tasks[0].stage, Stage.IDLE)
        self.assertTrue(found.tasks[0].unsure)
        self.assertIn("can't tell", found.tasks[0].note)
        self.assertEqual(found.running, 0)

    def test_without_agents_nothing_is_guessed_about_the_time_it_took(self):
        row = self.row([task()])
        self.assertEqual((row.elapsed, row.agent, row.agents), (None, None, ()))

    def test_the_running_agents_are_counted_except_those_in_other_repos(self):
        found = build([task()], agents=[agent("a1"), agent("a2", branch=None),
                                        agent("a3", branch=None, elsewhere=True)])
        self.assertEqual(found.running, 2)


class OrderTest(BoardTest):
    """AC3: what needs a look comes first, and rows keep their place"""

    def ten(self):
        """Ten tasks at once, one or more in every stage"""
        old = ago(3 * HOUR)
        tasks = [task("t/approval"), task("t/failed-late"), task("t/failed-early"), task("t/stalled", changed=old),
                 task("t/checking"), task("t/queued"), task("t/review"), task("t/coding-late"),
                 task("t/coding-early"), task("t/idle")]
        waits = [wait(code=10, branch="t/approval"), wait(code=2, branch="t/failed-late"),
                 wait(code=5, branch="t/failed-early"), wait(CHECKING, branch="t/checking", running=True),
                 wait(WAITING, branch="t/queued", running=True)]
        agents = [agent("a1", "t/failed-late", started=ago(20)), agent("a2", "t/failed-early", started=ago(900)),
                  agent("a3", "t/review", description="Review the change"),
                  agent("a4", "t/coding-late", started=ago(50)), agent("a5", "t/coding-early", started=ago(70)),
                  agent("a6", "t/stalled", AgentState.FINISHED, active=old, started=ago(4 * HOUR)),
                  agent("a7", None, started=ago(10))]
        return tasks, waits, agents, [held("t/checking")]

    def test_ten_tasks_at_once_are_sorted_by_what_needs_a_look(self):
        found = build(*self.ten(), bases=[base(merge("t/done"))])
        self.assertEqual([row.branch for row in found.tasks],
                         ["t/approval", "t/failed-early", "t/failed-late", "t/stalled", "t/checking", "t/queued",
                          "t/review", "t/coding-early", "t/coding-late", "t/idle"])
        self.assertEqual([row.stage for row in found.tasks],
                         [Stage.APPROVAL, Stage.FAILED, Stage.FAILED, Stage.STALLED, Stage.CHECKING, Stage.QUEUED,
                          Stage.REVIEW, Stage.CODING, Stage.CODING, Stage.IDLE])
        self.assertEqual([item.branch for item in found.attention], ["t/approval"])
        self.assertEqual([lock.waiting for lock in found.locks], [("t/queued",)])
        self.assertEqual([lone.id for lone in found.unmatched], ["a7"])
        self.assertEqual([row.branch for row in found.done], ["t/done"])
        self.assertEqual(found.running, 6)

    def test_the_order_of_the_input_and_later_reads_do_not_move_rows(self):
        first = [row.key for row in build(*self.ten()).tasks]
        for seed in range(5):
            tasks, waits, agents, locks = self.ten()
            for given in (tasks, waits, agents):
                random.Random(seed).shuffle(given)
            tasks = [one._replace(recorded=one.recorded + seed) for one in tasks]
            later = build(tasks, waits, agents, locks, now=NOW + seed)
            self.assertEqual([row.key for row in later.tasks], first)


class DoneTest(BoardTest):
    """AC8: merged tasks move to the done list and stay until they are delivered"""

    def test_merged_tasks_show_newest_first_and_once(self):
        both = merge("feat/shared", "m2", ago(30 * MINUTE))
        found = build(bases=[base(both, merge("feat/login", "m1", ago(HOUR))),
                             base(merge("feat/search", "m3", ago(MINUTE), into="next"), both, name="next", more=True)])
        self.assertEqual([row.commit for row in found.done], ["m3", "m2", "m1"])
        self.assertTrue(found.done_more)
        self.assertEqual([row.more for row in found.bases], [False, True])

    def test_a_dropped_task_shows_nowhere(self):
        found = build(waits=[wait(code=2)], agents=[agent(state=AgentState.FINISHED, active=ago(HOUR))])
        self.assertEqual((found.tasks, found.done, found.unmatched), ((), (), ()))

    def test_an_agent_belongs_to_the_first_merge_after_it_started(self):
        found = build([task()], bases=[base(merge(commit="m2", at=ago(HOUR)), merge(commit="m1", at=ago(3 * HOUR)))],
                      agents=[agent("first", state=AgentState.FINISHED, started=ago(4 * HOUR)),
                              agent("second", state=AgentState.FINISHED, started=ago(2 * HOUR)),
                              agent("third", started=ago(MINUTE))])
        self.assertEqual({row.commit: [one.id for one in row.agents] for row in found.done},
                         {"m1": ["first"], "m2": ["second"]})
        self.assertEqual([one.id for one in found.tasks[0].agents], ["third"])
        self.assertEqual(found.tasks[0].elapsed, MINUTE)
        self.assertEqual({row.commit: row.elapsed for row in found.done}, {"m1": HOUR, "m2": HOUR})
        self.assertEqual(found.unmatched, ())

    def test_an_agent_that_goes_on_after_the_merge_can_still_be_seen(self):
        bases = [base(merge(at=ago(MINUTE)))]
        found = build(bases=bases, agents=[agent("before"), agent("after", started=ago(30))])
        self.assertEqual([one.id for one in found.unmatched], ["before", "after"])
        self.assertEqual([one.id for one in found.done[0].agents], ["before", "after"])
        again = build([task()], bases=bases, agents=[agent("before"), agent("after", started=ago(30))])
        self.assertEqual([one.id for one in again.unmatched], ["before"])

    def test_agents_after_the_last_merge_go_with_it_when_no_task_is_left(self):
        late = agent("late", state=AgentState.FINISHED, started=ago(30 * MINUTE), description="Review it")
        done = build(bases=[base(merge(at=ago(HOUR)))], agents=[late]).done[0]
        self.assertEqual([one.id for one in done.agents], ["late"])
        self.assertEqual((done.started, done.elapsed), (None, None))
        self.assertIs(steps(done)["review"], Step.NOT_SEEN)
        self.assertEqual(build(bases=[base(merge(at=ago(HOUR)))], agents=[late], unread=["feat/login"]).done[0].agents,
                         ())

    def test_the_agents_to_look_for_include_those_of_merged_tasks(self):
        overview = Overview([task("feat/a")], ["feat/moved"], [], [base(merge("feat/b"), merge("feat/a", "m2"))])
        self.assertEqual(board.branches(overview), ["feat/a", "feat/moved", "feat/b"])


class BaseTest(BoardTest):
    def test_what_is_not_known_differs_from_nothing_to_deliver(self):
        notes = {delivery: build([task()], bases=[base(delivery=delivery)]).bases[0].note for delivery in Delivery}
        self.assertEqual(len(set(notes.values())), len(Delivery))
        self.assertIn("nothing to deliver", notes[Delivery.KNOWN])
        self.assertIn("--into", notes[Delivery.IS_TARGET])

    def test_a_base_nobody_created_shows_only_when_something_uses_it(self):
        missing = [base(name="next", delivery=Delivery.NO_BASE)]
        self.assertEqual(build(bases=missing).bases, ())
        self.assertEqual(len(build([task(base="next")], bases=missing).bases), 1)
        self.assertEqual(len(build(bases=missing, locks=[held(name="next")]).bases), 1)

    def test_a_task_whose_record_could_not_be_read_is_named(self):
        self.assertEqual(build(unread=["feat/moved"]).unread, ("feat/moved",))


class UnmatchedTest(BoardTest):
    """AC6: agents without a branch show while they run or shortly after"""

    def shown(self, **options):
        return bool(build(agents=[agent(branch=None, **options)]).unmatched)

    def test_only_agents_that_run_or_just_ended_show(self):
        self.assertTrue(self.shown(active=ago(3 * HOUR)))
        for state in (AgentState.FINISHED, AgentState.SESSION_GONE, AgentState.UNKNOWN):
            with self.subTest(state):
                self.assertTrue(self.shown(state=state, active=ago(9 * MINUTE)))
                self.assertFalse(self.shown(state=state, active=ago(11 * MINUTE)))
                self.assertFalse(self.shown(state=state, active=None))

    def test_agents_in_other_repos_do_not_show(self):
        self.assertFalse(self.shown(elsewhere=True))


class UnreadableAgentsTest(BoardTest):
    """AC10: without Claude Code's records the rest still shows"""

    def test_tasks_show_and_the_problem_is_named(self):
        found = build([task(), task("feat/search")], locks=[held()], problem="can't read ~/.claude", left_out=3)
        self.assertEqual([row.stage for row in found.tasks], [Stage.CHECKING, Stage.IDLE])
        self.assertEqual((found.problem, found.skipped), ("can't read ~/.claude", 3))
        self.assertTrue(found.tasks[1].unsure)
        self.assertIn("can't read", found.tasks[1].note)


class StoppedAgentTest(BoardTest):
    def test_does_not_count_as_at_work_on_its_task(self):
        for description in ("Build it", "Review it"):
            with self.subTest(description):
                found = build([task()], agents=[agent(description=description, state=AgentState.STOPPED)])
                self.assertEqual((found.running, found.tasks[0].stage), (0, Stage.IDLE))
                self.assertFalse(found.tasks[0].unsure)

    def test_without_a_task_it_shows_for_a_while(self):
        for active, shown in ((ago(board.JUST_ENDED - 1), 1), (ago(board.JUST_ENDED + 1), 0)):
            found = build(agents=[agent("a1", None, AgentState.STOPPED, active=active)])
            self.assertEqual((len(found.unmatched), found.running), (shown, 0))

    def test_each_stop_gives_one_event_that_stays_when_it_goes_on(self):
        def events(state, active):
            return build([task()], agents=[agent(state=state, active=active)]).events
        first = events(AgentState.STOPPED, ago(50))
        self.assertEqual(first[-1].text, "agent stopped: Build the login page")
        seen = board.merge_events(first, events(AgentState.STOPPED, ago(50)))
        seen = board.merge_events(seen, events(AgentState.RUNNING, ago(30)))
        seen = board.merge_events(seen, events(AgentState.STOPPED, ago(10)))
        seen = board.merge_events(seen, events(AgentState.FINISHED, ago(5)))
        self.assertEqual([event.kind.name for event in seen],
                         ["AGENT_STARTED", "AGENT_STOPPED", "AGENT_STOPPED", "AGENT_FINISHED"])


class EventTest(BoardTest):
    def kinds(self, found):
        return [event.kind.name for event in found.events]

    def test_events_tell_what_happened_in_order(self):
        found = build([task(), task("feat/search", changed=ago(3 * HOUR))],
                      [wait(code=2, since=ago(60), reason="check failed: make")],
                      [agent(started=ago(1800), active=ago(300), state=AgentState.FINISHED),
                       agent("a2", None, AgentState.SESSION_GONE, started=ago(1700), active=ago(200))],
                      [held(acquired=ago(180))], [base(merge("feat/done", at=ago(4 * HOUR)))])
        self.assertEqual(self.kinds(found),
                         ["MERGED", "STALLED", "AGENT_STARTED", "AGENT_STARTED", "AGENT_FINISHED", "SESSION_ENDED",
                          "LOCK_TAKEN", "WAIT_ENDED"])
        self.assertEqual(found.events[1].time, ago(HOUR))
        self.assertIn("check failed: make", found.events[-1].text)
        self.assertEqual(found.events[-1].owner, next(row.key for row in found.tasks if row.branch == "feat/login"))
        self.assertEqual((found.events[5].owner, found.events[5].agent), (None, "a2"))

    def test_the_same_data_gives_the_same_keys_later(self):
        given = [task()], [wait(code=2)], [agent()], [held()], [base(merge("feat/done"))]
        first, later = build(*given), build(*given, now=NOW + 7, read_at=NOW + 5)
        keys = [event.key for event in first.events]
        self.assertEqual(keys, [event.key for event in later.events])
        self.assertEqual(len(set(keys)), len(keys))

    def test_an_agent_woken_up_and_finished_again_gives_a_new_event(self):
        ends = [build([task()], agents=[agent(state=AgentState.FINISHED, active=at)]).events[-1].key
                for at in (ago(60), ago(30))]
        self.assertNotEqual(*ends)

    def test_events_add_up_and_the_oldest_go_first(self):
        failed = build([task()], [wait(code=2, since=ago(300))]).events
        fixed = build([task(head="bbb")], agents=[agent(started=ago(100))]).events
        together = board.merge_events(failed, fixed)
        self.assertEqual([event.time for event in together], [ago(300), ago(100)])
        self.assertEqual(board.merge_events(together, fixed), together)
        self.assertEqual([event.time for event in board.merge_events(failed, fixed, keep=1)], [ago(100)])
        self.assertEqual(board.merge_events(failed, fixed, keep=0), ())

    def test_an_agent_that_ended_its_turn_during_the_check_goes_with_the_merge(self):
        """The merge has the time its check began, so the agent's turn can end after it"""
        begun = [merge(at=ago(600))]
        during = build([task()], [wait(CHECKING, since=ago(601), running=True)],
                       [agent(state=AgentState.FINISHED, started=ago(900), active=ago(500))],
                       [held(acquired=ago(601))], now=ago(400), read_at=ago(400)).events
        after = build(bases=[base(*begun)], agents=[agent(state=AgentState.FINISHED, started=ago(900),
                                                          active=ago(30))])
        together = board.merge_events(during, after.events)
        self.assertEqual([event.kind.name for event in together],
                         ["AGENT_STARTED", "LOCK_TAKEN", "MERGED", "AGENT_FINISHED", "AGENT_FINISHED"])
        self.assertEqual({event.owner for event in together}, {after.done[0].key})
        gone = board.merge_events(during, build(bases=[base(*begun)]).events)
        self.assertEqual({event.owner for event in gone}, {after.done[0].key})

    def test_what_happened_to_a_task_stays_with_it_once_it_merged(self):
        before = build([task()], locks=[held(acquired=ago(300))]).events
        after = build([task(title="Again")], [wait(code=2, since=ago(10))], bases=[base(merge(at=ago(60)))])
        together = board.merge_events(before, after.events)
        self.assertEqual([event.owner for event in together],
                         [after.done[0].key, after.done[0].key, after.tasks[0].key])


class AskingTest(BoardTest):
    """AC47: one approval is one event, however many waits ask for it"""
    reason = "feat/login removes more tests than it adds (removed 2, added 0), so a person approves it"

    def asks(self, *looks):
        """When the approvals asked for were, after these looks, each given as (task, wait) or with the time of it"""
        found = ()
        for one, state, *at in looks:
            found = board.merge_events(found, build([one], [state], now=ago(at[0]) if at else NOW).events)
        return [ago(event.time) for event in found if event.kind is EventKind.NEEDS_APPROVAL]

    def first(self, since, digest="d1", began=1, **options):
        return wait(code=10, since=ago(since), reason=self.reason, digest=digest, began=began, **options)

    def stays(self, since, digest="d1", began=1, **options):
        return wait(APPROVAL, since=ago(since), reason=self.reason, running=True, digest=digest, began=began, **options)

    def test_the_wait_that_stays_for_it_asks_for_the_same_one(self):
        self.assertEqual(self.asks((task(), self.first(300)), (task(), self.stays(200)), (task(), self.stays(200))),
                         [300])
        # Another wait for the same thing, such as after a commit that changes no test
        self.assertEqual(self.asks((task(), self.first(300)), (task(head="bbb"), self.first(200, head="bbb")),
                                   (task(head="bbb"), self.stays(100, head="bbb"))), [300])

    def test_other_changes_after_an_approval_ask_again(self):
        once, twice = Approval("p1", ago(250)), Approval("p2", ago(150))
        self.assertEqual(self.asks((task(), self.first(300)), (task(approval=once), self.first(300)),
                                   (task(approval=once), self.first(200, "d2")),
                                   (task(approval=once), self.stays(190, "d2", refused="p1")),
                                   (task(approval=twice), self.stays(190, "d2", refused="p1")),
                                   (task(approval=twice), self.first(100, "d3"))), [300, 200, 100])
        # Back to the first changes, whose approval another one took the place of
        self.assertEqual(self.asks((task(), self.first(300)), (task(approval=twice), self.first(100))), [300, 100])

    def test_an_earlier_approval_that_is_read_late_asks_nothing_new(self):
        once = Approval("p1", ago(250))
        self.assertEqual(self.asks((task(), self.first(300)), (task(), self.first(200, "d2")),
                                   (task(approval=once), self.first(200, "d2"))), [300, 200])

    def test_other_changes_without_an_approval_ask_again_also_for_the_same_reason(self):
        for then in (self.first, self.stays):
            self.assertEqual(self.asks((task(), self.first(300)), (task(), then(200, "d2"))), [300, 200])

    def test_a_wait_that_stays_asks_again_when_the_changes_do(self):
        """The wait is the same one all along, so the time is when that shows"""
        self.assertEqual(self.asks((task(), self.first(300), 299), (task(), self.stays(200), 199),
                                   (task(), self.stays(200, "d2"), 150), (task(), self.stays(200, "d2"), 140),
                                   (task(), self.stays(200), 100), (task(), self.stays(200), 90)), [300, 150, 100])

    def test_they_stay_in_order_when_the_clock_is_set_back(self):
        found = self.asks((task(), self.stays(200), 199), (task(), self.stays(200, "d2"), 900),
                          (task(), self.stays(200, "d2"), 899), (task(), self.stays(200, "d2"), 100))
        self.assertEqual(len(found), 2)
        self.assertEqual(found, sorted(found, reverse=True))

    def test_what_an_older_plyline_wrote_asks_each_time(self):
        self.assertEqual(self.asks((task(), self.first(300, None)), (task(), self.first(300, None)),
                                   (task(), self.stays(200, None)), (task(), self.stays(200, None))), [300, 200])

    def test_another_task_with_the_same_name_asks_for_itself(self):
        """Also for the same changes, whether the one before merged or was dropped"""
        self.assertEqual(self.asks((task(), self.first(300)), (task(), self.first(200, began=2)),
                                   (task(), self.stays(100, began=2))), [300, 200])

    def test_a_wait_that_was_killed_leaves_what_it_asked_for(self):
        killed = self.stays(200)._replace(running=False)
        events = build([task()], [killed]).events
        self.assertEqual([event.kind for event in events], [EventKind.NEEDS_APPROVAL, EventKind.WAIT_ENDED])


class StepTest(BoardTest):
    def test_the_steps_follow_a_task(self):
        reviewer = agent("a2", description="Review it", state=AgentState.FINISHED)
        coder = agent("a1", state=AgentState.FINISHED)
        cases = [
            ("coding", dict(agents=[agent()]), "ACTIVE PENDING PENDING PENDING PENDING"),
            ("reviewed", dict(agents=[coder, agent("a2", description="Review it")]),
             "DONE ACTIVE PENDING PENDING PENDING"),
            ("queued", dict(agents=[agent(), reviewer], waits=[wait(WAITING, running=True)]),
             "DONE DONE ACTIVE PENDING PENDING"),
            ("checking", dict(agents=[agent()], locks=[held()]), "DONE NOT_SEEN DONE ACTIVE PENDING"),
            ("failed", dict(agents=[agent(), reviewer], waits=[wait(code=2)]), "ACTIVE DONE DONE FAILED PENDING"),
            ("conflict", dict(waits=[wait(code=5)]), "DONE NOT_SEEN DONE FAILED PENDING"),
            ("no reason", dict(waits=[wait(code=11)]), "DONE NOT_SEEN FAILED PENDING PENDING"),
            ("killed in check", dict(waits=[wait(CHECKING)]), "DONE NOT_SEEN DONE FAILED PENDING"),
            ("stopped", dict(waits=[wait(code=143)]), "DONE NOT_SEEN UNKNOWN UNKNOWN PENDING"),
            ("approval", dict(waits=[wait(code=10)]), "DONE NOT_SEEN PENDING PENDING PENDING"),
            ("idle", dict(agents=[coder]), "UNKNOWN PENDING PENDING PENDING PENDING"),
            ("reviewer cut off", dict(agents=[coder, agent("a2", description="Review it",
                                                           state=AgentState.SESSION_GONE)]),
             "DONE UNKNOWN PENDING PENDING PENDING"),
            ("reviewer stopped", dict(agents=[coder, agent("a2", description="Review it", state=AgentState.STOPPED)]),
             "DONE UNKNOWN PENDING PENDING PENDING"),
            ("no records", dict(problem="can't read"), "UNKNOWN UNKNOWN PENDING PENDING PENDING"),
        ]
        for name, given, expected in cases:
            with self.subTest(name):
                row = self.row([task()], **given)
                self.assertEqual(list(steps(row)), ["code", "review", "lock", "check", "base"])
                self.assertEqual([state.name for state in steps(row).values()], expected.split())

    def test_a_merged_task_without_a_reviewer_does_not_claim_a_review(self):
        plain, reviewed = build(bases=[base(merge("feat/a", "m1", ago(60)), merge("feat/b", "m2", ago(90)))],
                                agents=[agent(branch="feat/b", description="Review it",
                                              state=AgentState.FINISHED)]).done
        self.assertEqual(steps(plain), {"code": Step.DONE, "review": Step.NOT_SEEN, "lock": Step.DONE,
                                        "check": Step.DONE, "base": Step.DONE})
        self.assertIs(steps(reviewed)["review"], Step.DONE)

    def test_a_merge_that_ran_no_check_does_not_claim_one(self):
        [done] = build(bases=[base(merge(unchecked=True))]).done
        self.assertIs(steps(done)["check"], Step.SKIPPED)


class NoteTest(BoardTest):
    """The one line about a task: what matters most comes first, as a narrow screen cuts the end"""

    def assertNote(self, expected, *args, **options):
        self.assertEqual(self.row(*args, **options).note, expected)

    def test_approval(self):
        said = ("feat/login removes more tests than it adds (removed 1, added 0), so a person approves it before it"
                " merges.")
        self.assertNote("removes more tests than it adds (removed 1, added 0); waited 5m", [task()],
                        [wait(code=10, reason=said)])
        self.assertNote("needs your approval; waited 1m", [task(status="waiting: approval", recorded=ago(MINUTE))],
                        [wait(code=11, reason="feat/login changes files whose reason goes on record:")])
        self.assertNote("needs your approval; waited 5m", [task()], [wait(code=10, reason="")])

    def test_failed(self):
        failed = [wait(code=2, reason="check failed: make test")]
        self.assertNote("check failed: make test; 5m ago", [task()], failed)
        self.assertNote("check failed: make test; 5m ago; implementer: Edit: login.py", [task()], failed, [agent()])
        self.assertNote("check failed: make test; 5m ago; an agent is at work", [task()], failed,
                        [agent(kind="", action="")])
        self.assertNote("conflicts with plyline/beta; 5m ago", [task()],
                        [wait(code=5, reason="feat/login conflicts with plyline/beta")])
        self.assertNote("plyline wait ended with 8; 5m ago", [task()], [wait(code=8)])
        self.assertNote("plyline wait was killed during the check, which began 5m ago", [task()], [wait(CHECKING)])
        self.assertNote("plyline wait was killed while waiting for the lock, since 5m ago", [task()], [wait(WAITING)])

    def test_checking(self):
        behind = [wait(WAITING, branch="feat/search", running=True), wait(WAITING, branch="feat/x", running=True)]
        lone = build([task()], locks=[held()]).tasks[0]
        self.assertEqual(lone.note, "checking for 3m")
        for waits, said in ((behind[:1], "1 task waiting behind it"), (behind, "2 tasks waiting behind it")):
            found = build([task(), task("feat/search"), task("feat/x")], waits, locks=[held()])
            self.assertEqual(found.tasks[0].note, f"checking for 3m; {said}")

    def test_queued(self):
        waiting = [wait(WAITING, since=ago(2 * MINUTE), running=True)]
        self.assertNote("waited 2m, behind feat/search (checking 4m)", [task()], waiting,
                        locks=[held("feat/search", acquired=ago(4 * MINUTE))])
        self.assertNote("waited 2m for the lock", [task()], waiting)
        self.assertNote("waited 2m for the lock", [task()], waiting, locks=[Held(BASE, None, None, None)])
        self.assertNote("waited 2m for the lock its own last wait left", [task()], waiting,
                        locks=[held(acquired=ago(4 * MINUTE))])
        self.assertNote("lost the lock, behind feat/search (checking 4m)", [task()], [wait(CHECKING, running=True)],
                        locks=[held("feat/search", acquired=ago(4 * MINUTE))])

    def test_coding_and_review(self):
        for text in ("Build it", "Review it"):
            self.assertNote("Edit: login.py", [task()], agents=[agent(description=text, active=ago(MINUTE))])
            self.assertNote("Edit: login.py; nothing new for 3m", [task()],
                            agents=[agent(description=text, active=ago(3 * MINUTE))])
        self.assertNote("implementer is at work", [task()], agents=[agent(action="")])
        self.assertNote("implementer is at work", [task()], agents=[agent(action="", active=None)])

    def test_stalled_and_idle(self):
        for quiet, said in ((HOUR, "idle for 1h00m"), (3 * HOUR, "no activity for 3h00m")):
            def note(expected, status="started", agents=(), **options):
                with self.subTest(expected):
                    self.assertNote(said + expected, [task(status=status, changed=ago(quiet), **options)],
                                    agents=agents)
            note(": porting the parser", "porting the parser")
            note(": porting the parser", "porting the parser", [agent(state=AgentState.FINISHED, active=ago(quiet))])
            note("; its last agent finished", agents=[agent(state=AgentState.FINISHED, active=ago(quiet))])
            note("; its last agent was cut off, as its session ended", "",
                 [agent(state=AgentState.SESSION_GONE, active=ago(quiet))])
            note("; its last agent was stopped", "", [agent(state=AgentState.STOPPED, active=ago(quiet))])
            note("; can't tell whether its agent still runs",
                 agents=[agent(state=AgentState.UNKNOWN, active=ago(quiet))])
            note("; no agent seen")
            note("; approved, plyline wait has to run again", "waiting: approval",
                 approval=Approval("p1", ago(quiet) + 5))

    def test_the_details_hold_the_status_the_head_and_the_log(self):
        row = self.row([task(status="porting the parser")], [wait(code=2, log="/tmp/check.log")])
        self.assertEqual((row.status, row.head, row.log), ("porting the parser", "aaa", "/tmp/check.log"))
        self.assertIsNone(self.row([task(head=None)]).head)


class TextTest(BoardTest):
    def test_no_control_characters_reach_the_screen(self):
        bad = "one\x1b[31m\ttwo\x07\u202e"
        found = build([task(title=bad, status=bad), task("feat/x", title=bad)],
                      [wait(code=10, reason=bad)], [agent(state=AgentState.FINISHED)], [held(bad)],
                      [base(merge("feat/y", title=bad), target=bad)], unread=[bad], problem=bad)
        row = found.tasks[0]
        self.assertEqual((row.title, row.status, row.reason), ("one two",) * 3)
        self.assertEqual((found.done[0].title, found.locks[0].holder, found.bases[0].target, found.unread[0]),
                         ("one two",) * 4)
        texts = [row.note, found.problem, found.bases[0].note, *(event.text for event in found.events),
                 *(text for item in found.attention for text in (item.text, item.next_step))]
        self.assertEqual([text for text in texts if not text.isprintable()], [])

    def test_durations_are_short(self):
        self.assertEqual([duration(seconds) for seconds in (-3, 0, 59.9, 60, 3599, 3900, 90000,
                                                                            48 * HOUR - 1, 48 * HOUR, 250 * HOUR)],
                         ["0s", "0s", "59s", "1m", "59m", "1h05m", "25h00m", "47h59m", "2d", "10d"])


if __name__ == "__main__":
    unittest.main()
