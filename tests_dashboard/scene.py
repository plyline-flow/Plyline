"""Made-up tasks, waits and agents for the tests of the screen, put together by the dashboard's own code"""
import os
import re
import sys
import time
import types
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from support import INSTALLED, SRC  # noqa: E402

if not INSTALLED:
    sys.path.insert(0, str(SRC))
# The page has other signs in an old Windows console, and the tests expect the same ones on every system
os.environ["WT_SESSION"] = "tests"

from plyline.approval import Request  # noqa: E402
from plyline.dashboard.approver import Page, Phase  # noqa: E402
from plyline.dashboard.board import READ_AND_APPROVE as APPROVE  # noqa: E402
from plyline.dashboard.board import build  # noqa: E402
from plyline.dashboard.claude_source import Agent, Snapshot  # noqa: E402
from plyline.dashboard.claude_source import State as AgentState  # noqa: E402
from plyline.dashboard.feed import Look  # noqa: E402
from plyline.dashboard.screen import ANSWERS, Dashboard  # noqa: E402
from plyline.overview import Base, Delivery, Held, Merge, Overview, Task  # noqa: E402
from plyline.risk import Tests  # noqa: E402
from plyline.wait_state import CHECKING, ENDED, WAITING, State  # noqa: E402
from textual.events import CursorPosition, Key  # noqa: E402

NOW = 1_700_000_000
MINUTE, HOUR = 60, 3600
BASE = "plyline/beta"
DIFF = """diff --git a/test_lib.py b/test_lib.py
index 1111111..2222222 100644
--- a/test_lib.py
+++ b/test_lib.py
@@ -1,6 +1,4 @@ class LibTest:
 import unittest
-    def test_three(self):
-        self.assertEqual(1, 1)
+    @unittest.skip("slow")
     def test_two(self):
         pass
"""


def ago(seconds):
    return NOW - seconds


def task(branch="feat/login", title="Login", changed=ago(MINUTE), status="started", base=BASE, head="aaa"):
    return Task(branch, base, title, "src/", status, changed, head, changed, None)


def agent(name="a1", branch="feat/login", state=AgentState.RUNNING, started=ago(30 * MINUTE), active=ago(5),
          description="Build the login page", action="Edit: login.py", kind="implementer", model="model-a"):
    return Agent(name, "s1", kind, description, model, started, active, action, state, branch, False)


def merge(branch="feat/search", commit="m1", at=ago(13 * MINUTE), title="Search", into=BASE, unchecked=False):
    return Merge(commit, branch, into, title, at, unchecked)


def base(*merges, name=BASE, target="main", delivery=Delivery.KNOWN):
    return Base(name, "b1", target, "t1", delivery, list(merges), False)


def held(holder="feat/login", acquired=ago(3 * MINUTE), renewed=ago(10), name=BASE):
    return Held(name, holder, acquired, renewed)


def checking(branch="feat/login", since=ago(3 * MINUTE)):
    return State(branch, BASE, "aaa", CHECKING, since, 42, running=True)


def waiting(branch="feat/cart", since=ago(2 * MINUTE)):
    return State(branch, BASE, "aaa", WAITING, since, 42, running=True)


def ended(code, reason, branch="feat/login", since=ago(5 * MINUTE), log=None):
    return State(branch, BASE, "aaa", ENDED, since, 42, code, reason, log)


def look(tasks=(), waits=(), agents=(), locks=(), bases=None, unread=(), problem=None, skipped=0, now=NOW, typical=None,
         **more):
    overview = Overview(list(tasks), list(unread), list(locks), [base()] if bases is None else list(bases))
    made = build(overview, now, list(waits), Snapshot(tuple(agents), problem, skipped), now, 2 * HOUR, 60,
                 typical)
    return Look(**{"board": made, "read_at": now, "target": "main", **more})


def request(branch="feat/login", removed=(("test_lib.py", "test_three"),), markers=(), hollow=(), added=(),
            digest="3f2a9c1d", reason="6f1a9c2b it no longer applies", head="abc1234def", diff=DIFF):
    return Request(branch, "Login", reason, Tests(list(added), list(removed), list(markers), list(hollow)), digest,
                   head, None, diff)


class StillApprover:
    """Has the pages the test gives it, and keeps what is sent"""

    def __init__(self):
        self.pages, self.sent = {}, []

    def open(self, branch, at):
        return self.pages.setdefault(branch, Page(branch, Phase.READING))

    def close(self, branch):
        pass

    def send(self, page):
        self.sent.append(page)
        self.pages[page.branch] = replace(page, phase=Phase.SENDING, said="")

    def sending(self):
        return [branch for branch, page in self.pages.items() if page.phase is Phase.SENDING]

    def outcome(self, branch):
        return self.pages[branch].said


class StillFeed:
    """Shows what the test gives it"""
    bases, remote_every, began = (BASE,), 10, NOW
    git = types.SimpleNamespace(remote="origin")

    def __init__(self, first):
        self.look = first
        self.approver = StillApprover()
        self.stopped = False

    def start(self):
        pass

    def stop(self):
        self.stopped = True


class Screened(Dashboard):
    """At a terminal that replies, as Textual's own for tests takes no notice of what it is sent"""
    replies = True

    def write(self, text):
        row, column = map(int, re.match(r"\x1b\[(\d+);(\d+)H\x1b\[6n", text).groups())
        if self.replies:
            self.type(CursorPosition(column - 1, row - 1))

    def type(self, *typed):
        """What comes in from the terminal: keys, given by their character, and events"""
        for event in typed:
            self._driver.send_message(Key(event, event) if isinstance(event, str) else event)


class Watch:
    """The app with a clock the test sets. at_rest is for tests of how a page looks while nothing moves on it"""

    def __init__(self, first, at_rest=False, **options):
        self.now = NOW
        self.feed = StillFeed(first)
        self.app = Screened(self.feed, "shop", clock=lambda: self.now, **options)
        if at_rest:
            self.app.motion.toggle()

    async def show(self, pilot, new):
        self.feed.look = new
        self.app.look()
        await pilot.pause()

    @property
    def lines(self):
        return screen_lines(self.app)

    @property
    def text(self):
        return "\n".join(self.lines)

    @property
    def selected(self):
        return [line for line in self.lines if line.startswith("║ >")]


def opened_on(platform, environ, first):
    """A Watch whose app started on this platform, with only these of the variables that decide about signs"""
    with mock.patch.dict(os.environ, environ), mock.patch.object(sys, "platform", platform):
        for name in {"WT_SESSION", "NO_COLOR"} - environ.keys():
            os.environ.pop(name, None)
        return Watch(first)


def screen_lines(app):
    """What the terminal shows, line by line"""
    return ["".join(segment.text for segment in app.canvas.render_line(y)) for y in range(app.canvas.size.height)]


async def press(pilot, *keys):
    """Those that answer once the person can see what the keys before led to"""
    for key in keys:
        if key in ANSWERS:
            await settle(pilot)
        await pilot.press(key)
    await settle(pilot)


async def settle(pilot):
    await pilot.pause()
    await pilot.pause()
    app, deadline = pilot.app, time.monotonic() + 30
    while app.is_running and (app.confirming or app.answering.since is None) and time.monotonic() < deadline:
        await pilot.pause(0.01)
