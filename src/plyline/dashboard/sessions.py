"""Which Claude Code sessions still run, from sessions/<pid>.json, which Claude Code removes when it ends normally"""
import os
import sys
from pathlib import Path

from .transcript import parse

# An agent this fresh isn't called gone because its session has no file: something must be writing the transcript
JUST_ACTIVE = 120


def _here():
    """This process's machine and pid namespace, the way Claude Code writes them in a session file"""
    try:
        machine = Path("/etc/machine-id").read_text().strip()
        return f"linux:{machine}:{os.readlink('/proc/self/ns/pid')}"
    except (OSError, ValueError):
        return None


def _alive(session):
    """Whether the process in a session file still runs, or None when that can't be told"""
    pid = session.get("pid")
    if type(pid) is not int or not 0 < pid < 2 ** 31:
        return None
    if sys.platform == "win32":
        return None  # os.kill(pid, 0) would end the process there
    domain = session.get("pidDomain")
    if isinstance(domain, str) and domain.startswith("linux:") and domain != _here():
        return None
    if sys.platform.startswith("linux"):
        try:
            # The second field is the program's name in parentheses, which can hold spaces and parentheses itself
            fields = Path(f"/proc/{pid}/stat").read_text(errors="replace").rpartition(")")[2].split()
        except (FileNotFoundError, ProcessLookupError):
            return False
        except OSError:
            return None
        if len(fields) < 20:
            return None
        # A file left behind can name a pid that another process has by now
        started = session.get("procStart")
        return fields[0] not in "ZX" and (not isinstance(started, str) or started == fields[19])
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return None
    return True


class Sessions:
    def __init__(self, folder):
        self.complete = True  # whether a session without a file is known to have ended
        self.found = {}
        try:
            paths = [path for path in folder.iterdir() if path.suffix == ".json"]
        except OSError:
            self.complete = False
            paths = []
        for path in paths:
            try:
                session = parse(path.read_bytes())
            except FileNotFoundError:
                continue
            except OSError:
                session = None
            if session is None or not isinstance(session.get("sessionId"), str):
                self.complete = False
                continue
            self.found.setdefault(session["sessionId"], []).append((_alive(session), session.get("startedAt")))

    def may_run(self, session):
        return any(alive is not False for alive, _ in self.found.get(session, ()))

    def runs(self, session, last_active, now):
        """Whether an agent that hasn't finished still runs in this session, or None when that can't be told"""
        files = self.found.get(session, ())
        since = [started for alive, started in files if alive]
        if since:
            # A resumed session is a new process, and the agents of the one before it ended with that
            return last_active is None or not all(
                isinstance(started, (int, float)) and started / 1000 > last_active for started in since)
        if not self.complete or any(alive is None for alive, _ in files):
            return None
        if not files and last_active is not None and now - last_active < JUST_ACTIVE:
            return None
        return False
