"""The main page: what a person sees and what the keys do"""
import os
import re
import unittest
from unittest import mock

from scene import (APPROVE, BASE, HOUR, MINUTE, NOW, AgentState, Delivery, Watch, ago, agent, base, checking, ended,
                   held, look, merge, press, task, waiting)
from plyline.dashboard.board_view import Choice
from rich.cells import cell_len
from textual.events import MouseScrollDown, MouseScrollUp

LOST = "feat/login removes more tests than it adds, so a person approves it before it merges."
TITLES = ["文章 schema", "看板與權限的資料表設計", "Work queue", "推文解析", "Fix the timezone of old posts", "站內信",
          "OIDC 登入", "Rate limit 與登入次數限制", "全文搜尋", "API 共用核心"]


def ten_tasks():
    """Ten tasks at once, one of each kind that matters"""
    tasks = [task(f"feat/t{n}", title) for n, title in enumerate(TITLES)]
    agents = [agent(f"a{n}", f"feat/t{n}", started=ago((60 - n) * MINUTE)) for n in range(10)]
    waits = [checking("feat/t0"), waiting("feat/t1"), ended(10, LOST, "feat/t2"),
             ended(2, "check failed: make test", "feat/t3")]
    done = [merge(f"done/{n}", f"m{n}", ago((20 + n) * MINUTE), f"完成的任務 {n}") for n in range(5)]
    return dict(tasks=tasks, agents=agents, waits=waits, locks=[held("feat/t0")], bases=[base(*done)])


class PageTest(unittest.IsolatedAsyncioTestCase):
    async def seen(self, size=(100, 30), keys=(), **given):
        watch = Watch(look(**given))
        async with watch.app.run_test(size=size) as pilot:
            await pilot.pause()
            await press(pilot, *keys)
            return watch.lines

    def assertSound(self, lines, size):
        """No line is wider than the window, and every frame closes where it opened"""
        self.assertEqual(len(lines), size[1])
        width = min(size[0], next((cell_len(line) for line in lines if line.startswith("╔")), size[0]))
        for line in lines:
            self.assertEqual(cell_len(line), size[0], line)
            if line.startswith("║"):
                self.assertEqual((line.rstrip()[-1], cell_len(line.rstrip())), ("║", width), line)
        self.assertEqual(sum(line.count("╔") for line in lines), sum(line.count("╝") for line in lines))


