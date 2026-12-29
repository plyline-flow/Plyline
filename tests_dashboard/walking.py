"""The dashboard over a real repo, with files laid out like Claude Code's, for the tests that walk through it"""
import asyncio
import json
import os
import subprocess
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from scene import Screened, screen_lines, settle
from support import PlylineTest, plyline_command

from plyline import settings
from plyline.dashboard.background_git import BackgroundGit
from plyline.dashboard.feed import Feed
from plyline.git import Git

PATIENCE = 90


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class WalkCase(unittest.IsolatedAsyncioTestCase, PlylineTest):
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

    def open(self, **options):
        loaded = settings.load(Git(self.main))
        return Screened(Feed(BackgroundGit(self.main, loaded.remote), loaded), "shop", **options)

    async def sees(self, pilot, *patterns):
        """Waits until the screen shows them all, and returns its lines"""
        deadline = time.monotonic() + PATIENCE
        while True:
            await pilot.pause(0.05)
            text = "\n".join(screen_lines(pilot.app))
            try:
                for pattern in patterns:
                    self.assertRegex(text, pattern)
                break
            except AssertionError:
                if time.monotonic() > deadline:
                    raise
        # A key pressed before the terminal got it wouldn't count
        await settle(pilot)
        return text

    def wait_for(self, worktree, *args):
        command, environ = plyline_command("wait", *args)
        process = subprocess.Popen(command, cwd=worktree, env=environ, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    async def ends(self, process):
        return await asyncio.get_running_loop().run_in_executor(None, lambda: process.wait(PATIENCE))
