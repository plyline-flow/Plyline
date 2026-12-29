"""Where a tool call works, and which of the repo's branches that is"""
import ntpath
import os
import posixpath
import re
from collections import Counter, deque
from typing import NamedTuple, Optional

_FILE_TOOLS = {"Read": "file_path", "Edit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}
_WORD = r"""(?:[^\s;&|()<>"'\\]|"(?:[^"\\]|\\.)*"|'[^']*'|\\.)+"""
_TOKEN = re.compile(rf"(?P<comment>(?<!\S)\#[^\n]*)|(?P<word>{_WORD})|(?P<end>[;&|()\n])", re.DOTALL)
_HEREDOC = re.compile(r"""(?<!<)<<-?[ \t]*(?P<quote>['"]?)(?P<word>[\w.-]{1,100})(?![\w.-])(?P=quote)"""
                      r"""(?P<rest>[^\n]*)\n(?:(?:.*?\n)??[ \t]*(?P=word)[ \t]*(?=\n|\)|$)|.*)""", re.DOTALL)
_QUOTED = re.compile(r""""((?:[^"\\]|\\.)*)"|'([^']*)'|\\(.)|([^"'\\]+)""", re.DOTALL)
# What can come before a command without changing which folder it goes to
_BEFORE = {"if", "then", "elif", "else", "while", "until", "do", "!", "{", "time", "command", "exec", "export"}
_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)=(.*)", re.DOTALL)
_VARIABLE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
_GIT_DRIVE = re.compile(r"/([A-Za-z])(?=/|$)")
# A longer one is a file being written, and scanning it would slow the screen down
_COMMAND_LENGTH = 20_000
# A longer path is left out. Without a limit x=$x$x or cd $x, repeated in one command, can use up all memory
_PATH_LENGTH = 1_000
# Enough for any real command. Each folder costs a look at every folder above it
_FOLDERS = 20


def folders_used(name, given, cwd, windows=False):
    """The folders a tool call works in: those it names, or else the one it was started in"""
    cwd = cwd if isinstance(cwd, str) and len(cwd) <= _PATH_LENGTH else ""
    key = _FILE_TOOLS.get(name)
    if key:
        path = given.get(key)
        return [_parent(path)] if isinstance(path, str) and 0 < len(path) <= _PATH_LENGTH else []
    command = given.get("command")
    named = _named_in(command[:_COMMAND_LENGTH], cwd, windows) if isinstance(command, str) else []
    return named or ([cwd] if cwd else [])


def _parent(path):
    return re.split(r"[/\\][^/\\]*$", path)[0] or "/"


def _join(folder, path, windows):
    """The path as seen from the folder, or None when it is too long or the folder isn't known"""
    if len(path) > _PATH_LENGTH:
        return None
    flavour = ntpath if windows else posixpath
    if windows:
        path = _GIT_DRIVE.sub(r"\1:", path, count=1)
    joined = flavour.normpath(flavour.join(folder, path))
    return joined if len(joined) <= _PATH_LENGTH and flavour.isabs(joined) else None


def _unquote(word, variables):
    expanded = 0

    def value(found):
        nonlocal expanded
        # The word is far too long for a path by now, even once its backslashes are gone
        if expanded > 4 * _PATH_LENGTH:
            return ""
        text = variables.get(found[1] or found[2], found[0])
        expanded += len(text)
        return text

    def expand(text):
        return _VARIABLE.sub(value, text)

    def piece(found):
        double, single, escaped, plain = found.groups()
        if double is not None:
            return re.sub(r'\\([$`"\\\n])', r"\1", expand(double))
        return single if single is not None else escaped if escaped is not None else expand(plain)
    return _QUOTED.sub(piece, word)


def _named_in(command, cwd, windows):
    """The folders a shell command changes to with cd, env --chdir or git -C. A path anywhere else, such as in a
    heredoc or a message, is only text"""
    # Without a last newline, every << on the last line would be searched for one to the end
    command = _HEREDOC.sub(lambda found: found["rest"] + "\n", command + "\n")
    folders = []
    variables = {"HOME": os.path.expanduser("~")}
    words = []
    for token in [*_TOKEN.finditer(command), None]:
        if token is not None and token["word"]:
            words.append(_unquote(token["word"], variables))
            continue
        if token is not None and token["comment"]:
            continue
        found, stays = _target(words, variables)
        words = []
        if found is None or "\0" in found:
            continue
        if found == "~" or found.startswith("~/"):
            found = variables["HOME"] + found[1:]
        # What a variable holds isn't known when another program set it
        if found.startswith(("$", "~", "`")) or found == "-":
            continue
        folder = _join(cwd, found, windows)
        if folder is None:
            continue
        folders.append(folder)
        if len(folders) == _FOLDERS:
            break
        if stays:
            cwd = folder
    return folders