class NeedsYouTest(PageTest):
    async def test_a_task_that_waits_for_an_approval_shows_what_and_what_to_do(self):
        """AC4"""
        watch = Watch(look([task()], [ended(10, LOST)]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertIn("! 1 needs you", watch.lines[1])
            self.assertRegex(watch.lines[2], r"approval +\[Login\]")
            self.assertIn(f"removes more tests than it adds; waited 5m.  {APPROVE}", watch.lines[3])
            await watch.show(pilot, look([task()], [checking()], locks=[held()]))
            self.assertNotIn("needs you", watch.text)
            self.assertNotIn(APPROVE, watch.text)

    async def test_nothing_to_do_takes_one_line(self):
        lines = await self.seen(tasks=[task()])
        self.assertNotIn("needs you", "\n".join(lines))
        self.assertTrue(lines[1].startswith("╔═ Quest log   In progress 1 ═"))

    async def test_merged_tasks_that_can_be_delivered_ask_for_a_look(self):
        """AC4"""
        for size in ((100, 30), (80, 24)):
            text = "\n".join(await self.seen(size, bases=[base(merge(), merge("docs/a", "m2", unchecked=True))]))
            self.assertIn("? QUEST COMPLETE  2 tasks merged", text)
            whole = " ".join(text.replace("║", " ").split())
            self.assertIn("1 of them without a check", whole)
            self.assertIn("ask your agent in the conversation to deliver plyline/beta to main", whole)

    async def test_more_than_fit_are_counted(self):
        tasks = [task(f"feat/t{n}", f"Task {n}", status="waiting: approval") for n in range(12)]
        lines = await self.seen((80, 16), tasks=tasks)
        self.assertSound(lines, (80, 16))
        text = "\n".join(lines)
        self.assertIn("! 12 need you", text)
        self.assertRegex(text, r"\+\d+ more need you ═╝")
        self.assertIn(APPROVE, text)
        self.assertTrue(any(line.startswith("║ >") for line in lines))

    async def test_reasons_go_one_by_one_and_only_as_far_as_the_window_asks_for(self):
        long = "removes more tests than it adds and also changes what two of the others check about the mail queue"
        tasks = [task(f"feat/t{n}", f"Task {n}") for n in range(4)]
        waits = [ended(10, f"feat/t{n} {long}", f"feat/t{n}") for n in range(4)]
        whole = []
        for height in range(14, 34):
            lines = await self.seen((80, height), tasks=tasks, waits=waits)
            self.assertSound(lines, (80, height))
            box = lines[1:next(n for n, line in enumerate(lines) if line.startswith("╚"))]
            self.assertIn("! 4 need you", box[0])
            for n in range(4):
                self.assertEqual(sum(f"[Task {n}]" in line for line in box), 1)
            self.assertEqual(sum(APPROVE in line for line in box), 1)
            whole.append(sum("waited 5m" in line for line in box))
        self.assertEqual(whole, sorted(whole))
        self.assertEqual(whole[-1], 4)
        self.assertTrue({1, 2, 3} & set(whole), whole)

    async def test_the_next_step_is_a_whole_sentence_in_the_smallest_window(self):
        for given in (dict(bases=[base(merge())]),
                      dict(tasks=[task()], waits=[ended(10, LOST)], bases=[base(), base(name="next")])):
            text = "\n".join(await self.seen((60, 14), **given))
            whole = " ".join(text.replace("║", " ").split())
            self.assertRegex(whole, "Try them, then ask your agent in the conversation to deliver plyline/beta to main|"
                                    f"{APPROVE}")


def boxes(lines):
    """(the lines about tasks in progress, the lines of Merge), each with its title and without what comes after"""
    end = next((y for y, line in enumerate(lines) if "Combat log " in line), len(lines))
    at = next(y for y, line in enumerate(lines) if y > 1 and re.search(r"^(╔═)? ?>?Merge |^ Done ", line))
    return lines[1:at], lines[at:end]


class CheckingTest(PageTest):
    """The task that is being checked stands in Merge, and only there"""
    given = dict(tasks=[task(), task("feat/cart", "購物車"), task("feat/n", "Next")],
                 waits=[checking(), waiting(), ended(2, "check failed: make test", "feat/n")], locks=[held()],
                 bases=[base(merge())])

    async def test_it_leaves_the_tasks_in_progress_and_their_count(self):
        """AC44"""
        for size in ((100, 30), (60, 14), (180, 50)):
            lines = [line[:120] for line in await self.seen(size, **self.given)]
            tasks, merges = boxes(lines)
            self.assertIn("In progress 2 ", tasks[0])
            self.assertNotIn("[Login]", "\n".join(tasks))
            self.assertEqual(sum("[Login]" in line for line in merges), 1)
            for name in ("[購物車]", "[Next]"):
                self.assertEqual(sum(name in line for line in tasks), 1)
                self.assertNotIn(name, "\n".join(merges))

    async def test_its_line_says_for_how_long_and_how_many_wait(self):
        """AC45"""
        lines = await self.seen(**self.given, typical={BASE: 240})
        _, merges = boxes(lines)
        self.assertRegex(merges[1], r"^║   \[Login\]  checking for 3m of ~4m; 1 task waiting behind it +║$")
        self.assertRegex(merges[2], r"^║   \[Search\] ")
        self.assertNotIn("■", "".join(merges))
        lines = await self.seen(tasks=[task()], waits=[checking()], locks=[held()])
        self.assertRegex("\n".join(lines), r"╔═ Merge   Done 0 ═+╗\n║ > \[Login\]  checking for 3m +║\n╚")

    async def test_the_name_gives_way_to_what_goes_on(self):
        title = "Rename getUser() to fetchUser()"
        given = {**self.given, "tasks": [task(title=title), *self.given["tasks"][1:]]}
        self.assertIn(f"║   [{title}]  checking for 3m; 1 task waiting behind it", "\n".join(await self.seen(**given)))
        self.assertRegex("\n".join(await self.seen((60, 14), **given)),
                         r"║   \[Rename\S* ?\S*\.\.\.\]  checking for 3m; 1 task waiting")

    async def test_with_nothing_else_the_first_box_says_so(self):
        text = "\n".join(await self.seen(tasks=[task()], waits=[checking()], locks=[held()]))
        self.assertIn("In progress 0 ", text)
        self.assertRegex(text, r"║ No other tasks in progress +║")
        self.assertNotIn("plyline start", text)
        self.assertNotIn("No other tasks", "\n".join(await self.seen(**self.given)))

    async def test_who_waits_or_has_a_lock_nobody_checks_with_stays_among_the_tasks(self):
        """AC44"""
        given = dict(tasks=[task(), task("feat/cart", "Cart")], bases=[base(merge())])
        for waits, locks in (([waiting("feat/login"), waiting(since=ago(MINUTE))], []),
                             ([ended(10, "removes 2 tests", since=ago(MINUTE)), waiting()], [held()]),
                             ([ended(2, "check failed", since=ago(MINUTE)), waiting()], [held()])):
            tasks, merges = boxes(await self.seen(**given, waits=waits, locks=locks))
            for name in ("[Login]", "[Cart]"):
                self.assertEqual(sum(name in line for line in tasks), 1)
            self.assertRegex(merges[1], r"^║   \[Search\] ")

    async def test_with_several_bases_each_line_says_which_it_is_about(self):
        given = dict(tasks=[task(), task("feat/n", "Next", base="next")], bases=[base(merge()), base(name="next")])
        lines = await self.seen(**given, locks=[held()])
        self.assertTrue(any(line.startswith(f"║   {BASE}  [Login]  checking for 3m ") for line in lines))
        # Nobody has the other one
        self.assertFalse(any(line.startswith("║   next") for line in lines))
        lines = await self.seen(**given, locks=[held("feat/n", name="next"), held()])
        self.assertTrue(any(line.startswith(f"║ > {BASE}  [Login]  checking for 3m ") for line in lines))
        self.assertTrue(any(line.startswith("║   next          [Next]  checking for 3m ") for line in lines))
        self.assertIn("No other tasks in progress", "\n".join(lines))

    async def test_keys_and_clicks_select_and_open_it(self):
        """AC45"""
        watch = Watch(look(**self.given))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "j", "j")
            self.assertRegex(watch.selected[0], r"^║ > \[Login\]  checking for 3m")
            await press(pilot, "j")
            self.assertIn("[Search]", watch.selected[0])
            await press(pilot, "k", "enter")
            self.assertRegex(watch.lines[2], r"^ \[Login\] +checking +$")
            await press(pilot, "escape", "k")
            self.assertIn("[購物車]", watch.selected[0])
            at = next(y for y, line in enumerate(watch.lines) if "[Login]" in line)
            await pilot.click(offset=(50, at))
            await pilot.pause()
            self.assertIn("[Login]", watch.selected[0])
            await pilot.click(offset=(50, at))
            await pilot.pause()
            self.assertIn("Esc back", watch.lines[-1])

    async def test_the_selection_goes_along_through_every_stage(self):
        """AC45 and AC46: queued, checked, failed, fixed, checked again and merged"""
        others = [task("feat/a", "Alpha"), task("feat/b", "Beta")]
        busy, old = dict(tasks=[*others, task()]), merge()
        steps = [(dict(**busy, waits=[waiting("feat/login")]), 0, r"queued +\[Login\]"),
                 (dict(**busy, waits=[checking()], locks=[held()]), 1, r"> \[Login\]  checking for 3m"),
                 (dict(**busy, waits=[ended(2, "check failed: make test")]), 0, r"failed +\[Login\]"),
                 (dict(**busy, agents=[agent()]), 0, r"coding +\[Login\]"),
                 (dict(**busy, waits=[waiting("feat/login")]), 0, r"queued +\[Login\]"),
                 (dict(**busy, waits=[checking()], locks=[held()]), 1, r"> \[Login\]  checking for 3m"),
                 (dict(tasks=others, bases=[base(merge("feat/login", "m2", ago(MINUTE), "Login"), old)]), 1,
                  r"> \[Login\]  feat/login .*~1m ago")]
        for size in ((100, 30), (60, 20)):
            watch = Watch(look(**{"bases": [base(old)], **steps[0][0]}))
            async with watch.app.run_test(size=size) as pilot:
                await pilot.pause()
                while "[Login]" not in watch.selected[0]:
                    await press(pilot, "j")
                for given, box, says in steps:
                    with self.subTest(size=size, says=says):
                        await watch.show(pilot, look(**{"bases": [base(old)], **given}))
                        watch.now += 1
                        watch.app.move()
                        self.assertEqual(len(watch.selected), 1)
                        self.assertRegex(watch.selected[0], says)
                        self.assertIn(watch.selected[0], boxes(watch.lines)[box])
                        # The line that repeats the selected row in a low window has its branch, not its name
                        self.assertEqual(sum("[Login]" in line for part in boxes(watch.lines) for line in part), 1)

    async def test_a_dropped_one_leaves_the_row_next_to_it_selected_in_the_same_box(self):
        watch = Watch(look(**self.given))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "j", "j")
            self.assertIn("[Login]", watch.selected[0])
            await watch.show(pilot, look(**{**self.given, "tasks": self.given["tasks"][1:], "locks": []}))
            self.assertIn("[Search]", watch.selected[0])


