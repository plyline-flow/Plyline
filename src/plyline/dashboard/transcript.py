"""One subagent's files: the transcript, read bit by bit as it grows, and the meta file next to it"""
import json
import os
import re
from collections import Counter
from datetime import datetime

from .places import folders_used

ACTION_WIDTH = 80
# What Claude Code adds as a message of its own when an agent is stopped. Nothing else says so: the meta file stays as
# it was
_INTERRUPTIONS = ("[Request interrupted by user]", "[Request interrupted by user for tool use]")
# T6 or T15b. The numbers of acceptance criteria and use cases, AC1 and UC1, don't match: they aren't tasks
_TASK_NUMBER = re.compile(r"(?<![A-Za-z0-9-])[A-Z]\d+[a-z]?(?![A-Za-z0-9])")
# Escape sequences go as a whole; dropping only the escape character would leave "[31m" behind
_ESCAPE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?|\x1b[ -/]*[0-~]?")

# One command that only prepares for the next, or a variable set in front of one. No text matches in two ways, so a long
# command is never read over and over
_QUOTED = r"""(?:"[^"]*"|'[^']*'|`[^`]*`|\\[\s\S]|\$\([^()]*\))"""
_PREPARING = re.compile(rf"""\s*(?:
    (?:cd|ulimit|export|set|shopt)(?![^\s;&]) (?:{_QUOTED}|[^"'`\\;&|()\n])* (?:&&|;|\n|\Z)
    | [A-Za-z_][A-Za-z0-9_]*= (?:{_QUOTED}|[^"'`\\;&|()\s])* [ \t]*
      (?:&&|;|\n|\Z|(?<=[ \t])(?=[^\s|&])))""", re.VERBOSE)


def one_line(value, width=None):
    """The text as a terminal can safely show it, or "" for anything that isn't text"""
    if not isinstance(value, str):
        return ""
    # Nothing past this is ever shown, and a command can hold a whole file
    text = _ESCAPE.sub("", value[:1000])
    text = " ".join("".join(char if char.isprintable() else " " if char.isspace() else "" for char in text).split())
    return text[:width - 3] + "..." if width and len(text) > width else text


def parse(text):
    """The JSON object in the text, or None"""
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def signature(status):
    return status.st_size, status.st_mtime_ns, status.st_ino


def _seconds(value):
    if not isinstance(value, str):
        return None
    try:
        # Python 3.9 doesn't read the Z
        moment = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        return moment.timestamp() if moment.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _main_line(command):
    """The line with the first command that does something, or the first line when all only prepare"""
    start = 0
    while start < len(command):
        preparing = _PREPARING.match(command, start)
        if not preparing:
            break
        start = preparing.end()
    return next(iter((command[start:].strip() or command.strip()).splitlines()), "")


def _describe(name, given):
    name = one_line(name, ACTION_WIDTH)
    target = one_line(given.get("description"))
    if not target and isinstance(given.get("command"), str):
        target = one_line(_main_line(given["command"]))
    for key in ("file_path", "notebook_path"):
        if not target and isinstance(given.get(key), str):
            target = one_line(re.split(r"[/\\]", given[key])[-1])
    return one_line(f"{name}: {target}", ACTION_WIDTH) if target else name


def _is_interruption(kind, content):
    # The whole message has to be this one text: output, prompts and files can quote it
    return (kind == "user" and isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict)
            and content[0].get("type") == "text" and content[0].get("text") in _INTERRUPTIONS)


class Transcript:
    """An agent-<id>.jsonl, and what was read of it so far"""

    def __init__(self, path, agent, session):
        self.path = path
        self.agent = agent
        self.session = session
        self.signature = None
        self.reset()

    def reset(self):
        self.offset = 0
        self.tail = b""  # the bytes just before offset, to notice that the file was rewritten
        self.lines = 0
        self.records = 0
        self.started = None
        self.last_active = None
        self.action = ""
        self.action_time = None
        self.call = None  # the latest tool call, until it is described
        self.interrupted = False
        self.home = None  # the folder it was started in
        self.used = Counter()
        self.inherited = Counter()

    @property
    def understood(self):
        return bool(self.records) or not self.lines

    def update(self, status, places):
        """Reads what was added. Raises OSError, after which the next call tries again"""
        if signature(status) == self.signature:
            return
        with open(self.path, "rb") as file:
            if os.fstat(file.fileno()).st_size < self.offset:
                self.reset()
            if self.tail:
                file.seek(self.offset - len(self.tail))
                if file.read(len(self.tail)) != self.tail:
                    self.reset()
            file.seek(self.offset)
            for line in file:
                if not line.endswith(b"\n"):
                    break  # still being written
                self.offset += len(line)
                self.tail = line[-200:]
                self._add(line, places)
        if self.call:
            # Once per read: describing each of a long transcript's calls would take longer than parsing them
            self.action = _describe(*self.call)
            self.call = None
        self.signature = signature(status)

    def _add(self, line, places):
        if not line.strip():
            return
        self.lines += 1
        record = parse(line)
        at = _seconds(record.get("timestamp")) if record else None
        if at is None:
            return
        self.records += 1
        # The times jump back within a file, and the file's own time can be hours late
        self.last_active = at if self.last_active is None else max(self.last_active, at)
        kind = record.get("type")
        # Earlier records can be commands that waited in the session's queue long before the agent existed
        if self.started is None and kind == "user":
            self.started = at
        cwd = record.get("cwd")
        self.home = self.home or cwd
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if kind in ("user", "assistant"):
            # By the order in the file: what follows once a message wakes the agent up can have an earlier time
            self.interrupted = _is_interruption(kind, content)
        for block in content if kind == "assistant" and isinstance(content, list) else ():
            if isinstance(block, dict) and block.get("type") == "tool_use" and isinstance(block.get("name"), str):
                given = block.get("input") if isinstance(block.get("input"), dict) else {}
                if self.action_time is None or at >= self.action_time:
                    self.call, self.action_time = (block["name"], given), at
                folders = folders_used(block["name"], given, cwd, places.windows)
                count = self.inherited if folders == [self.home] else self.used
                # A command that goes to one place twice still counts once
                count.update({places.locate(folder) for folder in folders})


class Meta:
    """An agent-<id>.meta.json; without data, one that is missing or makes no sense"""

    def __init__(self, data=None):
        self.found = data is not None
        data = data or {}
        self.kind = one_line(data.get("agentType"))
        self.description = one_line(data.get("description"))
        self.model = one_line(data.get("model"))
        # Claude Code takes it out again when a message wakes the agent up
        self.finished = data.get("finished") is True
        self.state_known = self.found
        self.numbers = frozenset(_TASK_NUMBER.findall(self.description))

    @property
    def unfinished(self):
        return self.state_known and not self.finished

    def without_state(self):
        copy = Meta({"agentType": self.kind, "description": self.description, "model": self.model})
        copy.state_known = False
        return copy
