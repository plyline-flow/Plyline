"""The page about one task or agent"""
import re
import unittest

from scene import (BASE, HOUR, MINUTE, AgentState, Watch, ago, agent, base, ended, held, look, merge, press, task)
from rich.cells import cell_len
from test_resizing import SIZES

LOG = "/home/dev/shop/.git/plyline/logs/feat-login-check1.log"


class DetailTest(unittest.IsolatedAsyncioTestCase):
    async def opened(self, *keys, size=(100, 30), first=None, **given):
        watch = Watch(first or look(**given))
        async with watch.app.run_test(size=size) as pilot:
            await pilot.pause()
            await press(pilot, "enter", *keys)
            return watch.lines

    async def test_it_shows_the_flow_the_facts_the_agents_and_the_events(self):
        lines = await self.opened(tasks=[task(title="登入", status="trying the new form")], agents=[
            agent(), agent("r", description="Review 登入", kind="senior", model="model-b", started=ago(2 * MINUTE))])
        text = "\n".join(lines)
        self.assertRegex(lines[2], r"\[登入\] +review ")
        self.assertRegex(text, r"│ code   │ -> │ review │ -> │ lock +│ -> │ check +│ -> │ plyline/beta │")
        self.assertRegex(text, r"│ active │    │ active │    │ pending │")
        for says in ("Branch    feat/login", f"Base      {BASE}", "Status    trying the new form", "Commit    aaa",
                     "Agents 2", "agent started: Review 登入"):
            self.assertIn(says, text)
        self.assertRegex(text, r"senior +Review 登入 +model-b +running +2m")
        self.assertRegex(text, r"implementer +Build the login page +model-a +running +30m")
        self.assertIn("Edit: login.py; 5s ago", text)

    async def test_its_headings_have_the_double_line_of_the_main_page_and_nothing_stands_beside_the_text(self):
        """AC49: whoever copies a path takes no frame along"""
        for size in SIZES:
            with self.subTest(size=size):
                lines = await self.opened(size=(size[0], 60), tasks=[task()], agents=[agent()])
                lines = [line.rstrip() for line in lines]
                self.assertRegex("\n".join(lines), r"(?m)^ ═ Agents 1 ═+ worked ═$")
                self.assertRegex("\n".join(lines), r"(?m)^ ═ Events ═+$")
                self.assertEqual({cell_len(line) for line in lines if line.startswith(" ═")}, {size[0] - 1})
                self.assertFalse([line for line in lines if re.search("[║╔╗╚╝]", line)])
                # The boxes of the steps tell as much
                self.assertNotIn("■", "\n".join(lines))

    async def test_a_failed_check_shows_the_reason_and_the_whole_path_of_the_log(self):
        """AC3"""
        long = LOG.replace("shop", "a-shop-with-a-rather-long-name/and-folders/below-it")
        for size, log in (((100, 30), LOG), ((60, 30), long)):
            lines = await self.opened(size=size, tasks=[task()], waits=[ended(2, "check failed: make test", log=log)])
            text = "\n".join(lines)
            self.assertRegex(text, r"Reason +check failed: make test")
            self.assertIn(log, "".join(line.strip() for line in lines).replace("Log       ", ""))
            self.assertIn("failed", text)

    async def test_steps_nobody_saw_skipped_or_cannot_tell_differ_in_words(self):
        text = "\n".join(await self.opened(bases=[base(merge(unchecked=True))]))
        self.assertIn("not seen", text)
        self.assertIn("skipped", text)
        self.assertIn("without a check", text)
        self.assertRegex(text, r"Merged +~13m ago, ~\d\d")
        text = "\n".join(await self.opened(tasks=[task()], problem="can't read"))
        self.assertIn("unknown", text)

    async def test_it_scrolls_and_escape_goes_back_to_the_same_row(self):
        agents = [agent(f"a{n}", description=f"Job {n:02}", started=ago(n * MINUTE)) for n in range(1, 30)]
        watch = Watch(look([task("feat/a", "Alpha"), task()], agents=agents))
        async with watch.app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            self.assertIn("Login", watch.selected[0])
            await press(pilot, "enter")
            self.assertIn("below", watch.lines[-1])
            self.assertNotIn("Job 29", watch.text)
            await press(pilot, *["pagedown"] * 5)
            self.assertIn("Job 29", watch.text)
            at = watch.lines[3]
            await watch.show(pilot, look([task("feat/a", "Alpha"), task()], agents=agents))
            self.assertEqual(watch.lines[3], at)
            await press(pilot, *["k"] * 99)
            self.assertIn("Login", watch.lines[2])
            await press(pilot, "escape")
            self.assertIn("Login", watch.selected[0])

    async def test_an_agent_without_a_task_opens_too(self):
        """AC6"""
        text = "\n".join(await self.opened(agents=[agent("x", None, description="Look into the CI", kind="searcher")]))
        for says in ("Look into the CI", "belongs to no task", "searcher", "Branch    not known", "Edit: login.py",
                     "agent started: Look into the CI"):
            self.assertIn(says, text)

    async def test_it_follows_the_task_when_that_merges(self):
        """AC8"""
        watch = Watch(look([task()], locks=[held()]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await press(pilot, "enter")
            await watch.show(pilot, look(bases=[base(merge("feat/login", title="Login"))]))
            self.assertIn("Merged into plyline/beta", watch.text)
            await press(pilot, "escape")
            self.assertIn("Login", watch.selected[0])

    async def test_a_task_that_goes_away_is_said(self):
        watch = Watch(look([task()]))
        async with watch.app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await press(pilot, "enter")
            await watch.show(pilot, look())
            self.assertIn("This isn't listed any more", watch.text)
            await press(pilot, "escape")
            self.assertIn("No tasks in progress", watch.text)

    async def test_every_size_keeps_its_width(self):
        """AC5"""
        given = dict(tasks=[task(title="全文搜尋與站內信" * 9, status="進度" * 90)], agents=[
            agent(description="說明" * 60, action="指令" * 30, kind="a-kind-with-a-long-name", state=state, name=str(n))
            for n, state in enumerate(AgentState)], waits=[ended(2, "原因" * 90, log="/路徑" * 60)])
        for size in ((60, 14), (80, 24), (100, 30), (250, 60)):
            lines = await self.opened(size=size, **given)
            self.assertEqual(({cell_len(line) for line in lines}, len(lines)), ({size[0]}, size[1]))

    async def test_a_stalled_task_says_what_was_heard_last(self):
        """AC3"""
        text = "\n".join(await self.opened(tasks=[task(changed=ago(3 * HOUR), status="waiting for the test account")]))
        self.assertIn("no activity for 3h00m: waiting for the test account", text)


if __name__ == "__main__":
    unittest.main()
