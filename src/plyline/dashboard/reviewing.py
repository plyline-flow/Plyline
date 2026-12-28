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
        self._drawn = None  # (the page, the width, its parts), as a long diff takes a while to cut into lines

    def follow(self, branch, at) -> bool:
        """Shows what is known by now about the branch, or nothing for None. Returns whether that is something new"""
        before = self.page
        if before and before.branch != branch:
            self.approver.close(before.branch)
        self.page = None if branch is None else self.approver.open(branch, at)
        if self.page is before:
            return False
        self.asking = False
        return True

    def ask(self):
        self.asking = self.page is not None and self.page.phase is Phase.READY

    def cancel(self):
        self.asking = False

    def confirm(self):
        if self.asking:
            self.asking = False
            self.approver.send(self.page)

    def parts(self, width) -> List[approval_view.Part]:
        """With the free column every page has at its left"""
        if self.page is None:
            return []
        if self._drawn is None or self._drawn[0] is not self.page or self._drawn[1] != width:
            self._drawn = self.page, width, [[[(" ", TEXT), *line] for line in part]
                                             for part in approval_view.parts(self.page, width - 2)]
        return self._drawn[2]
