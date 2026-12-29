"""Made-up tasks, waits and agents for the tests of the screen, put together by the dashboard's own code"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
from support import INSTALLED, SRC  # noqa: E402

if not INSTALLED:
    sys.path.insert(0, str(SRC))

from plyline.dashboard.board import build  # noqa: E402
from plyline.dashboard.claude_source import Agent, Snapshot  # noqa: E402
from plyline.dashboard.claude_source import State as AgentState  # noqa: E402
from plyline.dashboard.feed import Look  # noqa: E402
from plyline.dashboard.screen import Dashboard  # noqa: E402
from plyline.overview import Base, Delivery, Held, Merge, Overview, Task  # noqa: E402
from plyline.wait_state import CHECKING, ENDED, WAITING, State  # noqa: E402

NOW = 1_700_000_000
MINUTE, HOUR = 60, 3600
BASE = "plyline/beta"
APPROVE = "Approve or reject it in the conversation with your agent"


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


class StillFeed:
    """Shows what the test gives it"""
    bases, remote_every, began = (BASE,), 10, NOW
    git = types.SimpleNamespace(remote="origin")

    def __init__(self, first):
        self.look = first
        self.stopped = False

    def start(self):
        pass

    def stop(self):
        self.stopped = True


class Watch:
    """The app with a clock the test sets. at_rest is for tests of how a page looks while nothing moves on it"""

    def __init__(self, first, at_rest=False, **options):
        self.now = NOW
        self.feed = StillFeed(first)
        self.app = Dashboard(self.feed, "shop", clock=lambda: self.now, **options)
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


def screen_lines(app):
    """What the terminal shows, line by line"""
    return ["".join(segment.text for segment in app.canvas.render_line(y)) for y in range(app.canvas.size.height)]


async def press(pilot, *keys):
    await pilot.press(*keys)
    await pilot.pause()
    await pilot.pause()
