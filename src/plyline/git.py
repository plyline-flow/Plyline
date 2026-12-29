"""Running git, and the few remote operations everything else is built from"""
import enum
import functools
import os
import re
import subprocess
import time
from pathlib import Path

from .errors import Stop

# git's well-known empty tree: notes such as task records and locks are commits that carry no files
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
# rev-parse --path-format needs it; an older git prints the option back instead of failing, which garbles the path
OLDEST = (2, 31)
# Seconds a git that is told to stop gets for removing its lock files, before it is killed
END_LIMIT = 5
# Any git that changes a setting puts a new config file in the old one's place, and on Windows no other git can read it
# in that moment
CONFIG_TRIES = 5
CONFIG_PAUSE = 0.02
UNREAD_CONFIG = r"warning: unable to access '.*': .*\n"
# In git's own words, which Git for Windows, the only one this happens to, doesn't translate
ENDED_BY_CONFIG = re.compile(f"(?:{UNREAD_CONFIG})*"
                             r"fatal: unknown error occurred while reading the configuration files\n?")


class GitError(Exception):
    """A git command failed in a way the caller can't act on; the wait ends with 8"""


class Push(enum.Enum):
    OK = "ok"
    REJECTED = "rejected"  # a lease didn't hold or the remote refused a ref: someone else moved it
    FAILED = "failed"  # the remote couldn't be reached; whether anything changed is unknown


def as_text(printed, keep_cr=False):
    """What git printed. Bytes that aren't UTF-8 become surrogates, which UTF-8 never holds, so that no two of
    them read the same and not_utf_8 can tell. keep_cr leaves the line ends as they are, for text where a line that a
    lone CR seems to start would mislead whoever reads it"""
    text = printed.decode("utf-8", "surrogateescape")
    return text if keep_cr else text.replace("\r\n", "\n").replace("\r", "\n")


def not_utf_8(text):
    return bool(re.search("[\udc80-\udcff]", text))


def _end(process):
    process.terminate()
    try:
        process.wait(END_LIMIT)
    except subprocess.TimeoutExpired:
        pass
    finally:
        process.kill()


def _missed_config(args, result):
    """Whether git couldn't read a config file and did nothing, so that it can run again"""
    if args[0] == "config" and any(arg.startswith("--get") for arg in args):
        # This one goes on without the file, as though the settings in it weren't there
        return bool(re.search(UNREAD_CONFIG, result.stderr))
    # It runs other gits, and when one of those ends like this the branch can be there already
    if args[:2] == ("worktree", "add"):
        return False
    # A git that had begun, such as a push whose pack-objects ended like this, says more than that
    return result.returncode == 128 and not result.stdout and bool(ENDED_BY_CONFIG.fullmatch(result.stderr))


