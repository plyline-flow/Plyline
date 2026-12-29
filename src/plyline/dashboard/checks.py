"""How long the last checks on a base took, for the dashboard to show how far the one that runs is

The commit of a merge has the time its check began. When it landed only the reflog of the machine that pushed it knows:
where the merge was fetched, the entry has the time of that fetch, which can be hours later. So only pushes count."""
from statistics import median
from typing import Dict, Optional, Tuple

from ..deliver import fields, wait_merge
from ..git import Git, GitError
from ..overview import LOG
from ..settings import NO_CHECK

LAST = 5
# How many moves of the base are looked at for that many merges
LOOK_BACK = 50
# What git writes there after a push to a remote, and after one within the repo
PUSHES = ("update by push", "push")


class Checks:
    def __init__(self, git: Git):
        self.git = git
        self._known: Dict[str, Tuple[Optional[str], Optional[float]]] = {}

    def typical(self, base, sha) -> Optional[float]:
        """In seconds, or None without a record of any. sha is where the base is now: until it moves the answer stays"""
        if base not in self._known or self._known[base][0] != sha:
            try:
                self._known[base] = sha, self._read(base)
            except GitError:  # the tasks still show without it, and the next look asks again
                return None
        return self._known[base][1]

    def _read(self, base):
        ref = f"refs/heads/{base}" if self.git.local else f"refs/remotes/{self.git.remote}/{base}"
        found = self.git.run(*LOG, "--walk-reflogs", f"--max-count={LOOK_BACK}", "--date=unix",
                             "--format=%gd%x00%gs%x00%P%x00%ct%x00%B", ref, "--", check=False)
        took = []
        for moved, how, parents, began, message in zip(*[iter(found.stdout.split("\0"))] * 5):
            subject, _, body = message.strip().partition("\n")
            told = fields(body)
            if how not in PUSHES or not wait_merge(subject, told, parents.split()) or told["check"] == [NO_CHECK]:
                continue
            lasted = int(moved.rpartition("{")[2].rstrip("}")) - int(began)
            if lasted >= 0:  # unless the clock was set back in between
                took.append(lasted)
        return median(took[:LAST]) if took else None
