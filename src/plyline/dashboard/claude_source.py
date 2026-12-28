"""Claude Code's subagents, read from the transcripts it keeps on this machine

The format isn't documented, so anything that doesn't fit is skipped rather than raised, and Snapshot.problem tells
"nothing could be read" from "no agents". Nothing is ever written. Call read() again and again on one ClaudeSource:
it keeps its place in every file and parses only what was added."""
import enum
import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from ..wait_status import one_line
from .places import Places
from .sessions import Sessions
from .transcript import Meta, Transcript, parse, signature

RECENT = 24 * 3600
_TRANSCRIPT = re.compile(r"agent-(.+)\.jsonl")


class State(enum.Enum):
    RUNNING = "running"
    FINISHED = "finished"
    SESSION_GONE = "session gone"  # it never finished, and the process that ran it has ended
    STOPPED = "stopped"  # by the person or the agent that started it, which leaves its session running
    UNKNOWN = "unknown"  # can't tell whether it still runs; last_active is the only hint


@dataclass(frozen=True)
class Agent:
    """Times are seconds since the epoch. All text is one line without control characters, but it may still hold
    markup, such as [red], that a screen has to escape"""
    id: str
    session: str
    kind: str
    description: str
    model: str
    started: Optional[float]
    last_active: Optional[float]
    action: str
    state: State
    branch: Optional[str]  # None: can't tell, unless elsewhere says it works in another repo
    elsewhere: bool


@dataclass(frozen=True)
class Snapshot:
    agents: Tuple[Agent, ...]
    problem: Optional[str]  # why no agent could be read; None when there simply are none
    skipped: int  # transcripts, and folders of them, that couldn't be read or understood


