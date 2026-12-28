"""The dashboard over a real repo, real waits and files laid out like Claude Code's, from the first task to the
delivery, as a person sees it"""
import asyncio
import json
import os
import subprocess
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from scene import screen_lines
from support import BASE, PYTHON, PlylineTest, git, plyline_command, write

from plyline import settings
from plyline.dashboard.background_git import BackgroundGit
from plyline.dashboard.feed import LOCAL_EVERY, Feed
from plyline.dashboard.screen import LOOK_EVERY, Dashboard
from plyline.git import Git

PATIENCE = 90
# Runs until the test says how it ends
GATE = '''import os, sys, time
folder = sys.argv[1]
until = time.monotonic() + 120
while time.monotonic() < until and not os.path.exists(os.path.join(folder, "go")):
    time.sleep(0.05)
print("all good")
'''


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class WalkTest(unittest.IsolatedAsyncioTestCase, PlylineTest):
    def setUp(self):
        super().setUp()
        self.claude = self.tmp / "claude"
        self.agents = self.claude / "projects" / "-work" / "5e55" / "subagents"
        self.agents.mkdir(parents=True)
        (self.claude / "sessions").mkdir()
        # This process stands for the session, so that its agents count as running where that can be told
        (self.claude / "sessions" / "1.json").write_text(json.dumps(
            {"pid": os.getpid(), "sessionId": "5e55", "startedAt": int((time.time() - 3600) * 1000)}))
        patched = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.claude)})
        patched.start()
        self.addCleanup(patched.stop)

    def agent(self, name, worktree, description, finished=False, then=()):
        now = time.time()
        records = [{"type": "user", "timestamp": stamp(now - 60), "message": {"role": "user", "content": "Go"}},
                   {"type": "assistant", "timestamp": stamp(now), "cwd": str(self.main), "message": {
                       "role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "Edit", "input": {
                           "file_path": str(Path(worktree) / "cart.py")}}]}},
                   *({"type": "user", "timestamp": stamp(now), "message": {
                       "role": "user", "content": [{"type": "text", "text": text}]}} for text in then)]
        meta = {"agentType": "implementer", "description": description, "model": "model-a"}
        if finished:
            meta["finished"] = True
        (self.agents / f"agent-{name}.meta.json").write_text(json.dumps(meta), encoding="utf-8")
        (self.agents / f"agent-{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records),
                                                         encoding="utf-8")

    def open(self):
        loaded = settings.load(Git(self.main))
        return Dashboard(Feed(BackgroundGit(self.main, loaded.remote), loaded), "shop")

    async def sees(self, pilot, *patterns):
        """Waits until the screen shows them all, and returns its lines"""
        deadline = time.monotonic() + PATIENCE
        while True:
            await pilot.pause(0.05)
            text = "\n".join(screen_lines(pilot.app))
            try:
                for pattern in patterns:
                    self.assertRegex(text, pattern)
                return text
            except AssertionError:
                if time.monotonic() > deadline:
                    raise

    def wait_for(self, worktree):
        command, environ = plyline_command("wait")
        process = subprocess.Popen(command, cwd=worktree, env=environ, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    async def ends(self, process):
        return await asyncio.get_running_loop().run_in_executor(None, lambda: process.wait(PATIENCE))

    async def test_an_agent_shows_from_its_start_to_its_end(self):
        """AC1"""
        worktree = self.start("feat/cart", {"cart.py": "a = 1\n"}, title="購物車")
        app = self.open()
        async with app.run_test(size=(100, 30)) as pilot:
            await self.sees(pilot, r"idle +\[購物車\]", "0 agents running")
            self.agent("a1", worktree, "Build the cart")
            # On Windows nobody can tell whether it runs, which the question mark says
            await self.sees(pilot, r"coding +\[購物車\] +implementer\??  +1m ║\n║ +Edit: cart\.py", "1 agent running")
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
            text = await self.sees(pilot, rf"{BASE}  \[(First|Second)\]  checking for .*, then \[(First|Second)\]",
                                   r"checking +\[(First|Second)\]", r"queued +\[(First|Second)\]")
            holder = next(line for line in text.splitlines() if BASE in line and "checking for" in line).split()[2]
            listed = self.plyline(self.main, "list").out
            entry = next(line for line in listed.splitlines() if "[merging]" in line)
            self.assertIn(f"feat/{holder.strip('[]').lower()}", entry)

            (self.tmp / "go").write_text("")
            for wait in waits:
                self.assertEqual(await self.ends(wait), 0)
            await self.sees(pilot, "Done 2 .* not in main yet", "\\? QUEST COMPLETE  2 tasks merged",
                            "No tasks in progress",
                            f"{BASE}  free", r"You receive loot: \[First\]", r"You receive loot: \[Second\]")

        reopened = self.open()
        async with reopened.run_test(size=(100, 30)) as pilot:
            await self.sees(pilot, "Done 2 ", r"[> ] \[First\] +feat/first", r"[> ] \[Second\] +feat/second")
            git(self.main, "fetch", "-q", "origin")
            git(self.main, "push", "-q", "origin", f"origin/{BASE}:main")
            await self.sees(pilot, "Done 0  nothing to deliver to main")
            self.assertNotIn("needs you", "\n".join(screen_lines(reopened)))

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
