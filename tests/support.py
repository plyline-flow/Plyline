"""Shared setup for the tests of the plyline package: real git, a bare repo as the remote, nothing on the network."""
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
PYTHON = sys.executable
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
# release/candidate.py names an installed plyline here, so the tests also cover the package as users get it:
# the console script, the rules shipped as package data, and only the files the wheel holds
INSTALLED = os.environ.get("PLYLINE_EXECUTABLE")
# The integration branch, left to the default so every test also checks it
BASE = "plyline/beta"

# Fails while a file named FAIL exists, sleeps as many seconds as a file named SLOW says, and imports every feature_*.py
# so that two branches can work alone and break together
CHECK = '''import glob, importlib, os, sys, time
sys.path.insert(0, os.getcwd())
if os.path.exists("SLOW"):
    time.sleep(float(open("SLOW").read()))
if os.path.exists("FAIL"):
    print("FAIL is there")
    sys.exit(1)
for path in sorted(glob.glob("feature_*.py")):
    importlib.import_module(path[:-3]).main()
print("all good")
'''
TESTS = ("import unittest\n\n\nclass LibTest(unittest.TestCase):\n"
         + "".join(f"    def test_{n}(self):\n        self.assertEqual(1, 1)\n\n" for n in ("one", "two", "three")))
JS_TESTS = "".join(f'it("{n}", () => {{\n  expect(1).toBe(1)\n}})\n\n' for n in ("adds", "subtracts"))
CORE = "import lib\ndef main():\n    assert lib.f() == 1, 'lib.f() changed'\n"
SEED = {"lib.py": "def f(): return 1\n", "feature_core.py": CORE, "check.py": CHECK, ".gitignore": ".venv/\n", "test_lib.py": TESTS,
        "web/sum.test.js": JS_TESTS}
CHECK_COMMAND = f'"{PYTHON}" check.py'
# Tests see git as a fresh CI runner does, without the identity or settings of whoever runs them
_EMPTY_CONFIG = Path(tempfile.mkdtemp(prefix="plyline-gitconfig-")) / "config"
_EMPTY_CONFIG.write_text("")
os.environ["GIT_CONFIG_GLOBAL"] = str(_EMPTY_CONFIG)
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
# list and start look for a newer plyline: here they find none at once, without the network, and keep that in a cache
# of the tests' own instead of the user's
_CACHE = Path(tempfile.mkdtemp(prefix="plyline-cache-"))
os.environ["XDG_CACHE_HOME"] = os.environ["LOCALAPPDATA"] = str(_CACHE)
os.environ["PLYLINE_UPDATE_URL"] = (_CACHE / "no-pypi.json").as_uri()

# Short enough for the tests to run quickly, long enough for a slow Windows runner to renew the lock in time
FAST = {"plyline.every": "0.2", "plyline.turn": "4", "plyline.timeout": "120"}


def _remove_read_only(func, path, _):
    # git marks its object files read-only, and Windows won't delete read-only files
    os.chmod(path, stat.S_IWRITE)
    func(path)


class Result:
    def __init__(self, code, out):
        self.code, self.out = code, out

    def __repr__(self):
        return f"exit {self.code}\n{self.out}"


def plyline_command(*args):
    """The command that runs plyline with the given arguments, and its environment"""
    environ = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if INSTALLED:
        return [INSTALLED, *args], environ
    return [PYTHON, "-m", "plyline", *args], {**environ, "PYTHONPATH": str(SRC)}


def _put_on_path():
    """git runs the pre-commit hook init installs, and the hook runs whichever plyline is on PATH: here, the one under
    test, never one the person running the tests has installed"""
    folder = Path(tempfile.mkdtemp(prefix="plyline-bin-"))
    command, environ = plyline_command()
    # Forward slashes and single quotes, since the sh that runs hooks on Windows reads a backslash as an escape
    words = " ".join(f"'{Path(word).as_posix() if i == 0 else word}'" for i, word in enumerate(command))
    path = f"export PYTHONPATH='{SRC.as_posix()}'\n" if "PYTHONPATH" in environ and not INSTALLED else ""
    with open(folder / "plyline", "w", newline="\n") as launcher:
        launcher.write(f"#!/bin/sh\n{path}exec {words} \"$@\"\n")
    os.chmod(folder / "plyline", 0o755)
    os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ['PATH']}"
    return folder


# Where the plyline under test is on PATH; shutil.which can't find it on Windows, which looks only at PATHEXT names
PLYLINE_ON_PATH = _put_on_path()


def git(cwd, *args, check=True, env=None):
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                            env={**os.environ, **(env or {})})
    if check and result.returncode:
        raise AssertionError(f"git {' '.join(args)} failed in {cwd}:\n{result.stderr}")
    return result.stdout.strip()


def identify(path, name="agent"):
    git(path, "config", "user.name", name)
    git(path, "config", "user.email", f"{name}@example.invalid")


def write(path, files, message):
    """Writes or, for None, deletes the files, and commits them"""
    for name, text in files.items():
        target = Path(path) / name
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", message)
    return git(path, "rev-parse", "HEAD")