class LockTest(PageTest):
    """What is wrong with a lock still shows in Merge"""

    async def test_a_holder_that_may_be_gone_is_told_first(self):
        """AC47"""
        for size in ((100, 30), (60, 14)):
            _, merges = boxes(await self.seen(size, tasks=[task(), task("feat/cart", "Cart")], waits=[waiting()],
                                              locks=[held(renewed=ago(HOUR))]))
            self.assertRegex(merges[1], r"^║   \[Login\]  may be gone: it stopped renewing")
        self.assertIn("may be gone: it stopped renewing the lock; checking for 3m; 1 task waiting behind it", "\n".join(
            await self.seen(tasks=[task(), task("feat/cart", "Cart")], waits=[waiting()],
                            locks=[held(renewed=ago(HOUR))])))

    async def test_a_lock_of_a_task_that_stands_among_the_others_may_be_left_behind(self):
        """AC44 and AC47: the task shows once, and that its lock is stuck shows too"""
        killed = checking(since=ago(2 * MINUTE))._replace(running=False)
        tasks, merges = boxes(await self.seen(tasks=[task()], waits=[killed], locks=[held(renewed=ago(HOUR))]))
        self.assertTrue(any(re.search(r"failed +\[Login\]", line) for line in tasks))
        self.assertIn("The task that has the lock may be gone: it stopped renewing the lock", merges[1])
        self.assertNotIn("[Login]", "\n".join(merges))

    async def test_a_holder_nobody_can_read_is_told(self):
        """AC47"""
        for size in ((100, 30), (60, 14)):
            text = "\n".join(await self.seen(size, tasks=[task(f"feat/t{n}") for n in range(20)],
                                             locks=[held(None, None, None)]))
            self.assertIn("taken, but can't read by whom", text)

    async def test_a_holder_without_a_record_here_shows_by_its_branch(self):
        """AC47"""
        given = dict(tasks=[task("feat/cart", "Cart")], waits=[waiting()], locks=[held("feat/far")])
        tasks, merges = boxes(await self.seen(**given))
        self.assertRegex(merges[1], r"^║   \[feat/far\]  checking for 3m; 1 task waiting behind it +║$")
        self.assertIn("In progress 1 ", tasks[0])
        tasks, merges = boxes(await self.seen(**given, unread=["feat/far"]))
        self.assertRegex(merges[1], r"^║   \[feat/far\]  checking for 3m; .*; can't read this task yet +║$")
        self.assertIn("In progress 1 ", tasks[0])
        self.assertNotIn("feat/far]", "\n".join(tasks))
        watch = Watch(look(**given))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "j")
            self.assertIn("[Cart]", watch.selected[0])


