"""The wait history of every clone that shares it, one ref per clone under refs/plyline/history/ on the remote.

wait_history's files stay the source: a ref holds a copy of them, sent after a wait while plyline.shareHistory is on. A
copy that doesn't get through is made up for by the next, and by then the task has merged or not, whatever comes of it.
"""
import contextlib
import json
import uuid
from pathlib import Path

from . import wait_history
from .git import Git, GitError, Push

HISTORY = "refs/plyline/history/"
# Seconds a wait stays for another one of this clone that is sending the history
SEND_LIMIT = 30
READ_TRIES = 3


def _folder(git: Git):
    return Path(git.common_dir()) / "plyline"


def _load(folder):
    """This clone's id, None before it first shared, and the commits it may have put on its ref last"""
    try:
        data = json.loads((folder / "history.shared").read_text(encoding="utf-8"))
        return str(data["id"]), list(data["made"])
    except (OSError, ValueError, KeyError, TypeError):
        return None, []


def _copy(git: Git, folder):
    """A commit that holds the history files. It has no parent, so the remote can let go of the copies before it"""
    index = {"GIT_INDEX_FILE": str(folder / "history.index")}
    Path(index["GIT_INDEX_FILE"]).unlink(missing_ok=True)
    try:
        for path in wait_history.files(folder.parent):
            if path.exists():
                blob = git.out("hash-object", "-w", "--no-filters", "--", str(path))
                git.run("update-index", "--add", "--cacheinfo", f"100644,{blob},{path.name}", env=index)
        tree = git.run("write-tree", env=index).stdout.strip()
    finally:
        with contextlib.suppress(OSError):
            Path(index["GIT_INDEX_FILE"]).unlink(missing_ok=True)
    return git.out("commit-tree", tree, "-m", "plyline wait history")


def share(git: Git):
    """Raises GitError or OSError when the remote didn't get it"""
    folder = _folder(git)
    # One at a time, so that no copy made earlier takes the place of a later one
    with wait_history.locked(folder / "share.lock", SEND_LIMIT):
        clone, made = _load(folder)
        there = git.remote_sha(f"{HISTORY}{clone}") if clone else None
        if clone is None or (there and there not in made):
            # A copy of this repo's folder, .git included, has the same id: each needs a ref of its own
            clone, there = uuid.uuid4().hex, None
        commit = _copy(git, folder)
        # Written first: a push whose answer gets lost may have gone through
        (folder / "history.shared").write_text(json.dumps({"id": clone, "made": [there, commit]}), encoding="utf-8")
        ref = f"{HISTORY}{clone}"
        pushed, reason = git.push_with_reason(f"{commit}:{ref}", leases=[(ref, there)])
        if pushed is not Push.OK:
            raise GitError(f"{git.remote} didn't take {ref}:\n{reason}")


def _fetched(git: Git):
    """{clone: commit} for every history on the remote, with the commits here"""
    for _ in range(READ_TRIES):
        refs = git.remote_refs(f"{HISTORY}*")
        git.fetch(*(ref for ref, sha in refs.items() if not git.has(sha)))
        # A ref can move between the two
        if all(git.has(sha) for sha in refs.values()):
            return {ref[len(HISTORY):]: sha for ref, sha in refs.items()}
    raise GitError(f"can't fetch the wait histories from {git.remote}")


def read(git: Git, since):
    """The waits of all clones that share theirs and of this one, in the order they ended, each with the id of its
    clone. This one's have none before it first shared"""
    folder = _folder(git)
    found = {}
    for clone, sha in ({} if git.local else _fetched(git)).items():
        for path in wait_history.files(folder.parent):
            shown = git.run("show", f"{sha}:{path.name}", check=False)
            if shown.returncode == 0:
                for entry in wait_history.parse(shown.stdout, since):
                    found[entry.id] = entry._replace(clone=clone)
    own, _ = _load(folder)
    for entry in wait_history.read(folder.parent, since):
        found.setdefault(entry.id, entry._replace(clone=own))
    return sorted(found.values(), key=lambda entry: entry.end)