class PlylineTest(unittest.TestCase):
    """A remote with the integration branch on it, and helpers to run plyline in clones and worktrees of it"""
    SELF = False  # True: no remote, everything happens in one repo with plyline.remote set to "."

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="plyline-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, onerror=_remove_read_only)
        self.remote = self.tmp / "remote.git"
        seed = self.tmp / "seed"
        git(self.tmp, "init", "-q", "-b", "main", str(seed))
        identify(seed, "seed")
        write(seed, SEED, "seed")
        git(seed, "branch", BASE)
        if self.SELF:
            # The person's own repo: main checked out, the integration branch only a branch, agents in worktrees of it
            self.main = seed
            self.configure(self.main, {"plyline.remote": "."})
        else:
            git(self.tmp, "clone", "-q", "--bare", str(seed), str(self.remote))
            self.main = self.clone("main")

    def configure(self, path, extra=None):
        settings = {"plyline.check": CHECK_COMMAND, **FAST, **(extra or {})}
        for key, value in settings.items():
            git(path, "config", key, value)

    def clone(self, name, extra=None):
        """Another machine: its own clone of the remote, with plyline set up"""
        path = self.tmp / name
        git(self.tmp, "clone", "-q", str(self.remote), str(path))
        identify(path, name)
        self.configure(path, extra)
        return path

    def plyline(self, cwd, *args, env=None, input=None, timeout=300):
        command, environ = plyline_command(*args)
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True,
                                env={**environ, **(env or {})}, input=input, timeout=timeout)
        return Result(result.returncode, result.stdout + result.stderr)

    def approve(self, cwd, branch, answer="y"):
        """A person runs plyline approve at a terminal and answers, or with answer=None presses Ctrl-D; there is no
        pseudo terminal on Windows"""
        master, slave = os.openpty()
        command, environ = plyline_command("approve", branch)
        process = subprocess.Popen(command, cwd=cwd, env=environ, stdin=slave,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        os.close(slave)
        os.write(master, b"\x04" if answer is None else f"{answer}\n".encode())
        out, _ = process.communicate(timeout=120)
        os.close(master)
        return Result(process.returncode, out)

    def assertExit(self, result, code, text=None):
        self.assertEqual(result.code, code, result)
        if text is not None:
            self.assertIn(text, result.out, result)

    def start(self, branch, files=None, where=None, title=None, base=None):
        """Starts a task from the given clone (main by default), commits the files in its worktree and pushes them"""
        result = self.plyline(where or self.main, "start", branch, title or f"Task {branch}", f"scope of {branch}",
                              *(["--base", base] if base else []))
        self.assertExit(result, 0)
        worktree = Path(result.out.split("Worktree: ")[1].splitlines()[0])
        identify(worktree, branch.replace("/", "-"))
        if files:
            write(worktree, files, f"work of {branch}")
            self.push(worktree)
        return worktree

    def push(self, worktree):
        if not self.SELF:
            git(worktree, "push", "-q", "origin", "HEAD")

    @property
    def beta(self):
        """The integration branch as the clone the person works in names it"""
        return BASE if self.SELF else f"origin/{BASE}"

    @property
    def store(self):
        """Where the refs live: the bare remote, or the person's repo itself"""
        return self.main if self.SELF else self.remote

    def refs(self, prefix=""):
        out = git(self.store, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split() for line in out.splitlines() if line.startswith(prefix))

    def sha(self, ref):
        return self.refs().get(ref)

    def merges(self, since):
        """The first-parent commits the integration branch gained since the given commit, oldest first"""
        return git(self.store, "rev-list", "--reverse", "--first-parent", f"{since}..{BASE}").split()

    def assertBaseSound(self, since, merged):
        """The integration branch gained one merge commit per task that merged, each passes the check, and no lock is left"""
        commits = self.merges(since)
        self.assertEqual(len(commits), merged, commits)
        probe = self.tmp / "probe"
        if not probe.exists():
            git(self.store, "worktree", "add", "-q", "--detach", str(probe), BASE)
        for sha in commits:
            git(probe, "checkout", "-q", "--detach", "--force", sha)
            git(probe, "clean", "-fdxq")
            (probe / "SLOW").unlink(missing_ok=True)  # wait already sat through it
            ok = subprocess.run([PYTHON, "check.py"], cwd=probe, capture_output=True,
                                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}).returncode == 0
            self.assertTrue(ok, f"{BASE} commit {sha} fails the check")
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def concurrently(self, jobs):
        """Runs {name: function} at once and returns {name: result}"""
        results = {}
        threads = [threading.Thread(target=lambda n=n, f=f: results.__setitem__(n, f())) for n, f in jobs.items()]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return results


class LockHolder:
    """Someone else holding the integration branch's lock: renews it like a live wait does, or not at all like a dead one"""

    def __init__(self, store, base=BASE, renew=True, date=None):
        self.store, self.ref = store, f"refs/plyline/lock/{base}"
        # The holder is another process on another machine; it writes into the remote with an identity of its own
        self.env = {"GIT_AUTHOR_NAME": "someone-else", "GIT_AUTHOR_EMAIL": "someone-else@example.invalid",
                    "GIT_COMMITTER_NAME": "someone-else", "GIT_COMMITTER_EMAIL": "someone-else@example.invalid"}
        if date:
            self.env.update(GIT_COMMITTER_DATE=date, GIT_AUTHOR_DATE=date)
        self.renew = renew
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run)

    def _note(self, n):
        return git(self.store, "commit-tree", EMPTY_TREE, "-m", f"lock: someone-else {n}", env=self.env)

    def __enter__(self):
        git(self.store, "update-ref", self.ref, self._note(0))
        self.thread.start()
        return self

    def _run(self):
        n = 0
        while not self.stop.wait(0.5):
            if self.renew:
                n += 1
                git(self.store, "update-ref", self.ref, self._note(n))

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()
        git(self.store, "update-ref", "-d", self.ref, check=False)
