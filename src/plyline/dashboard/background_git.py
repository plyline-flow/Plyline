"""git for a screen: nobody can answer a prompt or stop a command that hangs, so neither may ever happen"""
import contextlib
import os
import re
import shlex
import signal
import subprocess
import sys
import threading

from ..git import Git, GitError, as_text

TIMEOUT = 30
# The first look at a repo can have many commits to bring over, and one that is cut off begins again from nothing
FETCH_TIMEOUT = 120
# Seconds a push that is told to stop gets for removing its lock files, before it is killed
END_LIMIT = 1
ENVIRONMENT = {
    "GIT_TERMINAL_PROMPT": "0",
    # Empty, so that git doesn't go on to core.askPass and SSH_ASKPASS
    "GIT_ASKPASS": "",
    "SSH_ASKPASS_REQUIRE": "never",
    "GCM_INTERACTIVE": "never",  # Git Credential Manager would open a window at each look
    "GIT_OPTIONAL_LOCKS": "0",
}
# After a fetch git may clean up in the background, which also removes the records of worktrees whose folder is gone,
# fetch submodules, which moves refs in those, and write the commit graph
READ_ONLY = ("-c", "gc.auto=0", "-c", "maintenance.auto=false", "-c", "fetch.recurseSubmodules=false",
             "-c", "fetch.writeCommitGraph=false")
BATCH = "-o BatchMode=yes"


def batch_ssh(command):
    """The ssh command with an option that keeps it from asking, or None for one that can't be told to take it"""
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    program = re.split(r"[/\\]", words[0])[-1].lower() if words else ""
    # git hands the command to a shell, where the option would end up behind any of these
    if program not in ("ssh", "ssh.exe") or re.search(r"[;&|<>#\n]", command):
        return None
    return f"{command} {BATCH}"


def _end(process, pushes):
    """Stops the command along with what it started, such as ssh. A push that is killed outright can leave the lock
    file of a ref behind, which keeps out every later one; Windows has no other way to stop it"""
    if sys.platform == "win32":
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        process.kill()
    else:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            if pushes:
                os.killpg(process.pid, signal.SIGTERM)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    process.wait(END_LIMIT)
            os.killpg(process.pid, signal.SIGKILL)


class BackgroundGit(Git):
    """Ends a command that takes too long, which raises GitError, and all commands once close() is called"""

    def __init__(self, cwd, remote="origin", timeout=TIMEOUT, fetch_timeout=FETCH_TIMEOUT):
        super().__init__(cwd, remote)
        self.timeout, self.fetch_timeout = timeout, fetch_timeout
        self._changing = threading.Lock()
        self._running = {}  # {process: whether it pushes}
        self._closed = False
        self._ssh = None

    def run(self, *args, check=True, env=None, keep_cr=False):
        if self._ssh is None:
            self._ssh = self._ssh_environment()
        return self._run(args, check, {**self._ssh, **(env or {})}, keep_cr)

    def _ssh_environment(self):
        if self.local:
            return {}
        command = os.environ.get("GIT_SSH_COMMAND") or self._run(
            ("config", "--get", "core.sshCommand"), False, {}).stdout.strip()
        if not command and os.environ.get("GIT_SSH"):
            return {}
        batch = batch_ssh(command or "ssh")
        return {"GIT_SSH_COMMAND": batch} if batch else {}

    def _run(self, args, check, env, keep_cr=False):
        # Without a terminal of its own, ssh can't ask there for a password either
        apart = ({"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32"
                 else {"start_new_session": True})
        timeout = self.fetch_timeout if args[0] == "fetch" else self.timeout
        pushes = args[0] == "push"
        with self._changing:
            if self._closed:
                raise GitError("the dashboard is closing")
            process = subprocess.Popen(
                ["git", *READ_ONLY, *args], cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env={**os.environ, **ENVIRONMENT, **env}, **apart)
            self._running[process] = pushes
        try:
            out, err = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _end(process, pushes)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.communicate(timeout=1)
            raise GitError(f"git {args[0]} gave no answer for {timeout:g}s, so it was stopped")
        finally:
            with self._changing:
                del self._running[process]
        out, err = as_text(out, keep_cr), as_text(err)
        if check and process.returncode:
            raise GitError(f"git {' '.join(args)} failed:\n{err.strip()}")
        return subprocess.CompletedProcess(args, process.returncode, out, err)

    def close(self):
        with self._changing:
            self._closed = True
            running = dict(self._running)
        for process, pushes in running.items():
            _end(process, pushes)