class ClaudeSource:
    """The subagents of every Claude Code session on this machine, seen from one repo

    common_dir and worktrees_dir are what Git.common_dir() and Git.worktrees_dir() give for the repo. An agent is
    listed when its last action is at most `recent` seconds old, or when it hasn't finished, wasn't stopped and its
    session may still run."""

    def __init__(self, common_dir, worktrees_dir, config=None, recent=RECENT):
        self.config = Path(config or os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"))
        self.recent = recent
        self.places = Places(common_dir, worktrees_dir)
        self.transcripts = {}
        self.metas = {}

    def read(self, branches, now=None):
        """A Snapshot of the agents, with each one's branch out of the given ones. Never raises for what it finds in
        Claude Code's files"""
        now = time.time() if now is None else now
        try:
            files, failed = self._files()
        except OSError as error:
            return Snapshot((), f"can't read {one_line(str(self.config / 'projects'))}: {error.strerror}", 0)
        self.transcripts = {path: seen for path, seen in self.transcripts.items() if path in files}
        self.metas = {path: seen for path, seen in self.metas.items() if path in files}
        sessions = Sessions(self.config / "sessions")
        groups = {}
        for path, (agent, session, _) in files.items():
            groups.setdefault(agent, []).append((path, session))

        shown = {}
        for agent, copies in groups.items():
            # A file is written no earlier than its last record, so an old file can't hold a recent action
            recent = any(now - files[path][2].st_mtime <= self.recent for path, _ in copies)
            if recent or any(sessions.may_run(session) and self._meta(path).unfinished for path, session in copies):
                found = self._newest(copies, files, sessions, failed)
                if found and self._listed(*found, sessions, now):
                    shown[agent] = found

        at = self._branches(shown, groups, files, sessions, branches)
        agents = [self._agent(*shown[agent], *at[agent], sessions, now) for agent in shown]
        agents.sort(key=lambda agent: (agent.started or now, agent.id))
        problem = None
        if failed and not shown:
            problem = f"can't read or understand any recent agent record in {one_line(str(self.config))}"
        return Snapshot(tuple(agents), problem, len(failed))

    def _files(self):
        """{path: (agent, session, its stat)} of every transcript, and the set of paths that couldn't be read. Raises
        OSError when there is no folder of projects to read"""
        files = {}
        failed = set()
        with os.scandir(self.config / "projects") as projects:
            sessions = [Path(session) for project in projects for session in _listing(project, failed)]
        for session in sessions:
            # Remote Control keeps copies of its own
            copies = [Path(copy) / "subagents" for copy in _listing(session / "remote-control", failed)]
            for folder in [session / "subagents", *copies]:
                for entry in _listing(folder, failed):
                    match = _TRANSCRIPT.fullmatch(entry.name)
                    if not match:
                        continue
                    try:
                        # Not entry.stat(): on Windows its times can be out of date and its st_ino is always 0
                        status = os.stat(entry.path)
                    except FileNotFoundError:
                        continue
                    except OSError:
                        failed.add(entry.path)
                        continue
                    if stat.S_ISREG(status.st_mode):
                        files[entry.path] = match[1], session.name, status
        return files, failed

    def _newest(self, copies, files, sessions, failed):
        """(transcript, meta) of the copy with the newest record, or None. The same agent shows up under several
        sessions once one is resumed or forked"""
        read = []
        for path, session in copies:
            transcript = self.transcripts.get(path)
            if transcript is None:
                transcript = self.transcripts[path] = Transcript(path, files[path][0], session)
            try:
                transcript.update(files[path][2], self.places)
            except FileNotFoundError:
                continue
            except OSError:
                failed.add(path)
                continue
            if transcript.understood:
                read.append(transcript)
            else:
                failed.add(path)
        if not read:
            return None
        best = max(read, key=lambda transcript: (
            transcript.last_active or 0, self._meta(transcript.path).found, sessions.may_run(transcript.session),
            transcript.records))
        # A Remote Control copy has no meta file; the one of the same session is about the same run
        same = [best.path, *(path for path, session in copies if session == best.session)]
        meta = next((meta for meta in map(self._meta, same) if meta.found), None)
        if meta is None:
            others = [other for other in read if self._meta(other.path).found]
            if not others:
                return best, Meta()
            other = max(others, key=lambda transcript: transcript.last_active or 0)
            meta = self._meta(other.path)
            if (best.last_active or 0) > (other.last_active or 0):
                # The agent went on in this session, so whether it finished in the other one says nothing
                meta = meta.without_state()
        return best, meta

    def _meta(self, path):
        """The meta file next to a transcript, read again only once it changes"""
        name = path[:-len(".jsonl")] + ".meta.json"
        try:
            current = signature(os.stat(name))
            seen = self.metas.get(path)
            if seen is None or seen[0] != current:
                with open(name, "rb") as file:
                    seen = self.metas[path] = current, Meta(parse(file.read()))
            return seen[1]
        except OSError:
            return Meta()

    def _listed(self, transcript, meta, sessions, now):
        if transcript.last_active is None or now - transcript.last_active <= self.recent:
            return True
        return meta.unfinished and self._state(transcript, meta, sessions, now) not in (State.STOPPED,
                                                                                        State.SESSION_GONE)

    def _judge(self, transcript, branches):
        return self.places.judge(transcript.used, transcript.inherited, branches)

    def _branches(self, shown, groups, files, sessions, branches):
        """{agent: (its branch or None, whether it works in another repo)}

        One that never went to a branch's worktree, such as a reviewer, gets the branch of the agents that started
        before it in the same session with the same task number in their descriptions, if there is exactly one such
        branch. That includes one that spends most of its time in another repo to compare the two."""
        at = {}
        known = {}
        for agent, (transcript, meta) in shown.items():
            verdict = self._judge(transcript, branches)
            at[agent] = verdict.branch, verdict.elsewhere
            if verdict.branch or (verdict.elsewhere and not verdict.here):
                continue
            found = []
            for number in meta.numbers:
                key = transcript.session, number
                if key not in known:
                    known[key] = self._with_number(*key, groups, files, sessions, branches)
                found.append(self._one_branch(known[key], transcript.started))
            if found and found[0] and len(set(found)) == 1:
                at[agent] = found[0], False
        return at

    def _with_number(self, session, number, groups, files, sessions, branches):
        """[(start, verdict)] of a session's agents with this task number, including those too old to be listed"""
        found = []
        for copies in groups.values():
            if any(owner == session and number in self._meta(path).numbers for path, owner in copies):
                newest = self._newest(copies, files, sessions, set())
                if newest and newest[0].started is not None:
                    found.append((newest[0].started, self._judge(newest[0], branches)))
        return found

    @staticmethod
    def _one_branch(found, before):
        # A later agent can belong to the next plan, which counts its tasks from 1 again
        verdicts = [verdict for started, verdict in found if before is None or started < before]
        # The session has a task with this number in another repo too, and nothing tells which one is meant
        if any(verdict.elsewhere and not verdict.here for verdict in verdicts):
            return None
        names = {verdict.branch for verdict in verdicts if verdict.branch}
        return names.pop() if len(names) == 1 else None

    @staticmethod
    def _state(transcript, meta, sessions, now):
        if meta.finished:
            return State.FINISHED
        if transcript.interrupted:
            return State.STOPPED
        running = sessions.runs(transcript.session, transcript.last_active, now) if meta.state_known else None
        return {True: State.RUNNING, False: State.SESSION_GONE, None: State.UNKNOWN}[running]

    def _agent(self, transcript, meta, branch, elsewhere, sessions, now):
        return Agent(one_line(transcript.agent), one_line(transcript.session), meta.kind, meta.description, meta.model,
                     transcript.started, transcript.last_active, transcript.action,
                     self._state(transcript, meta, sessions, now), branch, elsewhere)


def _listing(folder, failed):
    """A folder's entries, or nothing when there is no such folder. One that can't be read is added to failed"""
    try:
        with os.scandir(folder) as entries:
            return list(entries)
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        failed.add(os.fspath(folder))
        return []