class TasksTest(PageTest):
    async def test_a_row_names_the_stage_the_title_the_agent_the_action_and_the_time(self):
        lines = await self.seen(tasks=[task()], agents=[agent()])
        at = next(n for n, line in enumerate(lines) if line.startswith("║ >"))
        self.assertRegex(lines[at], r"coding +\[Login\] +implementer +30m ║")
        self.assertRegex(lines[at + 1], r"║ +■ ■ ■ ■ ■  Edit: login\.py +║")

    async def test_a_task_without_a_title_goes_by_its_branch(self):
        lines = await self.seen(tasks=[task(title="")])
        self.assertRegex(next(line for line in lines if line.startswith("║ >")), r"idle +\[feat/login\]")

    async def test_failed_and_stalled_tasks_come_first_with_the_reason(self):
        """AC3"""
        tasks = [task("feat/a", "Fine"), task("feat/b", "Broken"), task("feat/c", "Stuck", changed=ago(3 * HOUR))]
        lines = await self.seen(tasks=tasks, agents=[agent("a", "feat/a")],
                                waits=[ended(2, "check failed: make test", "feat/b")])
        rows = [at for at, line in enumerate(lines)
                if line.startswith("║ ") and line[6:14].strip() in ("failed", "stalled", "coding")]
        self.assertEqual([lines[at][6:14].strip() for at in rows], ["failed", "stalled", "coding"])
        self.assertIn("check failed: make test; 5m ago", lines[rows[0] + 1])
        self.assertIn("no activity for 3h00m", lines[rows[1] + 1])

    async def test_failed_and_stalled_are_red_and_an_approval_is_yellow(self):
        """AC3"""
        watch = Watch(look([task("feat/b", "Broken"), task("feat/c", "Stuck", changed=ago(3 * HOUR)),
                            task("feat/d", "Ask")],
                           [ended(2, "check failed", "feat/b"), ended(10, "feat/d loses tests", "feat/d")]),
                      at_rest=True)
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            colors = {}
            for y in range(30):
                for segment in watch.app.canvas.render_line(y):
                    if segment.style.color:
                        colors.setdefault(segment.text.strip(), segment.style.color.name)
        self.assertEqual((colors["failed"], colors["stalled"], colors["approval"]), ("#ff7a62", "#ff7a62", "#ffd100"))

    async def test_the_selected_rows_branch_and_whole_note_stand_below_the_list(self):
        reason = "check failed: make a rather long target that the row has to cut"
        others = [task(f"feat/t{n}", f"Task {n}") for n in range(12)]
        lines = await self.seen(tasks=[task(), *others], waits=[ended(2, reason)])
        self.assertFalse(any(line.startswith("║ >") and reason in line for line in lines))
        self.assertTrue(any(line.startswith(f"║ feat/login  {reason}; 5m ago") for line in lines))

    async def test_agents_without_a_task_stand_apart(self):
        """AC6"""
        other = agent("x", None, description="Look into the CI", kind="searcher")
        lines = await self.seen(tasks=[task()], agents=[other])
        at = next(n for n, line in enumerate(lines) if line.startswith("║ Other agents"))
        self.assertRegex(lines[at + 1], r"running +Look into the CI +searcher")

    async def test_an_agent_of_a_session_that_ended_is_not_shown_as_running(self):
        """AC1"""
        lines = await self.seen(tasks=[task()], agents=[agent("x", None, AgentState.SESSION_GONE)])
        row = next(line for line in lines if "Build the login page" in line)
        self.assertIn(" cut off ", row)
        self.assertIn("0 agents running", lines[0])

    async def test_a_stopped_agent_is_shown_as_stopped(self):
        """AC1"""
        lines = await self.seen(tasks=[task()], agents=[agent("x", None, AgentState.STOPPED, active=ago(120))])
        at = next(n for n, line in enumerate(lines) if "Other agents" not in line and "Build the login page" in line)
        self.assertRegex(lines[at], r"stopped +Build the login page +implementer +28m")
        self.assertRegex(lines[at + 1], r"║ +stopped 2m ago +║")
        self.assertIn("0 agents running", lines[0])

    async def test_a_task_that_cannot_be_read_yet_is_named(self):
        self.assertIn("Can't read this task yet: [feat/login]", "\n".join(await self.seen(unread=["feat/login"])))

    async def test_agents_that_cannot_be_read_are_not_shown_as_none(self):
        """AC10"""
        lines = await self.seen(tasks=[task()], problem="can't read /home/dev/.claude: Permission denied")
        self.assertRegex(next(line for line in lines if line.startswith("║ >")), r"\[Login\] +can't read")
        self.assertIn("Agents don't show: can't read /home/dev/.claude: Permission denied", "\n".join(lines))
        self.assertIn("2 agent records couldn't be read", "\n".join(await self.seen(tasks=[task()], skipped=2)))

    async def test_no_width_hides_that_agents_cannot_be_read(self):
        """AC10"""
        for width in (60, 66, 80, 100, 200):
            for trouble in (None, "can't read origin: Connection refused"):
                lines = await self.seen((width, 24), tasks=[task(f"feat/t{n}") for n in range(20)], trouble=trouble,
                                        problem="can't read /home/dev/.claude: Permission denied")
                self.assertIn("can't read agents", lines[0])
                self.assertNotIn("0 agents", lines[0])
                self.assertIn("-> main", lines[0])

    async def test_lines_nobody_can_select_show_from_the_row_next_to_them(self):
        """At either end of a list there is no row left that would bring them into view"""
        tasks = [task(f"feat/t{n:02}", f"Task {n:02}") for n in range(16)]
        for size in ((80, 24), (60, 20)):
            for given, says in ((dict(unread=["feat/unread"], skipped=2), "2 agent records couldn't be read"),
                                (dict(unread=["feat/unread"]), "Can't read this task yet: [feat/unread]"),
                                (dict(problem="can't read it"), "Agents don't show: can't read it")):
                with self.subTest(size=size, says=says):
                    lines = await self.seen(size, ["j"] * 15, tasks=tasks, **given)
                    self.assertTrue(any(line.startswith("║ >   idle       [Task 15]") for line in lines))
                    self.assertIn(says, "\n".join(lines))

    async def test_the_heading_of_the_other_agents_never_ends_the_visible_part(self):
        seen = 0
        for count in range(8, 16):
            tasks = [task(f"feat/t{n}", f"Task {n}") for n in range(count)]
            lines = await self.seen((80, 24), tasks=tasks, agents=[agent("x", None, description="Look into the CI")])
            for at, line in enumerate(lines):
                if line.startswith("║ Other agents"):
                    seen += 1
                    self.assertIn("Look into the CI", lines[at + 1])
            hidden = next((line for line in lines if " below ═╝" in line), None)
            shown = sum(line[6:10] == "idle" for line in lines)
            if hidden and "Look into" not in "\n".join(lines):
                self.assertIn(f" {count - shown + 2} below", hidden)
        self.assertTrue(seen)

    async def test_text_that_looks_like_markup_shows_as_it_is(self):
        title = "[red]hi[/red] [link=x]a"
        lines = await self.seen(tasks=[task(title=title)], agents=[agent(action="Bash: [bold]ls[/] [@click=quit]")])
        at = next(n for n, line in enumerate(lines) if line.startswith("║ >"))
        self.assertIn(f"[{title}]", lines[at])
        self.assertIn("Bash: [bold]ls[/] [@click=quit]", lines[at + 1])