class Git:
    def __init__(self, cwd, remote="origin", options=(), inherited=()):
        self.cwd = str(cwd)
        self.remote = remote
        self.options = options  # what each git gets before its command, such as -c and a setting
        self.inherited = inherited  # file descriptors that each git, and whatever it starts, keeps open

    def run(self, *args, check=True, env=None, keep_cr=False):
        result = self._run_once(args, env, keep_cr)
        for _ in range(CONFIG_TRIES - 1):
            if not _missed_config(args, result):
                break
            time.sleep(CONFIG_PAUSE)
            result = self._run_once(args, env, keep_cr)
        if check and result.returncode:
            raise GitError(f"git {' '.join(args)} failed:\n{result.stderr.strip()}")
        return result

    def _run_once(self, args, env, keep_cr):
        with subprocess.Popen(["git", *self.options, *args], cwd=self.cwd, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env={**os.environ, **env} if env else None,
                              pass_fds=self.inherited) as process:
            try:
                out, err = process.communicate()
            except BaseException:
                # subprocess.run would kill git here, and a killed git leaves its lock files behind
                _end(process)
                raise
        return subprocess.CompletedProcess(process.args, process.returncode, as_text(out, keep_cr), as_text(err))

    def out(self, *args):
        return self.run(*args).stdout.strip()

    def ok(self, *args):
        return self.run(*args, check=False).returncode == 0

    def require_version(self):
        version = self.out("--version")  # such as "git version 2.39.5 (Apple Git-154)" or "git version 2.47.1.windows.1"
        match = re.search(r"(\d+)\.(\d+)", version)
        if match and tuple(map(int, match.groups())) < OLDEST:
            raise Stop(8, f"plyline needs git {'.'.join(map(str, OLDEST))} or later; this is {version}")

    @property
    def local(self):
        """Whether the refs live in this repo itself, with no remote in between"""
        return self.remote == "."

    def missing_remote(self):
        """Whether the remote is a plain name that this repo has no remote of, rather than a URL or path git can't reach"""
        return bool(re.fullmatch(r"[\w.-]+", self.remote)) and self.remote not in self.out("remote").splitlines()

    def remote_refs(self, *patterns):
        """{ref: sha} on the remote; ls-remote, so nothing local such as FETCH_HEAD is written or read"""
        result = self.run("ls-remote", self.remote, *patterns, check=False)
        if result.returncode:
            reason = f"can't read {self.remote}:\n{result.stderr.strip()}"
            if self.missing_remote():
                reason += (f"\nThere is no remote named {self.remote}. Add it with git remote add {self.remote} <url>,"
                           " or run plyline init --remote . for a repo without a remote.")
            raise GitError(reason)
        return {ref: sha for sha, ref in (line.split("\t") for line in result.stdout.splitlines())}

    def remote_sha(self, ref):
        return self.remote_refs(ref).get(ref)

    def fetch(self, *refs):
        """Brings the refs' objects over without touching any ref or FETCH_HEAD, which other worktrees share"""
        if self.local or not refs:
            return True
        return self.ok("fetch", "-q", "--no-write-fetch-head", "--no-tags", "--refmap=", self.remote, *refs)

    def has(self, sha):
        return self.ok("cat-file", "-e", f"{sha}^{{commit}}")

    def push(self, *refspecs, leases=()):
        """One atomic push; each lease is (ref, expected sha), None meaning the ref must not exist yet"""
        return self.push_with_reason(*refspecs, leases=leases)[0]

    def push_with_reason(self, *refspecs, leases=()):
        """push, along with what git and the remote said when it didn't go through"""
        args = ["push", "--porcelain", "--atomic", "--no-verify",
                *[f"--force-with-lease={ref}:{sha or ''}" for ref, sha in leases], self.remote, *refspecs]
        result = self.run(*args, check=False)
        if result.returncode == 0:
            return Push.OK, ""
        # --porcelain marks a ref the remote turned down with "!"; without such a line the push never got there
        refused = [line.replace("\t", " ") for line in result.stdout.splitlines() if line.startswith("!")]
        # git pads the remote's lines with spaces to wipe its progress output
        reason = "\n".join(refused + [line.rstrip() for line in result.stderr.strip().splitlines()])
        return (Push.REJECTED if refused else Push.FAILED), reason

    def note(self, message, parent=None):
        """A commit with no files whose message is the data"""
        return self.out("commit-tree", EMPTY_TREE, "-m", message, *(["-p", parent] if parent else []))

    def message(self, sha):
        return self.out("log", "-1", "--format=%B", sha)

    def commit_time(self, sha):
        return int(self.out("log", "-1", "--format=%ct", sha))

    def is_ancestor(self, older, newer):
        return self.ok("merge-base", "--is-ancestor", older, newer)

    def config(self, key, default=None):
        result = self.run("config", "--get", key, check=False)
        return result.stdout.strip() if result.returncode == 0 else default

    def config_all(self, key):
        return self.run("config", "--get-all", key, check=False).stdout.splitlines()

    @functools.cached_property
    def at_root(self):
        """The options and the environment that have git run at the root of the worktree"""
        up = self.out("rev-parse", "--show-cdup")
        if not up:
            return (), {}
        # A repo that variables name can count from the folder git starts in, which is another one then
        return ("-C", up), {"GIT_DIR": self.out("rev-parse", "--absolute-git-dir"), "GIT_WORK_TREE": "."}

    def common_dir(self):
        """The repo's .git, shared by all its worktrees"""
        return self.out("rev-parse", "--path-format=absolute", "--git-common-dir")

    def worktrees_dir(self):
        """Next to the repo, as <repo>-worktrees"""
        common = Path(self.common_dir())
        # The folder above a bare repo or a submodule's git directory can hold other repos too, so it can't name this one
        repo = common.parent if common.name == ".git" else common
        return repo.with_name(f"{repo.name}-worktrees")

    def main_checkout(self):
        """The checkout the repo's other worktrees come from, or None for a repo without one, such as a bare one"""
        common = Path(self.common_dir())
        if common.name == ".git":
            return common.parent
        # git keeps a submodule's checkout here, relative to its git directory
        checkout = self.config("core.worktree")
        return (common / checkout).resolve() if checkout else None

    def current_branch(self):
        result = self.run("symbolic-ref", "-q", "--short", "HEAD", check=False)
        return result.stdout.strip() or None

    def checked_out(self):
        """The branches some worktree of this repo has checked out"""
        lines = self.out("worktree", "list", "--porcelain").splitlines()
        return {line[len("branch refs/heads/"):] for line in lines if line.startswith("branch refs/heads/")}
