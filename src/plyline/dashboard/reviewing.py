"""The one approval that the open page is about, and whether the person is being asked for it

The question belongs to the page it was asked about: with any other page, or another content of the same, it is gone.
So a yes can only be about what stood on the screen when a was pressed."""
from typing import List, Optional

from . import approval_view
from .approver import Approver, Page, Phase
from .drawing import TEXT


class Reviewing:
    def __init__(self, approver: Approver):
        self.approver = approver
        self.page: Optional[Page] = None  # what the screen shows
        self.asking = False
        self.read = 0  # how many of its parts, from the first on, were on the screen
        self._drawn = None  # (what is asked for, the width, its parts), as a long diff takes a while to cut into lines

    def follow(self, branch, at) -> bool:
        """Shows what is known by now about the branch, or nothing for None. Returns whether that is something new"""
        before = self.page
        if before and before.branch != branch:
            self.approver.close(before.branch)
        self.page = None if branch is None else self.approver.open(branch, at)
        if self.page is before:
            return False
        self.asking = False
        if before is None or self.page is None or self.page.asked is not before.asked:
            self.read = 0
        return True

    def ask(self):
        self.asking = self.page is not None and self.page.phase is Phase.READY

    def cancel(self):
        self.asking = False

    def confirm(self):
        if self.asking:
            self.asking = False
            self.approver.send(self.page)

    def saw(self, parts):
        self.read = max(self.read, parts)

    def unseen(self, width) -> int:
        """How many lines of the changes, which are its last parts, one each"""
        if self.page is None or self.page.asked is None:
            return 0
        left = len(self.parts(width)) - self.read
        return max(0, min(left, len(approval_view.lines_of(self.page.asked.diff))))

    def parts(self, width) -> List[approval_view.Part]:
        """With the free column every page has at its left"""
        if self.page is None:
            return []
        asked = self.page.asked
        if asked is None or self._drawn is None or self._drawn[:2] != (asked, width):
            self._drawn = asked, width, [[[(" ", TEXT), *line] for line in part]
                                         for part in approval_view.parts(self.page, width - 2)]
        return self._drawn[2]
