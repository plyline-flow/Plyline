"""Whether a key can be the person's answer to what the screen shows

Keys wait while a long diff is cut into lines, so one that is handled after the diff came up may have been pressed
before. Its time doesn't tell: that is when Textual read it from the terminal, and a page that was sent off isn't on the
screen yet. So behind each page with something new to answer, the terminal is asked where its cursor is. It replies once
it got there, in the same stream the keys come in: what comes before the reply was pressed before the page showed."""

# A terminal that never replied gets this long to show a page, which leaves what was typed before it time to be read
SILENCE = 0.3
# No one types two keys this fast. Older Windows consoles hand over a pasted text as keys
HASTE = 0.02
# Where the cursor is sent before the question, so that each reply tells what it is about. Not in the first line, as a
# reply from there reads like F3 with Shift or Ctrl. Every window that is large enough for a page has these columns
ROW, FIRST_COLUMN, COLUMNS = 2, 20, 40


class Answering:
    def __init__(self):
        self.subject = self  # what there is to answer, as last drawn; at first nothing that any page is about
        self.since = None  # from when on the keys are about it, in the time of Textual's events
        self.replies = False  # whether the terminal ever did
        self._asked = False
        self._mark = 0
        self._last_key = None

    def expect(self, subject):
        if subject != self.subject:
            self.subject, self.since, self._asked = subject, None, False
            self._mark = (self._mark + 1) % COLUMNS

    def question(self) -> str:
        """What to write to the terminal once it got the page, the first time that this is called for one"""
        if self._asked:
            return ""
        self._asked = True
        return f"\x1b[{ROW};{FIRST_COLUMN + self._mark}H\x1b[6n\x1b[H"

    def replied(self, column, row, at):
        """Both counted from 0"""
        mark = column + 1 - FIRST_COLUMN
        if row + 1 == ROW and 0 <= mark < COLUMNS:
            self.replies = True
            if self._asked and mark == self._mark and self.since is None:
                self.since = at

    def waited(self, subject, at):
        """Called after SILENCE. A terminal that does reply is waited for, however long it takes"""
        if not self.replies and self.since is None and subject == self.subject:
            self.since = at

    def takes(self, at):
        return self.since is not None and at >= self.since

    def hasty(self, at):
        """Whether the key came right behind another one. To be asked about every key"""
        last, self._last_key = self._last_key, at
        return last is not None and at - last < HASTE
