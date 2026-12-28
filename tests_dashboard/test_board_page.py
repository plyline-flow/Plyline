"""The main page: what a person sees and what the keys do"""
import os
import unittest
from unittest import mock

from scene import (APPROVE, BASE, HOUR, MINUTE, NOW, AgentState, Delivery, Watch, ago, agent, base, checking, ended,
                   held, look, merge, press, task, waiting)
from rich.cells import cell_len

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
        width = min(size[0], next((cell_len(line) for line in lines if line.startswith("╭")), size[0]))
        for line in lines:
            self.assertEqual(cell_len(line), size[0], line)
            if line.startswith("│"):
                self.assertEqual((line.rstrip()[-1], cell_len(line.rstrip())), ("│", width), line)
        self.assertEqual(sum(line.count("╭") for line in lines), sum(line.count("╯") for line in lines))


class NeedsYouTest(PageTest):
    async def test_a_task_that_waits_for_an_approval_shows_what_and_what_to_do(self):
        """AC4"""
        watch = Watch(look([task()], [ended(10, LOST)]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertIn("Needs you 1", watch.lines[1])
            self.assertIn("Login  removes more tests than it adds; waited 5m", watch.lines[2])
            self.assertIn(APPROVE, watch.lines[3])
            await watch.show(pilot, look([task()], [checking()], locks=[held()]))
            self.assertIn("Nothing needs you", watch.lines[1])
            self.assertNotIn(APPROVE, watch.text)

    async def test_nothing_to_do_takes_one_line(self):
        lines = await self.seen(tasks=[task()])
        self.assertIn("Nothing needs you", lines[1])
        self.assertTrue(lines[2].startswith("╭─ Merge lock"))

    async def test_merged_tasks_that_can_be_delivered_ask_for_a_look(self):
        """AC4"""
        for size in ((100, 30), (80, 24)):
            text = "\n".join(await self.seen(size, bases=[base(merge(), merge("docs/a", "m2", unchecked=True))]))
            self.assertIn("plyline/beta is ready for you", text)
            whole = " ".join(text.replace("│", " ").split())
            self.assertIn("1 of them without a check", whole)
            self.assertIn("ask your agent in the conversation to deliver plyline/beta to main", whole)

    async def test_more_than_fit_are_counted(self):
        tasks = [task(f"feat/t{n}", f"Task {n}", status="waiting: approval") for n in range(12)]
        lines = await self.seen((80, 24), tasks=tasks)
        self.assertSound(lines, (80, 24))
        text = "\n".join(lines)
        self.assertIn("Needs you 12", text)
        self.assertRegex(text, r"\+\d+ more ─╯")
        self.assertIn(APPROVE, text)
        self.assertIn("Merge lock", text)
        self.assertTrue(any(line.startswith("│ >") for line in lines))


class LockTest(PageTest):
    async def test_the_lock_shows_who_has_it_for_how_long_and_who_waits(self):
        """AC2"""
        text = "\n".join(await self.seen(tasks=[task(), task("feat/cart", "購物車")], waits=[checking(), waiting()],
                                         locks=[held()]))
        self.assertRegex(text, r"plyline/beta  Login  checking for 3m   1 waiting: 購物車")
        self.assertRegex(text, r"checking +Login")
        self.assertRegex(text, r"queued +購物車")

    async def test_each_base_has_a_line(self):
        lines = await self.seen(bases=[base(), base(name="next")], tasks=[task()], locks=[held()])
        self.assertTrue(any("plyline/beta  Login" in line for line in lines))
        self.assertTrue(any(line.startswith("│ next ") and "free" in line for line in lines))

    async def test_a_holder_that_may_be_gone_or_cannot_be_read_is_explained(self):
        text = "\n".join(await self.seen(tasks=[task()], locks=[held(renewed=ago(HOUR))]))
        self.assertIn("may be gone: it stopped renewing the lock", text)
        text = "\n".join(await self.seen(locks=[held(None, None, None)]))
        self.assertIn("taken, but can't read by whom", text)


class TasksTest(PageTest):
    async def test_a_row_names_the_stage_the_title_the_agent_the_action_and_the_time(self):
        lines = await self.seen(tasks=[task()], agents=[agent()])
        row = next(line for line in lines if line.startswith("│ >"))
        self.assertRegex(row, r"coding +Login +implementer +Edit: login\.py +30m │")

    async def test_a_task_without_a_title_goes_by_its_branch(self):
        lines = await self.seen(tasks=[task(title="")])
        self.assertRegex(next(line for line in lines if line.startswith("│ >")), r"idle +feat/login")

    async def test_failed_and_stalled_tasks_come_first_with_the_reason(self):
        """AC3"""
        tasks = [task("feat/a", "Fine"), task("feat/b", "Broken"), task("feat/c", "Stuck", changed=ago(3 * HOUR))]
        lines = await self.seen(tasks=tasks, agents=[agent("a", "feat/a")],
                                waits=[ended(2, "check failed: make test", "feat/b")])
        rows = [line for line in lines
                if line.startswith("│ ") and line[4:12].strip() in ("failed", "stalled", "coding")]
        self.assertEqual([row[4:12].strip() for row in rows], ["failed", "stalled", "coding"])
        self.assertIn("check failed: make test; 5m ago", rows[0])
        self.assertIn("no activity for 3h00m", rows[1])

    async def test_failed_and_stalled_are_red_and_an_approval_is_yellow(self):
        """AC3"""
        watch = Watch(look([task("feat/b", "Broken"), task("feat/c", "Stuck", changed=ago(3 * HOUR)),
                            task("feat/d", "Ask")],
                           [ended(2, "check failed", "feat/b"), ended(10, "feat/d loses tests", "feat/d")]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            colors = {}
            for y in range(30):
                for segment in watch.app.canvas.render_line(y):
                    colors.setdefault(segment.text.strip(), segment.style.color.name)
        self.assertEqual((colors["failed"], colors["stalled"], colors["approval"]), ("#ff7a62", "#ff7a62", "#ffd84a"))

    async def test_the_selected_rows_branch_and_whole_note_stand_below_the_list(self):
        reason = "check failed: make a rather long target that the row has to cut"
        lines = await self.seen(tasks=[task()], waits=[ended(2, reason)])
        self.assertFalse(any(line.startswith("│ >") and reason in line for line in lines))
        self.assertTrue(any(line.startswith(f"│ feat/login  {reason}; 5m ago") for line in lines))

    async def test_agents_without_a_task_stand_apart(self):
        """AC6"""
        other = agent("x", None, description="Look into the CI", kind="searcher")
        lines = await self.seen(tasks=[task()], agents=[other])
        at = next(n for n, line in enumerate(lines) if line.startswith("│ Other agents"))
        self.assertRegex(lines[at + 1], r"running +Look into the CI +searcher")

    async def test_an_agent_of_a_session_that_ended_is_not_shown_as_running(self):
        """AC1"""
        lines = await self.seen(tasks=[task()], agents=[agent("x", None, AgentState.SESSION_GONE)])
        row = next(line for line in lines if "Build the login page" in line)
        self.assertIn("cut off", row)
        self.assertIn("0 agents running", lines[0])

    async def test_a_task_that_cannot_be_read_yet_is_named(self):
        self.assertIn("Can't read this task yet: feat/login", "\n".join(await self.seen(unread=["feat/login"])))

    async def test_agents_that_cannot_be_read_are_not_shown_as_none(self):
        """AC10"""
        lines = await self.seen(tasks=[task()], problem="can't read /home/dev/.claude: Permission denied")
        self.assertRegex(next(line for line in lines if line.startswith("│ >")), r"Login +can't read")
        self.assertIn("Agents don't show: can't read /home/dev/.claude: Permission denied", "\n".join(lines))
        self.assertIn("2 agent records couldn't be read", "\n".join(await self.seen(tasks=[task()], skipped=2)))

    async def test_text_that_looks_like_markup_shows_as_it_is(self):
        title = "[red]hi[/red] [link=x]a"
        lines = await self.seen(tasks=[task(title=title)], agents=[agent(action="Bash: [bold]ls[/] [@click=quit]")])
        row = next(line for line in lines if line.startswith("│ >"))
        self.assertIn("[red]hi[/red] [lin...", row)
        self.assertIn("Bash: [bold]ls[/] [@click=quit]", row)


class DoneTest(PageTest):
    async def test_the_newest_three_show_and_d_shows_the_rest(self):
        done = [merge(f"feat/d{n}", f"m{n}", ago((n + 1) * MINUTE), f"Done task {n}") for n in range(5)]

        def listed(lines):
            return [n for n in range(5) if any(line[4:].startswith(f"Done task {n} ") for line in lines)]

        lines = await self.seen(tasks=[task()], bases=[base(*done)])
        self.assertEqual(listed(lines), [0, 1, 2])
        self.assertTrue(any("+2 more" in line for line in lines))
        lines = await self.seen(keys=["d"], tasks=[task()], bases=[base(*done)])
        self.assertEqual(listed(lines), [0, 1, 2, 3, 4])
        lines = await self.seen(keys=["d", "d"], tasks=[task()], bases=[base(*done)])
        self.assertTrue(any("+2 more" in line for line in lines))

    async def test_times_that_git_does_not_know_exactly_are_marked_and_so_is_a_missing_check(self):
        """AC8"""
        text = "\n".join(await self.seen(bases=[base(merge(unchecked=True))], agents=[
            agent(branch="feat/search", state=AgentState.FINISHED, started=ago(53 * MINUTE), active=ago(14 * MINUTE))]))
        self.assertRegex(text, r"Search +feat/search +no check +took ~40m +~13m ago")
        self.assertRegex(text, r"Done 1 ─+ not in main yet")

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

    async def test_a_base_nobody_has_is_said(self):
        watch = Watch(look(bases=[], missing=("typo",)))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertIn("typo doesn't exist on origin", watch.text)


class EventsTest(PageTest):
    async def test_events_since_the_last_key_are_marked_until_the_next(self):
        watch = Watch(look([task()], agents=[agent("old", description="Old work")]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertNotIn(" new ", watch.text)
            # Older than the one before, yet nobody saw it so far
            await watch.show(pilot, look([task()], agents=[agent("old", description="Old work"),
                                                           agent("new", started=ago(HOUR), description="New work")]))
            self.assertRegex(watch.text, r"Events ─+ 1 new ─╮")
            self.assertRegex(watch.text, r"│ \* +\S+ +Login +agent started: New work")
            self.assertNotRegex(watch.text, r"│ \* .*Old work")
            await press(pilot, "j")
            self.assertNotIn("1 new", watch.text)
            self.assertNotRegex(watch.text, r"│ \* ")


class SizeTest(PageTest):
    async def test_ten_tasks_fit(self):
        """AC5"""
        for size in ((100, 30), (80, 24)):
            with self.subTest(size):
                lines = await self.seen(size, **ten_tasks())
                self.assertSound(lines, size)
                text = "\n".join(lines)
                for shown in ("Needs you 1", APPROVE, "Merge lock", "文章 schema  checking for 3m", "In progress 10",
                              "Done 5", "q quit", *(title[:6] for title in TITLES)):
                    self.assertIn(shown, text)
                self.assertTrue(any(line.startswith("│ >") for line in lines))

    async def test_columns_line_up_whatever_the_titles_are_written_in(self):
        """AC5"""
        lines = await self.seen(**ten_tasks())
        starts = {cell_len(line[:line.index("implementer")]) for line in lines
                  if "implementer" in line and line[4:10].strip() in ("coding", "failed", "queued", "checki")}
        self.assertEqual(len(starts), 1, lines)

    async def test_every_size_keeps_what_matters(self):
        """AC5"""
        busy = ten_tasks()
        for width in (60, 79, 99, 149, 150, 320):
            for height in (14, 15, 20, 24, 70):
                for keys in ((), ("d",)):
                    with self.subTest(width=width, height=height, keys=keys):
                        lines = await self.seen((width, height), keys, **busy)
                        self.assertEqual({cell_len(line) for line in lines}, {width})
                        self.assertEqual(len(lines), height)
                        text = "\n".join(lines)
                        for shown in ("-> main", "Needs you 1", APPROVE, "Merge lock", "文章 schema", "q quit"):
                            self.assertIn(shown, text)
                        self.assertTrue(any(line.startswith("│ >") for line in lines))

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
            self.assertRegex(watch.selected[0], "idle +Login")
            await watch.show(pilot, look([task("feat/a", "Alpha")],
                                         bases=[base(merge("feat/login", "m1", ago(MINUTE), "Login"), old)]))
            self.assertRegex(watch.selected[0], r"> Login  .*~1m ago")
            await press(pilot, "enter")
            self.assertIn("Merged into plyline/beta", watch.text)

    async def test_q_leaves(self):
        watch = Watch(look())
        async with watch.app.run_test() as pilot:
            await press(pilot, "q")
            self.assertFalse(watch.app.is_running)
        self.assertTrue(watch.feed.stopped)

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
        for says in ("Nothing needs you", "No tasks in progress", "plyline start", "nothing to deliver to main",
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
            self.assertTrue(watch.lines[1].startswith("+- Needs you 1 ---"))

    async def test_without_colors_the_text_says_the_same(self):
        with_colors = await self.seen(**ten_tasks())
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertEqual(await self.seen(**ten_tasks()), with_colors)
        text = "\n".join(with_colors)
        for says in ("> approval", "failed", "checking", "queued", "coding", "Needs you"):
            self.assertIn(says, text)


if __name__ == "__main__":
    unittest.main()
