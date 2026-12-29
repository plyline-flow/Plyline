"""Reads what a task asks a person to approve and records their yes, in threads of its own, so that the screen never
waits

Nothing here imports Textual. A page is replaced, never changed, and only the page that was on the screen can be sent:
right before anything is written the request is read once more, and unless it is the same to the last line, the person
gets the new one to read instead."""
import enum
import threading
from dataclasses import dataclass, replace
from typing import Callable, Dict, List, Optional, Tuple

from .. import approval, settings
from ..approval import Request
from ..errors import Stop
from ..git import GitError, Push
from ..wait_status import one_line
from .background_git import BackgroundGit


class Phase(enum.Enum):
    READING = "reading"
    READY = "ready"  # all of it is there, so it can be approved
    SENDING = "sending"
    APPROVED = "approved"
    STOPPED = "stopped"  # there is nothing to approve, or it can't be read


@dataclass(frozen=True)
class Page:
    """What one task asks for, as far as it is known"""
    branch: str
    phase: Phase
    asked: Optional[Request] = None
    said: str = ""  # how the last try went
    at: object = None  # tells the looks at the remote apart, as some pages are read again with the next one
    reading: bool = True


def why(error) -> str:
    if isinstance(error, Stop):
        return one_line(error.message)
    if isinstance(error, (GitError, ValueError)):
        # Before that comes the whole command, along with the text of the approval
        return one_line(str(error).rpartition(" failed:\n")[2])
    return one_line(f"{type(error).__name__}: {error}")


def approved(digest):
    return (f"Approved {digest}. If its plyline wait still runs, the task goes on by itself; otherwise ask its agent to"
            " run plyline wait again")


class Approver:
    """The pages by branch. All but the threads' own part is called from the screen's thread alone"""

    def __init__(self, git: BackgroundGit, on_approved: Callable[[], None]):
        self.git = git
        self._on_approved = on_approved
        self._pages: Dict[str, Page] = {}
        self._changing = threading.Lock()

    def open(self, branch, at) -> Page:
        """The page as it is now. The first call begins to read it"""
        with self._changing:
            page = self._pages.get(branch)
            if page is None:
                return self._begin(Page(branch, Phase.READING, at=at), self._read)
            # The remote may be back, or the task may ask for more than what was approved. What can be approved stays
            # as it is, though: nothing may change below the eyes of whoever is about to say yes
            if page.phase in (Phase.STOPPED, Phase.APPROVED) and page.at != at and not page.reading:
                return self._begin(replace(page, at=at, reading=True), self._read)
            return page

    def close(self, branch):
        """What is being sent stays, so that whoever comes back sees how it went"""
        with self._changing:
            if branch in self._pages and self._pages[branch].phase is not Phase.SENDING:
                del self._pages[branch]

    def send(self, page: Page):
        """Records the person's yes to this page, which is the one they saw"""
        with self._changing:
            if self._pages.get(page.branch) is page and page.phase is Phase.READY:
                self._begin(replace(page, phase=Phase.SENDING, said=""), self._record)

    def sending(self) -> List[str]:
        """The branches whose approval is on its way"""
        with self._changing:
            return [branch for branch, page in self._pages.items() if page.phase is Phase.SENDING]

    def outcome(self, branch):
        """How sending its approval went"""
        with self._changing:
            return self._pages[branch].said

    def stop(self):
        self.git.close()

    def _begin(self, page: Page, work: Callable[[Page], Page]) -> Page:
        def run():
            try:
                done = work(page)
            except Exception as error:  # noqa: BLE001 - a screen left open for hours has to outlive whatever comes up
                done = self._failed(page, error)
            with self._changing:
                # Closed meanwhile, and maybe opened again since
                if self._pages.get(page.branch) is not page:
                    return
                self._pages[page.branch] = replace(done, reading=False)
            if done.phase is Phase.APPROVED and page.phase is Phase.SENDING:
                self._on_approved()

        self._pages[page.branch] = page
        threading.Thread(target=run, daemon=True).start()
        return page

    @staticmethod
    def _failed(page: Page, error) -> Page:
        if page.phase is Phase.APPROVED:
            return page  # which that doesn't change
        if page.phase is Phase.SENDING and not isinstance(error, Stop):
            # What the person read stays there for another try
            return replace(page, phase=Phase.READY, said=f"Not approved: {why(error)}")
        return replace(page, phase=Phase.STOPPED, asked=None, said=why(error))

    def _ask(self, branch) -> Tuple[Request, Optional[str]]:
        """(what there is to approve now, who approved exactly that already, if anybody did)"""
        # Read again each time, as they decide what counts as a risky change and can differ by now
        asked = approval.request(self.git, settings.load(self.git), branch)
        if not approval.answers(self.git, asked.approved_sha, asked.digest):
            return asked, None
        return asked, self.git.out("log", "-1", "--format=%an", asked.approved_sha) or "Somebody"

    def _read(self, page: Page) -> Page:
        asked, by = self._ask(page.branch)
        if by and page.asked and page.asked.digest == asked.digest:
            return page
        if by:
            return self._approved_by(page, asked, by)
        return replace(page, phase=Phase.READY, asked=asked, said="")

    def _record(self, page: Page) -> Page:
        asked, by = self._ask(page.branch)
        if by:
            return self._approved_by(page, asked, by)
        if asked != page.asked:
            return self._changed(page, asked)
        try:
            pushed, reason = approval.record(self.git, asked, relayed=False)
            reason = one_line(reason)
        except GitError as error:
            pushed, reason = Push.FAILED, why(error)
        if pushed is Push.OK:
            return replace(page, phase=Phase.APPROVED, said=approved(asked.digest))
        # A push whose answer never came may have got there all the same
        try:
            now, by = self._ask(page.branch)
        except Stop:
            raise
        except Exception:  # noqa: BLE001 - whatever keeps it from finding out, it must not say that nothing got there
            return replace(page, phase=Phase.READY,
                           said=f"Can't tell whether the approval got to {self.git.remote}: {reason}")
        if by and pushed is Push.FAILED and now.digest == asked.digest:
            return replace(page, phase=Phase.APPROVED, asked=now, said=approved(now.digest))
        if by:
            return self._approved_by(page, now, by)
        if now != asked:
            return self._changed(page, now)
        return replace(page, phase=Phase.READY, said=f"Not approved: {reason}")

    @staticmethod
    def _approved_by(page: Page, asked: Request, by) -> Page:
        return replace(page, phase=Phase.APPROVED, asked=asked, said=f"{one_line(by)} already approved {asked.digest}")

    @staticmethod
    def _changed(page: Page, asked: Request) -> Page:
        return replace(page, phase=Phase.READY, asked=asked, said="This changed while you read it, so nothing was"
                                                                  " approved. Read it again from the top")