def _target(words, variables):
    """(the folder one simple command goes to or None, whether the commands after it stay there)"""
    words = deque(words)
    in_env = False
    while words:
        assigned = _ASSIGNMENT.fullmatch(words[0])
        if assigned:
            # One character more than a path may have, so that a cut value isn't taken for a path
            variables[assigned[1]] = assigned[2][:_PATH_LENGTH + 1]
        elif words[0] == "env":
            in_env = True
        elif in_env and words[0].startswith("--chdir="):
            return words[0][len("--chdir="):], False
        elif in_env and words[0] in ("-C", "--chdir"):
            return (words[1] if len(words) > 1 else None), False
        elif not (words[0] in _BEFORE or in_env and words[0].startswith("-")):
            break
        words.popleft()
    if not words:
        return None, False
    program, *rest = words
    if program == "cd":
        rest = [word for word in rest if word not in ("--", "-P", "-L")]
        # With env in front it is a program of its own, which leaves the shell where it is
        return (rest[0], True) if rest and not in_env else (None, False)
    if program == "git":
        while rest and rest[0].startswith("-"):
            if rest[0] == "-C":
                return (rest[1] if len(rest) > 1 else None), False
            rest = rest[2 if rest[0] == "-c" else 1:]
    return None, False


class Verdict(NamedTuple):
    branch: Optional[str]
    elsewhere: bool  # whether it mostly works in another repo
    here: bool  # whether it works in this repo at all


class Places:
    """Tells the worktrees of one repo from each other and from other repos

    A place is ("worktree", folder name), ("repo", "") for anywhere else in this repo, ("other", path) for another
    repo, or None."""

    def __init__(self, common_dir, worktrees_dir):
        self.windows = bool(re.match(r"[A-Za-z]:|\\\\", str(worktrees_dir)))
        self.common = self._normal(self._real(str(common_dir)))
        self.worktrees = {self._normal(form) for form in (str(worktrees_dir), self._real(str(worktrees_dir)))}
        homes = {str(common_dir), self._real(str(common_dir))}
        # Next to the .git folder is the checkout
        self.checkouts = {self._normal(_parent(path) if re.split(r"[/\\]", path)[-1] == ".git" else path)
                          for path in homes}
        self.home = self._normal(os.path.expanduser("~"))
        self.seen = {}

    def _normal(self, path):
        """The path as text that is equal for equal places, with / between the parts"""
        if self.windows:
            return ntpath.normcase(ntpath.normpath(path)).replace("\\", "/").rstrip("/")
        return posixpath.normpath(path)

    @staticmethod
    def _real(path):
        try:
            return os.path.realpath(path)
        except (OSError, ValueError):
            return path

    def locate(self, folder):
        # A transcript names the same few folders again and again
        if folder not in self.seen:
            self.seen[folder] = self._known(folder) or self._known(self._real(folder)) or self._other(folder)
        return self.seen[folder]

    def _known(self, folder):
        path = self._normal(folder)
        for root in self.worktrees:
            if path.startswith(root + "/"):
                return "worktree", path[len(root) + 1:].split("/")[0]
            if path == root:
                return "repo", ""
        for root in self.checkouts:
            if path == root or path.startswith(root + "/"):
                return "repo", ""
        return None

    def _other(self, folder):
        """The repo a folder outside this one belongs to. Its worktrees may be deleted by now, so their usual name
        counts as well"""
        path = self._normal(folder)
        named = re.match(r"(.+)-worktrees(?:/|$)", path)
        if named:
            return "other", named[1]
        while path != self.home:
            common = self._common_dir(path)
            if common:
                return ("repo", "") if common == self.common else ("other", _parent(common))
            above = _parent(path)
            if above == path or above.endswith(":"):
                break
            path = above
        return None

    def _common_dir(self, path):
        """The .git that a checkout at this path uses, or None"""
        git = f"{path}/.git"
        try:
            if os.path.isdir(git):
                return self._normal(self._real(git))
            with open(git, encoding="utf-8") as file:
                pointed = re.match(r"gitdir: (.+)", file.read(4096))
        except (OSError, ValueError):
            return None
        if not pointed:
            return None
        target = self._real(os.path.join(path, pointed[1].strip()))
        return re.sub(r"/worktrees/[^/]+$", "", self._normal(target))

    def judge(self, used, inherited, branches):
        """What the places an agent worked in say about it. inherited counts the calls that ran in the folder it was
        started in without naming any. They don't count for the branch: the session that started the agent was often
        left there by an earlier task"""
        names = {}
        for branch in branches:
            name = branch.replace("/", "-")
            names.setdefault(name.lower() if self.windows else name, []).append(branch)
        repos = Counter()
        for place, count in (used + inherited).items():
            if place is not None:
                repos[place[1] if place[0] == "other" else None] += count
        elsewhere = bool(repos) and max(repos.values()) > repos[None]
        here = Counter()
        for place, count in used.items():
            # Two branches can share a folder name, and then it says nothing
            if place is not None and place[0] == "worktree" and len(names.get(place[1], ())) == 1:
                here[names[place[1]][0]] += count
        branch = here.most_common(1)[0][0] if here and not elsewhere else None
        return Verdict(branch, elsewhere, repos[None] > 0)
