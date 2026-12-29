"""The screen plyline dashboard opens. With the modules that draw for it, the only one that needs what the dashboard
extra installs, and the only one that imports Textual"""
import time
from dataclasses import replace
from functools import partial

# Before Rich, which comes with it: the command tells that the extra is missing by this one's name
from textual import events
from textual.app import App
from textual.binding import Binding
from textual.geometry import Region
from textual.strip import Strip
from textual.widget import Widget
from rich.segment import Segment
from rich.style import Style
from rich.text import Text

from . import approval_view, board_view, detail_view, lists, top_view
from .answering import HASTE, SILENCE, Answering
from .board import TASK, EventKind, Stage, TaskRow
from .board_view import Choice
from .drawing import BACKGROUND, DIM, TEXT, bold, encodable, fill
from .effects import Places
from .feed import Feed, Look
from .motion import EVERY, Motion, arrows
from .news import Fresh, News
from .reviewing import Reviewing
from .top_view import MIN_HEIGHT, MIN_WIDTH, Setting, footer, with_motion
from .verbatim import plain
from .words import agent_key, listed, marks, unseen

# How often to look for news, and how often to draw the passing time
LOOK_EVERY, DRAW_EVERY = 0.25, 1
TOP = 0, 0, 1
ANSWERS = "a", "y"  # the keys that count only when what they answer was on the screen
SCROLL_KEYS = [("Up/Down", "scroll"), ("Esc", "back"), ("q", "quit")]


class Canvas(Widget, can_focus=True):
    """Shows the lines it is given, and sends the terminal only those that changed"""

    def __init__(self, encoding):
        super().__init__()
        self.encoding = encoding
        self.strips = []
        self.unsent = set()  # the lines that changed since the terminal got them

    def on_resize(self):
        # Not when the app is told, which is before this has its new size
        self.app.draw()

    def show(self, lines):
        self.unsent = {y for y in self.unsent if y < len(lines)}
        self.strips = [*self.strips[:len(lines)], *[None] * (len(lines) - len(self.strips))]
        self.change(dict(enumerate(lines)))

    def change(self, lines):
        """Shows these lines, by their number, and leaves the others"""
        changed, width = [], self.size.width
        for y, line in lines.items():
            strip = Strip([Segment(encodable(text, self.encoding), Style.parse(style)) for text, style in line if text],
                          width)
            if self.strips[y] != strip:
                self.strips[y] = strip
                self.unsent.add(y)
                changed.append(Region(0, y, width, 1))
        if changed:
            self.refresh(*changed)

    def render_lines(self, crop):
        self.unsent.difference_update(range(crop.y, crop.bottom))
        return super().render_lines(crop)

    def render_line(self, y):
        # With a style, since Textual fails on a line without one where NO_COLOR is set
        return self.strips[y] if y < len(self.strips) else Strip.blank(self.size.width, Style())


