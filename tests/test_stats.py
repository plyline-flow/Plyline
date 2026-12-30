"""What each plyline wait leaves in the history, and what plyline stats makes of it"""
import json
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from support import BASE, SRC, LockHolder, PlylineTest, git, plyline_command, write
from test_wait_state import A, B, DROP_THREE, FAILS, LONG, StateCase

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from plyline import stats, wait_history  # noqa: E402
from plyline.wait_history import Entry, Phase  # noqa: E402
from plyline.wait_state import APPROVAL, CHECKING, WAITING  # noqa: E402


def entry(branch="a", code=0, phases=(), base=BASE, merged="f" * 40):
    """Phases as (name, start, end)"""
    phases = tuple(Phase(*phase) for phase in phases)
    start, end = (phases[0].start, phases[-1].end) if phases else (0.0, 0.0)
    return Entry(branch + str(start), branch, base, "e" * 40, start, end, code, merged if code == 0 else None, phases)


class HistoryFileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="plyline-history-")
        self.addCleanup(folder.cleanup)
        self.common = Path(folder.name)
        self.current = self.common / "plyline" / "history.jsonl"

    def add(self, branch="a", end=2.0):
        wait_history.add(self.common, branch=branch, base=BASE, head=None, start=1.0, end=end, code=2, merged=None,
                         phases=(Phase(WAITING, 1.0, 1.5), Phase(CHECKING, 1.5, end)))

    def branches(self):
        return [found.branch for found in wait_history.read(self.common)]

    def test_an_entry_reads_back_as_written_and_no_history_reads_as_none(self):
        self.assertEqual(wait_history.read(self.common), [])
        self.add("feat/ä")
        found, = wait_history.read(self.common)
        self.assertEqual(found, Entry(found.id, "feat/ä", BASE, None, 1.0, 2.0, 2, None,
                                      (Phase(WAITING, 1.0, 1.5), Phase(CHECKING, 1.5, 2.0))))
        data = json.loads(self.current.read_text())
        self.assertEqual((data["v"], data["start"]), (1, "1970-01-01T00:00:01.000Z"))
        self.assertEqual(data["phases"][0]["phase"], "waiting")

    def test_a_line_cut_off_costs_only_itself(self):
        self.add("a")
        with open(self.current, "a") as file:
            file.write('{"v": 1, "id": "cut')
        self.add("b")
        self.assertEqual(self.branches(), ["a", "b"])

    def test_lines_of_another_format_or_shape_are_passed_over_and_unknown_fields_do_no_harm(self):
        self.add("a")
        good = json.loads(self.current.read_text())
        odd = [{**good, "v": 2}, {**good, "code": "0"}, {**good, "branch": 3}, {**good, "phases": [1]}, {**good, "end": "x"},
               {**good, "end": "2026-12-30T09:00:00"}, [], 5, None]
        with open(self.current, "a") as file:
            file.writelines(json.dumps(line) + "\n" for line in odd + [{**good, "id": "new", "extra": True}])
        self.assertEqual([found.id for found in wait_history.read(self.common)], [good["id"], "new"])

    def test_a_full_file_makes_room_and_only_the_one_before_it_stays(self):
        with mock.patch.object(wait_history, "FULL", 1):
            for branch in "abc":
                self.add(branch)
        self.assertEqual(self.branches(), ["b", "c"])
        self.assertEqual(len(self.current.read_text().splitlines()), 1)

    def test_since_leaves_out_what_ended_before(self):
        self.add("a", end=10.0)
        self.add("b", end=20.0)
        self.assertEqual([found.branch for found in wait_history.read(self.common, since=20.0)], ["b"])

    def test_waits_that_end_at_once_each_keep_their_line(self):
        threads = [threading.Thread(target=self.add, args=(f"t{n}",)) for n in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(self.branches()), sorted(f"t{n}" for n in range(12)))


class ReportTest(unittest.TestCase):
    def test_the_clock_shows_hours_only_when_there_are_some(self):
        self.assertEqual([stats.clock(seconds) for seconds in (0, 5, 65, 3599.6, 3665)],
                         ["0:00", "0:05", "1:05", "1:00:00", "1:01:05"])

    def test_the_report_adds_up_phases_results_and_failed_checks(self):
        entries = [entry("a", 0, [(WAITING, 0, 10), (CHECKING, 10, 70), (WAITING, 70, 90), (CHECKING, 90, 150)]),
                   entry("b", 2, [(WAITING, 200, 210), (CHECKING, 210, 240)]),
                   entry("c", 10, [(WAITING, 300, 305)]),
                   entry("d", 0, [(APPROVAL, 400, 4000)], merged=None),
                   entry("e", 143, [(WAITING, 5000, 5001)])]
        lines = stats.report(entries, 14).splitlines()
        self.assertEqual(lines[0], "plyline wait in this clone, the last 14 days: 5 runs")
        self.assertEqual([line.split() for line in lines[2:6]],
                         [["median", "longest", "total"], ["lock", "wait", "0:20", "0:30", "0:40"],
                          ["check", "1:15", "2:00", "2:30"], ["approval", "1:00:00", "1:00:00", "1:00:00"]])
        self.assertIn("Results: merged 1, already merged 1, check failed 1, needs approval 1, other 1", lines)
        self.assertIn("Failed checks took 0:30 of the 2:30 spent checking", lines)
        self.assertIn("Checks that began while another task waited: 0 of 3 (0%)", lines)

    def test_a_check_counts_as_crowded_only_while_another_task_queues_for_the_same_branch(self):
        checking = entry("a", 0, [(WAITING, 0, 10), (CHECKING, 10, 70)])
        queues = [(WAITING, 5, 70), (CHECKING, 70, 90)]
        self.assertEqual(stats.crowded([checking, entry("b", 0, queues)]), (1, 2))
        self.assertEqual(stats.crowded([checking, entry("b", 4, [(WAITING, 5, 70)])]), (1, 1))
        self.assertEqual(stats.crowded([checking, entry("b", 0, queues, base="other")]), (0, 2))
        self.assertEqual(stats.crowded([checking, entry("a", 0, queues)]), (0, 2))
        self.assertEqual(stats.crowded([checking, entry("b", 11, [(WAITING, 5, 70)])]), (0, 1))

    def test_a_clock_set_back_takes_nothing_off(self):
        self.assertEqual(entry(phases=[(CHECKING, 50, 10), (CHECKING, 10, 20)]).spent(CHECKING), 10)