class RoomTest(PageTest):
    asks = [f"feat/ask{n}" for n in range(12)]

    def given(self, asking, others=0):
        branches = [*self.asks[:asking], *(f"feat/t{n}" for n in range(others))]
        return dict(tasks=[task("feat/a", "Alpha"), task("feat/b", "Beta", base="next"),
                           *(task(branch, branch) for branch in branches)],
                    waits=[ended(10, "removes 2 tests", branch) for branch in self.asks[:asking]],
                    locks=[held("feat/a"), held("feat/b", name="next")], bases=[base(merge()), base(name="next")],
                    agents=[agent("a", "feat/a"), agent("b", "feat/b")])

    async def test_a_check_there_is_no_room_for_is_counted_next_to_the_one_that_shows(self):
        framed = set()
        for asking, others in ((0, 0), (0, 9), (1, 3), (4, 0), (4, 5), (6, 1), (12, 0)):
            for keys in ([], ["e"], ["d"]):
                for size in ((60, 14), (100, 15), (60, 16), (100, 18), (60, 22), (100, 30)):
                    with self.subTest(asking=asking, others=others, keys=keys, size=size):
                        lines = await self.seen(size, keys, **self.given(asking, others))
                        self.assertSound(lines, size)
                        _, merges = boxes(lines)
                        known = sum("checking for" in line for line in merges)
                        self.assertGreaterEqual(known, 1)
                        left_out = re.search(r"\+1 more(?! +d shows)", "\n".join(merges))
                        self.assertEqual(bool(left_out), known == 1)
                        framed.add(merges[0].startswith("╔"))
                        # What needs the person goes first, and what doesn't fit is counted
                        shown = sum(bool(re.search(r"approval +\[", line)) for line in lines)
                        more = re.search(r"\+(\d+) more need you", "\n".join(lines))
                        self.assertEqual(shown + (int(more[1]) if more else 0), asking)
        self.assertEqual(framed, {True, False})

    async def test_what_is_wrong_with_a_lock_comes_before_a_check(self):
        """AC47: the page has no other word about it, while the task can be selected"""
        wrong = [(held(None, None, None, "next"), "taken, but can't read by whom"),
                 (held("feat/far", renewed=ago(HOUR), name="next"), "may be gone")]
        for asking in (0, 5, 12):
            for lock, says in wrong:
                given = self.given(asking)
                given.update(tasks=[one for one in given["tasks"] if one.base != "next"], locks=[held("feat/a"), lock],
                             waits=[*given["waits"], checking("feat/a")], agents=[])
                watch = Watch(look(**given))
                async with watch.app.run_test(size=(60, 14)) as pilot:
                    await pilot.pause()
                    self.assertIn(says, watch.text)
                    await press(pilot, *["j"] * asking)
                    self.assertTrue(any(re.match(r"^(║ )?>.*\[Alpha\]  checking for", line) for line in watch.lines))

    async def test_the_other_tasks_make_room_for_the_check_and_the_done_ones_for_them(self):
        lines = await self.seen((60, 14), **self.given(0, 9))
        tasks, merges = boxes(lines)
        self.assertGreaterEqual(sum("checking for" in line for line in merges), 1)
        self.assertGreaterEqual(sum("idle" in line for line in tasks), 3)
        self.assertNotIn("[Search]", "\n".join(merges))

    async def test_each_check_can_be_selected_where_only_one_fits(self):
        for size in ((60, 14), (100, 15)):
            for asking in (0, 4, 12):
                watch = Watch(look(**self.given(asking)))
                async with watch.app.run_test(size=size) as pilot:
                    await press(pilot, *["j"] * asking)
                    for name in ("Alpha", "Beta"):
                        [line] = [line for line in watch.lines if "checking for" in line and line[1:3] != "  "
                                  and ">" in line[:3]]
                        self.assertIn(f"[{name}]", line)
                        await press(pilot, "j")
                    await press(pilot, *["k"] * (asking + 2), *["j"] * asking, "enter")
                    self.assertRegex(watch.lines[2], r"^ \[(Alpha|Beta)\] +checking")


