"""What the dashboard shows of plyline wait --for-approval, put together from made-up tasks and waits"""
import unittest

import test_dashboard_board as made
from test_dashboard_board import HOUR, MINUTE, ago, build, held, steps, task

from plyline.dashboard.board import EventKind, Stage, Step
from plyline.dashboard.news import News
from plyline.overview import Approval
from plyline.wait_state import APPROVAL


class StayingForApprovalTest(made.BoardTest):
    WHY = "feat/login adds markers that skip tests, so a person approves it before it merges."

    def staying(self, **options):
        return made.wait(APPROVAL, **{"reason": self.WHY, "running": True, **options})

    def test_it_asks_for_the_person_and_says_what_for_whether_it_runs_or_was_killed(self):
        for running in (True, False):
            for status in ("", "waiting: approval"):
                with self.subTest(running=running, status=status):
                    found = build([task(status=status)], [self.staying(running=running)])
                    row = found.tasks[0]
                    self.assertEqual((row.stage, row.since), (Stage.APPROVAL, ago(5 * MINUTE)))
                    self.assertEqual(row.note, "adds markers that skip tests; waited 5m")
                    self.assertEqual([item.branch for item in found.attention], ["feat/login"])

    def test_it_doesnt_wait_for_the_lock(self):
        found = build([task(), task("feat/search")], [self.staying()], locks=[held("feat/search")])
        self.assertEqual(found.locks[0].waiting, ())
        self.assertIs(steps(found.tasks[0])["lock"], Step.PENDING)

    def test_an_approval_it_turned_down_leaves_it_asking_whenever_that_was_given(self):
        for running in (True, False):
            for given in (None, ago(HOUR), ago(MINUTE)):
                for status in ("", "waiting: approval"):
                    with self.subTest(running=running, given=given, status=status):
                        self.assertStage(Stage.APPROVAL, [task(status=status, recorded=ago(2 * MINUTE),
                                                               approval=Approval("p1", given))],
                                         [self.staying(running=running, refused="p1")])

    def test_another_approval_queues_it_until_the_wait_looks_again(self):
        # Another machine's clock may be behind, and the commit may not be here yet
        for given, waited in ((ago(30), "30s"), (ago(HOUR), "1h00m"), (None, "5m")):
            with self.subTest(given):
                found = build([task(approval=Approval("p2", given))], [self.staying(refused="p1")])
                self.assertIs(found.tasks[0].stage, Stage.QUEUED)
                self.assertEqual(found.tasks[0].note, f"waited {waited} for the lock")
                self.assertEqual((found.attention, found.locks[0].waiting), ((), ("feat/login",)))

    def test_another_approval_after_it_was_killed_takes_another_wait(self):
        found = build([task(approval=Approval("p2", ago(HOUR)))], [self.staying(running=False, refused="p1")])
        self.assertIs(found.tasks[0].stage, Stage.IDLE)
        self.assertIn("approved, plyline wait has to run again", found.tasks[0].note)
        self.assertEqual(found.attention, ())
        self.assertIn("killed while waiting for an approval", found.events[0].text)

    def test_a_task_whose_record_moved_still_asks(self):
        [item] = build(waits=[self.staying()], unread=["feat/login"]).attention
        self.assertIn("adds markers", item.text)

    def test_the_wait_that_stays_has_the_event_of_one_that_ended(self):
        for state in (made.wait(code=10, reason=self.WHY), self.staying()):
            with self.subTest(state.phase):
                events = [event for event in build([task()], [state]).events if event.owner == "task:feat/login"]
                self.assertEqual([(event.kind, event.text, event.time) for event in events],
                                 [(EventKind.NEEDS_APPROVAL, "needs your approval", ago(5 * MINUTE))])

    def test_going_from_a_wait_that_ended_to_one_that_stays_is_no_news(self):
        news = News()
        news.read(build([task()]), made.NOW)
        self.assertEqual(news.read(build([task()], [made.wait(code=10)]), made.NOW).needs, ["task:feat/login"])
        for state in (self.staying(since=ago(MINUTE)), self.staying(since=ago(MINUTE), refused="p1"),
                      self.staying(since=ago(MINUTE), running=False)):
            self.assertEqual(news.read(build([task()], [state]), made.NOW).needs, [])

    def test_the_next_step_is_on_its_page_unless_it_has_no_row_to_open(self):
        [item] = build([task()], [self.staying()]).attention
        self.assertEqual(item.next_step, "Enter to read and approve")
        [item] = build(waits=[self.staying()], unread=["feat/login"]).attention
        self.assertEqual(item.next_step, "Approve or reject it in the conversation with your agent")

    def test_a_check_another_machine_began_clears_it(self):
        self.assertStage(Stage.CHECKING, [task()], [self.staying()], locks=[held(acquired=ago(30))])


if __name__ == "__main__":
    unittest.main()