class RecordedWaitTest(StateCase):
    def history(self):
        return wait_history.read(self.common)

    def last(self):
        return self.history()[-1]

    def names(self):
        return [phase.name for phase in self.last().phases]

    def test_a_failed_wait_and_the_one_that_merges_are_both_in_the_stats(self):
        self.assertExit(self.plyline(self.main, "stats"), 0, "No plyline wait ended in this clone in the last 14 days")
        worktree = self.start("feat/a", {**A, **FAILS})
        began = time.time()
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 2, " for the lock, checked for ")
        failed = self.last()
        self.assertEqual((failed.branch, failed.base, failed.code, failed.merged), ("feat/a", BASE, 2, None))
        self.assertEqual(failed.head, git(worktree, "rev-parse", "HEAD"))
        self.assertEqual(self.names(), [WAITING, CHECKING])
        self.assertTrue(began - 1 <= failed.start <= failed.phases[0].start <= failed.phases[1].end <= failed.end)
        write(worktree, {"FAIL": None}, "fixed")
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 0)
        self.assertLess(result.out.index("checked for"), result.out.index("Next: "))
        self.assertEqual((self.last().code, self.last().merged), (0, self.sha(f"refs/heads/{BASE}")))
        self.assertExit(self.plyline(self.main, "stats", "--days", "1"), 0, "Results: merged 1, check failed 1")
        lines = self.plyline(worktree, "stats", "--json").out.splitlines()
        self.assertEqual([json.loads(line)["code"] for line in lines], [2, 0])

    def test_a_wait_for_a_task_that_already_merged_counts_no_second_merge(self):
        worktree = self.start("a", A)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0, "already merged")
        self.assertEqual((self.last().code, self.last().merged, self.names()), (0, None, []))

    def test_a_wait_that_loses_the_lock_records_both_turns(self):
        self.hold_checks()
        wait = self.background(self.start("robbed", B))
        self.until_phase("robbed", CHECKING)
        with LockHolder(self.store):
            self.until_phase("robbed", WAITING)
        self.let_go()
        out, _ = wait.communicate(timeout=LONG)
        self.assertEqual(wait.returncode, 0, out)
        self.assertEqual(self.names(), [WAITING, CHECKING, WAITING, CHECKING])

    @unittest.skipIf(sys.platform == "win32", "Windows ends a process without telling it")
    def test_a_wait_told_to_end_is_recorded_with_the_time_so_far(self):
        self.hold_checks()
        wait = self.background(self.start("ended", B))
        self.until_phase("ended", CHECKING)
        wait.send_signal(signal.SIGTERM)
        wait.communicate(timeout=LONG)
        self.assertEqual((self.last().code, self.names()), (143, [WAITING, CHECKING]))

    def test_a_timeout_and_a_missing_reason_ran_no_check(self):
        fewer = self.start("fewer", {"test_lib.py": DROP_THREE})
        result = self.plyline(fewer, "wait")
        self.assertExit(result, 11)
        self.assertNotIn("checked for", result.out)
        git(self.main, "config", "plyline.timeout", "2")
        late = self.start("late", B)
        with LockHolder(self.store):
            self.assertExit(self.plyline(late, "wait"), 4)
        self.assertEqual([(found.code, found.spent(CHECKING)) for found in self.history()], [(11, None), (4, None)])

    def test_a_wait_that_cant_write_the_history_merges_all_the_same(self):
        worktree = self.start("a", A)
        (self.common / "plyline" / "history.jsonl").mkdir(parents=True)
        self.assertExit(self.plyline(worktree, "wait"), 0, f"a merged into {BASE}")


class ArgumentTest(PlylineTest):
    @unittest.skipIf(sys.platform == "win32", "Windows reports a closed pipe as another error")
    def test_a_reader_that_stops_early_gets_no_traceback(self):
        now = time.time()
        for n in range(1500):
            wait_history.add(self.main / ".git", branch=f"t{n}", base=BASE, head=None, start=now, end=now, code=8,
                             merged=None, phases=())
        command, environ = plyline_command("stats", "--json")
        process = subprocess.Popen(command, cwd=self.main, env=environ, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        process.stdout.readline()
        process.stdout.close()
        self.assertEqual((process.stderr.read(), process.wait(timeout=LONG)), (b"", 0))
        process.stderr.close()

    def test_days_takes_only_whole_numbers_from_1(self):
        for days in ("0", "-1", "1.5", "x"):
            self.assertExit(self.plyline(self.main, "stats", f"--days={days}"), 8, "number of days")


if __name__ == "__main__":
    unittest.main()