class Dashboard(App):
    CSS = f"Screen, Canvas {{ background: {BACKGROUND}; width: 100%; height: 100%; }}"
    ENABLE_COMMAND_PALETTE = False
    ALLOW_SELECT = False  # it would keep the clicks that select a row
    # Each with priority, so that a key has done what it does before the next one is looked at. For ctrl+c also because
    # Textual's own only tells about another key
    BINDINGS = [Binding(keys, action, priority=True) for keys, action in (
        ("up,k", "move(-1)"), ("down,j", "move(1)"), ("pageup", "page(-1)"), ("pagedown", "page(1)"),
        ("enter", "open"), ("escape", "leave"), ("d", "all_done"), ("e", "all_events"), ("m", "motion"),
        ("a", "ask"), ("y", "confirm"), ("n", "decline"), ("q,ctrl+c", "quit"))]

    def __init__(self, feed: Feed, repo, clock=time.time, encoding="utf-8"):
        super().__init__()
        self.feed, self.clock = feed, clock
        self.setting = Setting(repo, feed.git.remote, feed.bases, feed.remote_every, feed.began,
                               self.no_color, marks(self.no_color, encoding))
        self.shown = Look()
        self.choice = Choice()
        self.page = None  # the main page as last drawn; None while another one shows
        self.detail = None  # the key the detail page is about
        self.detail_top = self.detail_most = 0
        self.detail_first = TOP  # what stood at the top at the size below: the part, the line in it, of how many
        # What the person chose, they chose at this size. Another size may show less of it, but doesn't change it, so
        # that all is as before once the window is as large again
        self.chosen_at = None
        self.drawn = None  # the choice, the size and the first line of the detail page, as last shown
        self.reviewing = Reviewing(feed.approver)
        self.offers = ()  # of the keys about an approval, those the page shows as last drawn
        self.answering = Answering()
        self.silence = None  # the timer of the page the terminal was asked about last
        self.confirming = None  # the timer of a y that may turn out to begin a pasted text
        self.leaving = None  # the branches whose approval has to be through before it closes
        self.news = News()
        self.motion = Motion(not self.no_color, encoding)
        self.places = Places()  # where something may move on the page as last drawn
        self.lighting = None  # the timer that draws what moves
        self.encoding = encoding
        self.canvas = None
        self.stopped_by = None  # the number of the signal that ends it

    def compose(self):
        # Not earlier: before Python 3.10 a widget belongs to the event loop there is when it is made
        self.canvas = Canvas(self.encoding)
        yield self.canvas

    def on_mount(self):
        self.canvas.focus()
        self.feed.start()
        self.look()
        self.set_interval(LOOK_EVERY, self.look)
        self.set_interval(DRAW_EVERY, self.draw)

    def on_unmount(self):
        self.feed.stop()

    def look(self):
        if self.stopped_by is not None:
            self.exit()
            return
        if self.leaving and not self.feed.approver.sending():
            farewell, self.leaving = self.farewell(), None
            self.exit(message=farewell)
            return
        look = self.feed.look
        if look is not self.shown:
            self.take(look)
            self.review()
            self.draw()
        elif self.review():
            self.draw()

    def take(self, look: Look):
        before, self.shown = self.shown, look
        if look.board:
            if before.board is None:
                self.choice.seen = self.event_keys()
            else:
                self.follow(before.board, look.board)
            self.announce(self.news.read(look.board, before.read_at))

    def review(self):
        """Has the open page show what its task asks the person to approve. Returns whether that is something new"""
        row = detail_view.find(self.shown.board, self.detail) if self.detail and self.shown.board else None
        # From the key, as what a row shows leaves out characters a branch may have
        branch = row.key[len(TASK):] if isinstance(row, TaskRow) and row.stage is Stage.APPROVAL else None
        before = self.reviewing.page and self.reviewing.page.asked
        if not self.reviewing.follow(branch, self.shown.read_at):
            return False
        page = self.reviewing.page
        if page and page.asked is not before:
            self.settle()
            self.detail_top, self.detail_first = 0, TOP
        return True

    def event_keys(self):
        return {event.key for event in self.shown.board.events} if self.shown.board else set()

    def saw(self):
        """The events on the screen are no longer new. Those there was no room for are, and those that show only when
        asked for"""
        self.settle()
        # Nobody has to wait for a row that is still on its way
        self.motion.land(self.clock())
        if self.page and self.page.events:
            # Without those that are gone, which would add up while the dashboard stays open
            self.choice.seen = self.event_keys() & self.choice.seen | {event.key for event in self.page.events}
        elif self.detail and self.shown.board:
            self.choice.seen = self.choice.seen | {
                event.key for event in detail_view.own_events(self.shown.board, self.detail)}

    def follow(self, old, new):
        """Keeps what is selected selected when its key changes: a task that merged, or an agent whose task is known
        by now"""
        keys = {}
        known = {row.key for row in old.done}
        there = {row.key for row in (*new.tasks, *new.done)}
        for event in new.events:
            if event.kind is EventKind.MERGED and event.key not in known and event.key in there:
                keys[f"{TASK}{event.branch}"] = event.key
        for row in (*new.tasks, *new.done):
            keys.update({agent_key(agent): row.key for agent in row.agents})
        there |= {agent_key(agent) for agent in new.unmatched}
        if self.choice.key not in there:
            if self.drawn:
                # At another size than it was chosen at, the row that shows as selected may be the one next to it
                drawn = self.drawn[0]
                self.choice.key, self.choice.order, self.choice.above = drawn.key, drawn.order, drawn.above
            self.choice.key = keys.get(self.choice.key, self.choice.key)
        if self.detail and self.detail not in there:
            self.detail = keys.get(self.detail, self.detail)
        if self.choice.events_top:
            # New events come in above those the person scrolled to
            before, after = ([event.key for event in reversed(listed(board, self.choice.all_events))]
                             for board in (old, new))
            first = before[min(self.choice.events_top, len(before) - 1)] if before else None
            if first in after:
                self.choice.events_top = after.index(first)

    def announce(self, fresh: Fresh):
        """Rings once, however much needs the person now, and has what came up light up"""
        if fresh.needs:
            self.bell()
        self.motion.read(self.shown.board, fresh, self.clock())

    def move(self):
        """Draws only what moves, without putting the page together again"""
        self.canvas.change(self.motion.frame(self.clock()))
        self.move_on()

    def move_on(self):
        """Has frames drawn as long as something moves, and no longer"""
        goes_on = self.motion.goes_on()
        if goes_on and self.lighting is None:
            self.lighting = self.set_interval(EVERY, self.move)
        elif not goes_on and self.lighting is not None:
            self.lighting.stop()
            self.lighting = None

    def settle(self):
        """Makes what shows at this size the person's choice, as they act on what they see"""
        if self.drawn and self.drawn[1] == tuple(self.canvas.size):
            self.choice, self.chosen_at, self.detail_top = self.drawn

    def draw(self):
        width, height = self.canvas.size if self.canvas else (0, 0)
        if width and height:
            now = self.clock()
            lines = self.lines(width, height, now)
            self.motion.lay(lines, self.places, now)
            moved = self.motion.frame(now)
            self.canvas.show([moved.get(y, line) for y, line in enumerate(lines)])
            self.move_on()
            # Without the time, which changes a page but not what there is to answer
            self.answering.expect((self.reviewing.page if self.offers else None, self.reviewing.asking, width, height))
            self.ask_terminal()

    def post_display_hook(self):
        self.ask_terminal()

    def ask_terminal(self):
        """Finds out when the terminal shows what there is to answer, once it was sent all of it"""
        # Not while it closes, or the shell would get the reply
        if self.is_running and self.canvas and not self.canvas.unsent:
            question = self.answering.question()
            if question:
                self.write(question)
                # On Windows each timer keeps one of a few threads, and without a free one the window stands still
                if self.silence:
                    self.silence.stop()
                self.silence = self.set_timer(SILENCE, partial(self.no_reply, self.answering.subject))

    def write(self, text):
        self._driver.write(text)
        self._driver.flush()

    def no_reply(self, subject):
        # The clock that the times of the keys are from
        self.answering.waited(subject, events.Event().time)

    def lines(self, width, height, now):
        lines = self.page_lines(width, height, now)
        if self.leaving:
            waits = f" Closes once the approval of {', '.join(map(plain, self.leaving))} is through"
            lines[-1] = fill([(waits, bold(TEXT))], width)
        return lines

    def page_lines(self, width, height, now):
        self.page, self.offers, self.places = None, (), Places()
        if width < MIN_WIDTH or height < MIN_HEIGHT:
            return top_view.too_small(width, height)
        if self.shown.board is None:
            return top_view.before(self.shown, self.setting, width, height, now)
        if self.detail:
            return self.detail_lines(width, height, now)
        size = width, height
        if self.chosen_at in (None, size):
            choice, self.chosen_at = self.choice, size
        else:
            choice = replace(self.choice)
        self.page = board_view.draw(self.shown, self.setting, choice, width, height, now, self.news.combo)
        self.places = self.page.places
        self.drawn = choice, size, self.detail_top
        return self.page.lines

    def detail_lines(self, width, height, now):
        new = unseen(listed(self.shown.board, self.choice.all_events), self.choice.seen)
        top = [top_view.header(self.shown, self.setting, width, now, new),
               *top_view.notices(self.shown, self.setting, width, height, now), []]
        page, asking = self.reviewing.page, self.reviewing.asking
        parts = detail_view.draw(self.shown.board, self.detail, self.choice.seen, width, now,
                                 self.setting.marks, self.reviewing.parts(width))
        body = [line for part in parts for line in part]
        places = [(at, line, len(part)) for at, part in enumerate(parts) for line in range(len(part))]
        left = self.reviewing.unseen(width)
        below = approval_view.bottom(page, asking, width, height, left)
        room = height - len(top) - len(below) - 1
        self.detail_most = max(0, len(body) - room)
        if self.chosen_at == (width, height):
            first = self.detail_top = min(self.detail_top, self.detail_most)
            self.detail_first = places[first]
        else:
            part, line, count = self.detail_first
            part = min(part, len(parts) - 1)
            # A text that takes twice the lines has the same words twice as far down
            first = places.index((part, 0, len(parts[part]))) + line * len(parts[part]) // count
            first = min(first, self.detail_most)
        self.drawn = self.choice, (width, height), first
        part, line, count = places[min(first + room, len(places)) - 1]
        self.reviewing.saw(part + (line == count - 1) - detail_view.ABOUT)
        if asking and self.reviewing.unseen(width) != left:
            return self.detail_lines(width, height, now)
        stream, color = arrows(body, detail_view.find(self.shown.board, self.detail))
        self.places = Places(stream=[(len(top) + y - first, at) for y, at in stream if first <= y < first + room],
                             stream_color=color)
        body = body[first:first + room]
        body += [[]] * (room - len(body))
        beyond = lists.beyond(self.detail_most + room, room, first)
        offered = () if self.leaving else approval_view.keys(page, asking)
        self.offers = tuple(key for key, _ in offered)
        wide = width - len(beyond) - 1
        # The answers alone, so that nothing else reads like one
        keys = offered if asking else with_motion(
            [*(SCROLL_KEYS[:1] if self.detail_most else ()), *offered, *SCROLL_KEYS[1:]], wide, self.setting)
        end = footer(keys, wide) + [(f"{beyond} ", DIM)]
        return [fill(line, width) for line in (*top, *body, *below, end)]

    async def on_event(self, event):
        if isinstance(event, events.CursorPosition):
            self.answering.replied(event.x, event.y, event.time)
        elif isinstance(event, events.Key) and not event.is_forwarded:
            hasty = self.answering.hasty(event.time)
            if self.confirming:
                self.confirming.stop()
                self.confirming = None if hasty else self.confirm()
            # Before the key does anything, as it may lead to a page without the events
            self.saw()
            self.call_after_refresh(self.draw)
            if event.key in ANSWERS and (hasty or not self.answering.takes(event.time)):
                return
        await super().on_event(event)

    def action_move(self, by):
        self.settle()
        if self.detail:
            self.detail_top = max(0, min(self.detail_top + by, self.detail_most))
        elif self.page and self.page.order:
            order = self.page.order
            at = order.index(self.choice.key) + by
            self.choice.key = order[max(0, min(at, len(order) - 1))]
        self.draw()

    def action_page(self, by):
        if self.page and self.page.events_rows and self.choice.all_events:
            # One line stays, to go on reading from
            self.scroll_events(by * max(1, len(self.page.events_rows) - 3))
        else:
            self.action_move(by * max(1, self.canvas.size.height // 2))

    def scroll_events(self, by):
        self.settle()
        self.choice.events_top = max(0, self.choice.events_top + by)
        self.draw()

    def action_open(self):
        if self.page and self.choice.key and not self.leaving:
            self.detail, self.detail_top = self.choice.key, 0
            self.review()
            self.draw()

    def action_leave(self):
        if self.reviewing.asking:
            self.reviewing.cancel()
        elif self.detail and not self.leaving:
            self.choice.key, self.detail = self.detail, None
            self.review()
        self.draw()

    def action_ask(self):
        if "a" in self.offers:
            self.reviewing.ask()
            self.draw()

    def action_confirm(self):
        if "y" in self.offers:
            self.confirming = self.set_timer(HASTE, self.confirm)

    def confirm(self):
        self.confirming = None
        if "y" in self.offers:
            self.reviewing.confirm()
            self.review()
            self.draw()

    def action_decline(self):
        self.reviewing.cancel()
        self.draw()

    async def action_quit(self):
        """An approval that is being recorded gets through first, as nobody could tell otherwise how it went"""
        self.leaving = self.leaving or self.feed.approver.sending()
        if self.leaving:
            self.draw()
        else:
            self.exit()

    def farewell(self):
        text = "\n".join(f"{plain(branch)}: {self.feed.approver.outcome(branch)}" for branch in self.leaving)
        return Text(encodable(text, self.encoding))

    def action_all_done(self):
        if self.page and "d" in self.page.offers:
            self.choice.all_done = not self.choice.all_done
            self.draw()

    def action_all_events(self):
        if self.page and "e" in self.page.offers:
            self.choice.all_events, self.choice.events_top = not self.choice.all_events, 0
            self.draw()

    def action_motion(self):
        self.motion.toggle()
        self.draw()

    def on_click(self, event: events.Click):
        self.saw()
        key = self.page.rows.get(event.screen_y) if self.page and event.screen_x < self.page.rows_width else None
        if key and key == self.choice.key:
            self.action_open()
        elif key:
            self.choice.key = key
        self.draw()

    def on_mouse_scroll_down(self, event: events.MouseScrollDown):
        self.wheel(event, 1)

    def on_mouse_scroll_up(self, event: events.MouseScrollUp):
        self.wheel(event, -1)

    def wheel(self, event, by):
        self.motion.land(self.clock())
        if self.page and self.page.over_events(event.screen_x, event.screen_y):
            self.scroll_events(by)
        else:
            self.action_move(by)
