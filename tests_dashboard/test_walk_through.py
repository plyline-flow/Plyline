"""The dashboard over a real repo, real waits and files laid out like Claude Code's, from the first task to the
delivery, as a person sees it"""
import re
import subprocess
import unittest
from pathlib import Path

from scene import screen_lines
from support import BASE, PYTHON, git, write
from walking import WalkCase

from plyline.dashboard.feed import LOCAL_EVERY
from plyline.dashboard.screen import LOOK_EVERY

# Runs until the test says how it ends
GATE = '''import os, sys, time
folder = sys.argv[1]
until = time.monotonic() + 120
while time.monotonic() < until and not os.path.exists(os.path.join(folder, "go")):
    time.sleep(0.05)
print("all good")
'''


class WalkTest(WalkCase):
    async def test_an_agent_shows_from_its_start_to_its_end(self):
        """AC1"""
        worktree = self.start("feat/cart", {"cart.py": "a = 1\n"}, title="購物車")
        app = self.open()
        async with app.run_test(size=(100, 30)) as pilot:
            await self.sees(pilot, r"idle +\[購物車\]", "0 agents running")
            self.agent("a1", worktree, "Build the cart")
            # On Windows nobody can tell whether it runs, which the question mark says
            await self.sees(pilot, r"coding +\[購物車\] +implementer\??  +1m ║\n║ +■ ■ ■ ■ ■  Edit: cart\.py",
                            "1 agent running")
            self.agent("a1", worktree, "Build the cart", finished=True)
            await self.sees(pilot, r"idle +\[購物車\] +implementer ", "0 agents running")
            await pilot.press("e")
            await self.sees(pilot, "agent finished: Build the cart")
        self.assertLess(LOCAL_EVERY + LOOK_EVERY, 5)

    async def test_an_agent_that_is_stopped_and_woken_up(self):
        """AC1"""
        worktree = self.start("feat/cart", {"cart.py": "a = 1\n"}, title="Cart")
        stopped = "[Request interrupted by user for tool use]"
        app = self.open()
        async with app.run_test(size=(100, 30)) as pilot:
            self.agent("a1", worktree, "Build the cart")
            await self.sees(pilot, r"coding +\[Cart\] +implementer", "1 agent running")
            self.agent("a1", worktree, "Build the cart", then=[stopped])
            await self.sees(pilot, r"idle +\[Cart\] +implementer ", "0 agents running", "agent stopped: Build the cart")
            self.agent("a1", worktree, "Build the cart", then=[stopped, "Go on"])
            await self.sees(pilot, r"coding +\[Cart\] +implementer", "1 agent running")

    async def test_two_waits_from_the_lock_to_the_delivery(self):
        """AC2, AC4 and AC8"""
        gate = self.tmp / "gate.py"
        gate.write_text(GATE)
        self.configure(self.main, {"plyline.check": f'"{Path(PYTHON).as_posix()}" "{gate.as_posix()}"'
                                                    f' "{self.tmp.as_posix()}"'})
        trees = {"First": self.start("feat/first", {"first.txt": "1\n"}, title="First"),
                 "Second": self.start("feat/second", {"second.txt": "2\n"}, title="Second")}
        app = self.open()
        async with app.run_test(size=(100, 30)) as pilot:
            waits = [self.wait_for(tree) for tree in trees.values()]
            text = await self.sees(pilot, r"║   \[(First|Second)\]  checking for \S+   then \[(First|Second)\]",
                                   r"checking +\[(First|Second)\]", r"queued +\[(First|Second)\]")
            holder = next(line for line in text.splitlines() if re.match(r"║   \[.*checking for", line)).split()[1]
            listed = self.plyline(self.main, "list").out
            entry = next(line for line in listed.splitlines() if "[merging]" in line)
            self.assertIn(f"feat/{holder.strip('[]').lower()}", entry)

            (self.tmp / "go").write_text("")
            for wait in waits:
                self.assertEqual(await self.ends(wait), 0)
            await self.sees(pilot, "Done 2 .* not in main yet", "\\? QUEST COMPLETE  2 tasks merged",
                            "No tasks in progress", r"\[First\] merged", r"\[Second\] merged")
            self.assertNotIn("checking for", "\n".join(screen_lines(app)))

        reopened = self.open()
        async with reopened.run_test(size=(100, 30)) as pilot:
            await self.sees(pilot, "Done 2 ", r"[> ] \[First\] +feat/first", r"[> ] \[Second\] +feat/second")
            git(self.main, "fetch", "-q", "origin")
            git(self.main, "push", "-q", "origin", f"origin/{BASE}:main")
            await self.sees(pilot, "Done 0  nothing to deliver to main")
            self.assertNotIn("needs you", "\n".join(screen_lines(reopened)))

    async def test_the_last_merge_into_another_base_shows_until_it_is_delivered(self):
        git(self.main, "push", "-q", "origin", "origin/main:refs/heads/next")
        trees = [self.start("feat/first", {"first.txt": "1\n"}, title="First"),
                 self.start("feat/second", {"second.txt": "2\n"}, title="Second", base="next")]
        app = self.open()
        async with app.run_test(size=(120, 30)) as pilot:
            await self.sees(pilot, r"idle +\[First\]", r"idle +\[Second\]")
            for tree in trees:
                self.assertEqual(await self.ends(self.wait_for(tree)), 0)
            await self.sees(pilot, "Done 2 ", "x2 COMBO", rf"\[First\] .*{BASE}", r"\[Second\] .*next",
                            r"\? QUEST COMPLETE  1 task merged  next", r"\[Second\] merged")
            git(self.remote, "update-ref", "refs/heads/main", "refs/heads/next")
            text = await self.sees(pilot, "Done 1 ")
            self.assertNotIn("next", text)
            self.assertIn(f"{BASE} -> main", text)

    def everything(self):
        """All the dashboard has to leave alone"""
        files = [path for path in self.claude.rglob("*") if path.is_file()]
        files += [self.main / ".git" / "config", *(self.main / ".git" / "plyline").rglob("*")]
        return {
            "refs": git(self.main, "for-each-ref"), "HEAD": git(self.main, "symbolic-ref", "HEAD"),
            "remote refs": git(self.remote, "for-each-ref"), "config": git(self.main, "config", "--list"),
            "worktrees": git(self.main, "worktree", "list", "--porcelain"), "status": git(self.main, "status", "-s"),
            "commit graphs": [path.name for path in (self.main / ".git" / "objects" / "info").glob("commit-graph*")],
            "files": {str(path): (path.read_bytes(), path.stat().st_mtime_ns) for path in files if path.is_file()},
        }

    async def test_watching_changes_nothing(self):
        """AC7"""
        worktree = self.start("feat/cart", {"FAIL": ""}, title="Cart")
        self.agent("a1", worktree, "Build the cart")
        self.assertExit(self.plyline(worktree, "wait"), 2)
        # git would forget this worktree when it cleans up, which it may do after a fetch
        gone = self.tmp / "gone"
        git(self.main, "worktree", "add", "-q", "--detach", str(gone))
        gone.rename(self.tmp / "moved")
        for key, value in (("gc.auto", "1"), ("gc.autoDetach", "false"), ("maintenance.autoDetach", "false"),
                           ("gc.worktreePruneExpire", "now"), ("fetch.writeCommitGraph", "true")):
            git(self.main, "config", key, value)
        # git guesses from how many loose objects there are in one of 256 folders whether it is time to
        loose = self.tmp / "loose"
        loose.mkdir()
        for n in range(1500):
            (loose / str(n)).write_text(str(n))
        subprocess.run(["git", "hash-object", "-w", "--stdin-paths"], cwd=self.main, check=True, text=True,
                       stdout=subprocess.DEVNULL, input="".join(f"{path.as_posix()}\n" for path in loose.iterdir()))
        other = self.clone("other")
        app = self.open()
        async with app.run_test(size=(100, 30)) as pilot:
            await self.sees(pilot, r"failed +\[Cart\]")
            # A commit this repo lacks, so that it has to fetch
            git(other, "switch", "-q", "feat/cart")
            write(other, {"b.txt": "b\n"}, "more")
            before = self.everything()
            git(other, "push", "-q", "origin", "HEAD")
            before["remote refs"] = git(self.remote, "for-each-ref")
            await self.sees(pilot, r"(coding|idle) +\[Cart\]")
            for key in ("enter", "escape", "d", "e", "j", "k", "q"):
                await pilot.press(key)
            await pilot.pause()
        self.maxDiff = None
        self.assertEqual(self.everything(), before)


if __name__ == "__main__":
    unittest.main()