class DoneTest(PageTest):
    async def test_the_newest_three_show_and_d_shows_the_rest(self):
        done = [merge(f"feat/d{n}", f"m{n}", ago((n + 1) * MINUTE), f"Done task {n}") for n in range(5)]

        def listed(lines):
            return [n for n in range(5) if any(line[4:].startswith(f"[Done task {n}] ") for line in lines)]

        size = 100, 19  # what three of them need next to the other boxes
        lines = await self.seen(size, tasks=[task()], bases=[base(*done)])
        self.assertEqual(listed(lines), [0, 1, 2])
        self.assertTrue(any("+2 more" in line for line in lines))
        lines = await self.seen(size, ["d"], tasks=[task()], bases=[base(*done)])
        self.assertEqual(listed(lines), [0, 1, 2, 3, 4])
        lines = await self.seen(size, ["d", "d"], tasks=[task()], bases=[base(*done)])
        self.assertTrue(any("+2 more" in line for line in lines))

    async def test_times_that_git_does_not_know_exactly_are_marked_and_so_is_a_missing_check(self):
        """AC8"""
        text = "\n".join(await self.seen(bases=[base(merge(unchecked=True))], agents=[
            agent(branch="feat/search", state=AgentState.FINISHED, started=ago(53 * MINUTE), active=ago(14 * MINUTE))]))
        self.assertRegex(text, r"\[Search\] +feat/search +no check +took ~40m +~13m ago")
        self.assertRegex(text, r"Done 1 ═+ not in main yet")

    async def test_what_is_wrong_with_the_target_is_said_instead_of_nothing_to_deliver(self):
        for delivery, target, says in ((Delivery.IS_TARGET, BASE, "name another branch with --into"),
                                       (Delivery.UNKNOWN_TARGET, None, "name the branch with --into"),
                                       (Delivery.NO_TARGET, "live", "live doesn't exist on the remote"),
                                       (Delivery.UNREAD, "main", "can't read its commits right now")):
            with self.subTest(delivery):
                given = look([task()], bases=[base(target=target, delivery=delivery)], target=target)
                watch = Watch(given)
                async with watch.app.run_test(size=(100, 30)) as pilot:
                    await pilot.pause()
                    self.assertIn(says, watch.text)
                    self.assertIn(f"{BASE} -> {target or '?'}", watch.lines[0])
                    self.assertNotIn("nothing to deliver", watch.text)

    async def test_what_stands_above_the_done_tasks_comes_back_with_the_first(self):
        done = [merge(f"done/{n}", f"m{n}", ago(n * MINUTE), f"Done {n:02}") for n in range(20)]
        bases = [base(*done), base(name="next", target=None, delivery=Delivery.UNKNOWN_TARGET)]
        for keys, there in ((["d"], True), (["d", *"j" * 20], False), (["d", *"j" * 20, *"k" * 19], True)):
            text = "\n".join(await self.seen((80, 24), keys, tasks=[task()], bases=bases))
            self.assertEqual("name the branch with --into" in text, there, text)

    async def test_a_base_nobody_has_is_said(self):
        watch = Watch(look(bases=[], missing=("typo",)))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertIn("typo doesn't exist on origin", watch.text)


class EventsTest(PageTest):
    async def test_events_since_the_last_key_are_marked_until_the_next(self):
        watch = Watch(look([task()], agents=[agent("old", description="Old work")]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await press(pilot, "e")
            self.assertNotIn(" new ", watch.text)
            # Older than the one before, yet nobody saw it so far
            await watch.show(pilot, look([task()], agents=[agent("old", description="Old work"),
                                                           agent("new", started=ago(HOUR), description="New work")]))
            self.assertRegex(watch.text, r"Events ═+ 1 new   e shows fewer ═╗")
            self.assertRegex(watch.text, r"║ \* +\S+ +\[Login\] agent started: New work")
            self.assertNotRegex(watch.text, r"║ \* .*Old work")
            await press(pilot, "j")
            self.assertNotIn("1 new", watch.text)
            self.assertNotRegex(watch.text, r"║ \* ")

    async def test_events_without_room_are_counted_and_stay_new_whatever_is_pressed(self):
        tasks = [task(f"feat/t{n}", f"Task {n}") for n in range(12)]
        late = agent("late", "feat/t3", AgentState.STOPPED, ago(MINUTE), description="Late work")
        for size in ((80, 21), (60, 14)):
            watch = Watch(look(tasks))
            async with watch.app.run_test(size=size) as pilot:
                await pilot.pause()
                self.assertNotIn("new", watch.text)
                await watch.show(pilot, look(tasks, agents=[late]))
                self.assertNotIn("Events", watch.text)
                self.assertIn("1 new", watch.lines[0])
                await press(pilot, "j", "d", "enter", "escape")
                self.assertIn("1 new", watch.lines[0])
                await pilot.click(offset=(20, 10))
                await pilot.pause()
                self.assertIn("1 new", watch.lines[0])
                await pilot.resize_terminal(100, 40)
                await pilot.pause()
                await pilot.pause()
                self.assertRegex(watch.text, r"Events ═+ 1 new   e shows all ═╗")
                self.assertNotIn("new", watch.lines[0])
                await press(pilot, "enter", "escape")
                self.assertNotIn("1 new", watch.text)

    async def test_a_tasks_own_page_shows_its_events_and_so_makes_only_those_old(self):
        tasks = [task(f"feat/t{n}", f"Task {n}") for n in range(18)]
        watch = Watch(look(tasks))
        async with watch.app.run_test(size=(80, 26)) as pilot:
            await pilot.pause()
            await watch.show(pilot, look(tasks, agents=[
                agent("a", "feat/t0", AgentState.STOPPED), agent("b", "feat/t1", AgentState.STOPPED)]))
            self.assertIn("2 new", watch.lines[0])
            await press(pilot, "home", "enter")
            self.assertRegex(watch.text, r"\* +\S+ +agent stopped")
            await press(pilot, "escape")
            self.assertIn("1 new", watch.lines[0])

    async def test_a_wide_window_shows_the_events_beside_the_tasks_with_room_to_read_them(self):
        what = "The new login page"
        given = dict(tasks=[task()], agents=[agent(description=what)])
        for width in (140, 150, 172, 173, 200, 320):
            lines = await self.seen((width, 20), ["e"], **given)
            top = next(line for line in lines if "╔═ Combat log   Events " in line)
            events = top[top.index("╔═ Combat log   Events "):].rstrip()
            self.assertGreaterEqual(len(events), 72)
            self.assertEqual(not top.startswith("╔═ Combat log   Events "), width >= 173, width)
            self.assertRegex("\n".join(lines), rf"║ +\S+ +\[Login\] agent started: {what} +║")


class SizeTest(PageTest):
    async def test_ten_tasks_fit(self):
        """AC5"""
        for size in ((100, 30), (80, 24)):
            with self.subTest(size):
                lines = await self.seen(size, **ten_tasks())
                self.assertSound(lines, size)
                text = "\n".join(lines)
                for shown in ("! 1 needs you", APPROVE, "[文章 schema]  checking for 3m", "In progress 9",
                              "Done 5", "q quit", *(title[:6] for title in TITLES)):
                    self.assertIn(shown, text)
                self.assertTrue(any(line.startswith("║ >") for line in lines))

    async def test_columns_line_up_whatever_the_titles_are_written_in(self):
        """AC5"""
        lines = await self.seen(**ten_tasks())
        starts = {cell_len(line[:line.index("implementer")]) for line in lines
                  if "implementer" in line and line[6:12].strip() in ("coding", "failed", "queued", "checki")}
        self.assertEqual(len(starts), 1, lines)

    async def test_every_size_keeps_what_matters(self):
        """AC5"""
        busy = ten_tasks()
        for width in (60, 79, 99, 149, 150, 320):
            for height in (14, 15, 16, 20, 24, 70):
                for keys in ((), ("d",)):
                    with self.subTest(width=width, height=height, keys=keys):
                        lines = await self.seen((width, height), keys, **busy)
                        self.assertEqual({cell_len(line) for line in lines}, {width})
                        self.assertEqual(len(lines), height)
                        text = "\n".join(lines)
                        for shown in ("-> main", "! 1 needs you", APPROVE, "schema]  checking for", "q quit"):
                            self.assertIn(shown, text)
                        self.assertTrue(any(line.startswith("║ >") for line in lines))

    async def test_the_keys_stay_on_the_last_line_whatever_else_there_is_to_say(self):
        """AC5"""
        busy = {**ten_tasks(), "unread": ["feat/x"], "problem": "can't read it"}
        names = (BASE, "next", "live", "old")
        said = dict(trouble="can't read origin", local_trouble="odd", missing=("typo",))
        watch = Watch(look())
        for count in range(1, 5):
            busy["bases"] = [base(*(busy["bases"][0].merges if n == 0 else ()), name=name)
                             for n, name in enumerate(names[:count])]
            for height in range(14, 26):
                for more in ({}, dict(trouble="can't read origin"), said):
                    for all_done in (False, True):
                        with self.subTest(bases=count, height=height, more=more, all_done=all_done):
                            watch.app.shown, watch.app.choice = look(**busy, **more), Choice(all_done=all_done)
                            lines = ["".join(text for text, _ in line) for line in watch.app.lines(60, height, NOW)]
                            self.assertSound(lines, (60, height))
                            self.assertIn("q quit", lines[-1])
                            text = "\n".join(lines)
                            self.assertRegex(text, f"{APPROVE} +║")
                            self.assertTrue(any(line.startswith("║ >") for line in lines))

    async def test_a_window_that_is_too_small_says_which_size_it_takes(self):
        for size in ((59, 30), (100, 13), (30, 5), (1, 1)):
            lines = await self.seen(size, **ten_tasks())
            self.assertEqual(({cell_len(line) for line in lines}, len(lines)), ({size[0]}, size[1]))
        self.assertIn("60x14 or more", " ".join(await self.seen((59, 30), **ten_tasks())))

    async def test_resizing_draws_for_the_new_size(self):
        watch = Watch(look(**ten_tasks()))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            self.assertSound(watch.lines, (80, 24))


class KeysTest(PageTest):
    async def test_arrows_and_j_and_k_move_the_selection(self):
        tasks = [task("feat/a", "Alpha"), task("feat/b", "Beta"), task("feat/c", "Gamma")]
        watch = Watch(look(tasks, bases=[base(merge())]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            for key, title in (("down", "Beta"), ("j", "Gamma"), ("k", "Beta"), ("up", "Alpha"), ("up", "Alpha"),
                               ("pagedown", "Search"), ("down", "Search")):
                await press(pilot, key)
                self.assertEqual(len(watch.selected), 1)
                self.assertIn(title, watch.selected[0])

    async def test_the_list_scrolls_to_what_is_selected(self):
        watch = Watch(look([task(f"feat/t{n:02}", f"Task {n:02}") for n in range(30)]))
        async with watch.app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await press(pilot, *["j"] * 29)
            self.assertIn("Task 29", watch.selected[0])
            self.assertIn("above", watch.text)
            await press(pilot, *["k"] * 29)
            self.assertIn("Task 00", watch.selected[0])

    async def test_new_data_moves_neither_the_selection_nor_the_list(self):
        tasks = [task(f"feat/t{n:02}", f"Task {n:02}") for n in range(30)]
        watch = Watch(look(tasks))
        async with watch.app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await press(pilot, *["j"] * 25, *["k"] * 3)
            before = watch.lines.index(watch.selected[0])
            await watch.show(pilot, look(tasks[1:] + [task("feat/x", "Broken")], [ended(2, "check failed", "feat/x")]))
            self.assertIn("Task 22", watch.selected[0])
            self.assertEqual(watch.lines.index(watch.selected[0]), before)

    async def test_the_selection_follows_a_task_that_merges(self):
        """AC8"""
        old = merge("feat/login", "m0", ago(HOUR), "Login before")
        watch = Watch(look([task("feat/a", "Alpha"), task()], bases=[base(old)]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await press(pilot, "j")
            self.assertRegex(watch.selected[0], r"idle +\[Login\]")
            await watch.show(pilot, look([task("feat/a", "Alpha")],
                                         bases=[base(merge("feat/login", "m1", ago(MINUTE), "Login"), old)]))
            self.assertRegex(watch.selected[0], r"> \[Login\]  .*~1m ago")
            await press(pilot, "enter")
            self.assertIn("Merged into plyline/beta", watch.text)

    async def test_the_selection_goes_to_the_row_next_to_one_that_is_gone(self):
        tasks = [task(f"feat/t{n}", f"Task {n}") for n in range(5)]
        for gone, then in (((2,), "Task 3"), ((2, 3), "Task 1"), ((4,), "Task 3"), ((0,), "Task 1")):
            watch = Watch(look(tasks, bases=[base(merge())]))
            async with watch.app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await press(pilot, *["j"] * gone[0])
                self.assertIn(f"Task {gone[0]}", watch.selected[0])
                await watch.show(pilot, look([one for n, one in enumerate(tasks) if n not in gone],
                                             bases=[base(merge())]))
                self.assertIn(then, watch.selected[0])

    async def test_q_and_ctrl_c_leave(self):
        for key in ("q", "ctrl+c"):
            watch = Watch(look())
            async with watch.app.run_test() as pilot:
                await press(pilot, key)
                self.assertFalse(watch.app.is_running)
            self.assertTrue(watch.feed.stopped)

    async def test_the_wheel_moves_the_way_it_turns(self):
        watch = Watch(look([task("feat/a", "Alpha"), task("feat/b", "Beta"), task("feat/c", "Gamma")]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            for event, title in ((MouseScrollDown, "Beta"), (MouseScrollDown, "Gamma"), (MouseScrollUp, "Beta")):
                watch.app.canvas.post_message(event(
                    watch.app.canvas, 5, 5, 0, 1, 0, shift=False, meta=False, ctrl=False))
                await pilot.pause()
                self.assertIn(title, watch.selected[0])

    async def test_what_changes_reaches_the_terminal(self):
        """The other tests read what the app would draw; this one what Textual was told to draw again"""
        watch = Watch(look([task()]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertIn("Login", watch.app.export_screenshot())
            await watch.show(pilot, look([task("feat/cart", "Checkout")]))
            drawn = watch.app.export_screenshot()
            self.assertIn("Checkout", drawn)
            self.assertNotIn("Login", drawn)

    async def test_a_click_selects_and_another_opens(self):
        watch = Watch(look([task("feat/a", "Alpha"), task("feat/b", "Beta")]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            y = next(n for n, line in enumerate(watch.lines) if "Beta" in line)
            await pilot.click(offset=(20, y))
            await pilot.pause()
            self.assertIn("Beta", watch.selected[0])
            await pilot.click(offset=(20, y))
            await pilot.pause()
            self.assertIn("Esc back", watch.lines[-1])


class NothingYetTest(PageTest):
    async def test_an_empty_repo_says_how_to_begin(self):
        lines = await self.seen()
        self.assertSound(lines, (100, 30))
        self.assertNotIn("needs you", "\n".join(lines))
        for says in ("No tasks in progress", "plyline start", "nothing to deliver to main",
                     "Nothing happened yet"):
            self.assertIn(says, "\n".join(lines))

    async def test_the_first_read_shows_that_it_goes_on(self):
        watch = Watch(look(board=None, read_at=None, target=None))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertIn("Reading the tasks from origin", watch.text)
            watch.now += 12
            watch.app.draw()
            self.assertIn("12s so far", watch.text)
            await watch.show(pilot, look([task()]))
            self.assertIn("Login", watch.text)

    async def test_a_remote_that_never_answered_shows_why_and_what_to_check(self):
        """AC10"""
        watch = Watch(look(board=None, read_at=None, target=None, trouble="can't read origin: Connection refused"))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            for says in ("No tasks to show yet", "can't read origin: Connection refused", "git ls-remote origin",
                         "Trying again every 10s", "q quit"):
                self.assertIn(says, watch.text)


class TroubleTest(PageTest):
    async def test_a_remote_that_fails_leaves_the_data_and_says_how_old_it_is(self):
        """AC10"""
        watch = Watch(look([task()]))
        for size in ((100, 30), (80, 16)):
            async with watch.app.run_test(size=size) as pilot:
                watch.now = NOW
                await watch.show(pilot, look([task()]))
                watch.now += 4 * MINUTE
                await watch.show(pilot, look([task()], trouble="can't read origin: Connection refused"))
                self.assertIn("updated 4m ago", watch.lines[0])
                self.assertIn("No update for 4m", watch.text)
                self.assertIn("an't read origin: Connection refused", watch.text)
                self.assertIn("Login", watch.selected[0])
                await watch.show(pilot, look([task()], now=watch.now))
                self.assertNotIn("Connection refused", watch.text)
                self.assertIn("updated 0s ago", watch.lines[0])
            watch = Watch(look([task()]))

    async def test_a_failure_on_this_machine_is_one_line_too(self):
        """AC10"""
        text = "\n".join(await self.seen(tasks=[task()], local_trouble="RuntimeError: odd"))
        self.assertIn("Can't put this machine's side together: RuntimeError: odd", text)


class TerminalTest(PageTest):
    async def test_a_terminal_without_utf_8_gets_ascii_in_the_same_columns(self):
        watch = Watch(look(**ten_tasks()), encoding="ascii")
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertTrue(watch.text.isascii())
            self.assertEqual({len(line) for line in watch.lines}, {100})
            self.assertTrue(watch.lines[1].startswith("+= Quest log   In progress 9   ! 1 needs you ==="))

    async def test_without_colors_the_text_says_the_same(self):
        with_colors = await self.seen(**ten_tasks())
        # Without colors nothing moves, so there is nothing to turn off
        with_colors[-1] = with_colors[-1].replace("m motion   ", "").ljust(100)
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            # The steps then take other signs, as one sign in three colors would say nothing
            without = [line.replace("◆", "■").replace("·", "■") for line in await self.seen(**ten_tasks())]
            self.assertEqual(without, with_colors)
        text = "\n".join(with_colors)
        for says in (">!  approval", "failed", "checking", "queued", "coding", "needs you"):
            self.assertIn(says, text)


if __name__ == "__main__":
    unittest.main()
