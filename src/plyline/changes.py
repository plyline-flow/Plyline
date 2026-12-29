"""What changed between two commits, read the same wherever and for whomever git runs.

A setting of whoever runs plyline, or an attribute the task itself brings, could hide part of a change, or show it in
another way, which gives it another digest. Many files take as many git commands as a few, since starting one is what
takes time.
"""
import codecs
import contextlib
import functools
import itertools
import os
import re
import subprocess
import tempfile
import threading
import unicodedata
from pathlib import Path
from typing import NamedTuple, Optional

from .git import EMPTY_TREE, Git, GitError, not_utf_8

# On macOS git would spell a name it is given in composed characters, and not find one that isn't
AS_NAMED = ("-c", "core.precomposeunicode=false")
# The defaults are written out, since a setting could change each of them
DIFF = ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/",
        "--diff-algorithm=default", "--indent-heuristic", "--inter-hunk-context=0", "-O/dev/null",
        "--submodule=short", "--ignore-submodules=none",
        # A moved test shows as removed, which is right: the check may not run it in its new place
        "--no-renames"]
# These win over the options, or have none
DIFF_ENVIRONMENT = {"GIT_DIFF_OPTS": "", "GIT_LITERAL_PATHSPECS": "0", "GIT_GLOB_PATHSPECS": "0",
                    "GIT_NOGLOB_PATHSPECS": "0", "GIT_ICASE_PATHSPECS": "0"}
# Bytes from which on git takes a file for binary, as it does unless core.bigFileThreshold is set. It can't compare
# files not much larger than this
TOO_LARGE = 512 * 1024 * 1024
# How many bytes git itself looks at for a NUL, which makes a file binary
FIRST = 8000
PART = 1 << 16
# Characters of file names one git command gets, below what Windows allows a command line
MOST_NAMES = 20000
# A pathspec that leaves files out, in git's short form such as :!name or :/^name, or in its long one
LEAVES_OUT = re.compile(r":/*[!^]|:\((?:(?:\\.|[^\\,)])*,)*exclude[,)]")
# What the pictures that every browser shows begin with, by file extension
PICTURES = {"png": rb"\x89PNG\r\n\x1a\n", "gif": rb"GIF8[79]a", "webp": rb"(?s:RIFF....WEBP)",
            **dict.fromkeys(("jpg", "jpeg"), rb"\xff\xd8\xff")}
# The escapes git writes in a quoted file name, besides a backslash and three octal digits for a byte
ESCAPES = {b"a": b"\a", b"b": b"\b", b"t": b"\t", b"n": b"\n", b"v": b"\v", b"f": b"\f", b"r": b"\r", b'"': b'"',
           b"\\": b"\\"}


class Change(NamedTuple):
    removed: Optional[int]  # how many lines went, or None where git counts none
    old: Optional[str]  # the object ids before and after, None where the path had no file
    new: Optional[str]
    old_mode: Optional[str]
    new_mode: Optional[str]

    def ids(self):
        return [name for name in (self.old, self.new) if name]


class Content(NamedTuple):
    """What a file git counts no lines in holds"""
    size: int
    nul: bool  # git would call it binary going by its content alone
    data: bool  # it isn't UTF-8 either
    lines: int
    start: bytes


def spellings(name):
    """The name as it is, and with its accents composed and apart, which look the same but are other names to git"""
    return name, unicodedata.normalize("NFC", name), unicodedata.normalize("NFD", name)


def in_each_spelling(pathspecs):
    """The pathspecs as they also find files whose names are spelled in another way. One that leaves files out does so
    for fewer spellings, since a file it leaves out by mistake would go unseen"""
    return list(dict.fromkeys(name for given in pathspecs
                              for name in (spellings(given)[:2] if LEAVES_OUT.match(given) else spellings(given))))


def literal(path):
    if "\\" not in path:
        return f":(literal){path}"
    # On Windows git takes \ in a pathspec for /, and finds no such file
    return ":(glob)" + re.sub(r"[*?[\\]", lambda found: "?" if found[0] == "\\" else f"[{found[0]}]", path)


def literals(paths):
    """The pathspecs for these files, and for what is in a folder that replaces one"""
    for path in paths:
        yield literal(path)
        if "\\" in path:  # any other name stands for the folder too
            yield f"{literal(path)}/**"


def batches(paths):
    """The files in lists that are each short enough for one command"""
    batch, length = [], 0
    for path in paths:
        more = sum(len(name) + 1 for name in literals([path]))
        if batch and length + more > MOST_NAMES:
            yield batch
            batch, length = [], 0
        batch.append(path)
        length += more
    if batch:
        yield batch


def show_diff(git: Git, old, new, pathspecs, *options):
    """What git diff prints, with the line ends of the files"""
    # Pathspecs count from the folder git runs in
    at_root, environment = git.at_root
    return git.run(*at_root, *AS_NAMED, "-c", "core.quotepath=off", "-c", f"core.bigFileThreshold={TOO_LARGE}", *DIFF,
                   *options, old, new, "--", *pathspecs, env={**environment, **DIFF_ENVIRONMENT}, keep_cr=True).stdout


def changed_lines(git: Git, old, new, pathspecs, *options):
    """The diff without context. CRLF reads as LF, but a lone CR stays, since what follows it isn't a line of the diff"""
    return show_diff(git, old, new, pathspecs, "-U0", *options).replace("\r\n", "\n")


def changed_files(git: Git, old, new, pathspecs):
    """The files changed from old to new under these pathspecs, each as a Change"""
    return changed_under(git, old, new, in_each_spelling(pathspecs)) if pathspecs else {}


def changed_under(git: Git, old, new, pathspecs):
    """changed_files for pathspecs that count only as they are spelled"""
    # -z keeps names as they are; otherwise git quotes non-ASCII ones, and they no longer match as a pathspec
    records = iter(show_diff(git, old, new, pathspecs, "--raw", "--numstat", "--no-abbrev", "-z").split("\0"))
    sides, found = {}, {}
    for record in filter(None, records):
        if record.startswith(":"):
            old_mode, new_mode, *ids = record[1:].split()[:4]
            sides[next(records)] = [None if set(side) == {"0"} else side for side in (*ids, old_mode, new_mode)]
            continue
        _, removed, path = record.split("\t", 2)
        # Not every system can hand such a name back to git, which then finds no such file and shows no change in it
        if not_utf_8(path):
            raise GitError(f"can't tell what changed in {path}: its name isn't UTF-8")
        found[path] = Change(None if removed == "-" else int(removed), *sides[path])
    return found


@contextlib.contextmanager
def _about(git: Git, ids, how):
    """What git cat-file says about these objects"""
    # git diff has read these by now, so nothing here can hang on a network, which BackgroundGit guards against
    with subprocess.Popen(["git", *git.options, "cat-file", how], cwd=git.cwd, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, pass_fds=git.inherited) as process:
        def ask():
            # Whoever reads the answers finds out when git ended early
            with contextlib.suppress(OSError, ValueError), process.stdin:
                process.stdin.write("".join(f"{name}\n" for name in ids).encode())
        # Else git and this process could each wait for the other to read first
        threading.Thread(target=ask, daemon=True).start()
        yield process.stdout


def _sizes(git: Git, ids):
    """How many bytes each of these holds that is a file, which a submodule's commit isn't"""
    with _about(git, ids, "--batch-check") as out:
        said = [line.decode().split() for line in out]
    if len(said) != len(ids):
        raise GitError("git cat-file ended before it told the size of each file")
    return {name: int(rest[1]) for name, *rest in said if rest[0] == "blob"}


def _parts(out, size):
    """The next size bytes, never all at once, since a file may not fit into memory"""
    wanted = FIRST
    while size:
        part = out.read(min(wanted, size))
        if not part:
            raise GitError("git cat-file ended in the middle of a file")
        yield part
        size -= len(part)
        wanted = PART


def _read(git: Git, sizes):
    if not sizes:
        return
    with _about(git, sizes, "--batch") as out:
        for name, size in sizes.items():
            out.readline()
            nul = data = False
            lines, start = 0, b""
            decoder = codecs.getincrementaldecoder("utf-8")()
            for number, part in enumerate(_parts(out, size)):
                if number == 0:
                    nul, start = b"\0" in part, part[:12]
                lines += part.count(b"\n")
                if nul and not data:
                    try:
                        decoder.decode(part)
                    except UnicodeDecodeError:
                        data = True
            if nul and not data:
                try:
                    decoder.decode(b"", final=True)
                except UnicodeDecodeError:
                    data = True
            out.readline()
            yield name, Content(size, nul, data, lines, start)


def look(git: Git, changed, is_code=lambda path: False):
    """The Content by object id of the changed files git counts no lines in. Of one that is too large, only code is
    read"""
    unseen = {path: change for path, change in changed.items() if change.removed is None}
    if not unseen:
        return {}
    code = {name for path, change in unseen.items() if is_code(path) for name in change.ids()}
    sizes = _sizes(git, dict.fromkeys(name for change in unseen.values() for name in change.ids()))
    found = {name: Content(size, False, False, 0, b"") for name, size in sizes.items() if size > TOO_LARGE}
    found.update(_read(git, {name: size for name, size in sizes.items() if name not in found or name in code}))
    return found


def contents(change, seen):
    """What look saw of the file before and after, nothing where git counts its lines, even when another file has the
    same content"""
    return [seen[name] for name in change.ids() if change.removed is None and name in seen]


def is_large(change, seen):
    return any(content.size > TOO_LARGE for content in contents(change, seen))


def is_binary(change, seen):
    """Whether git counts no lines in the file for its content, rather than for an attribute"""
    return is_large(change, seen) or any(content.nul for content in contents(change, seen))


def is_data(change, seen, code):
    """Whether a file git counts no lines in holds none worth comparing, such as an image. Neither an attribute, a
    setting nor what the change makes of the file decides that. Code is data only when it isn't UTF-8 either, as in a
    video that ends in .ts"""
    if change.removed is not None:
        return False
    if code:
        return all(content.data for content in contents(change, seen))
    before = seen.get(change.old)
    return not before or before.nul or before.size > TOO_LARGE


def by_file(diff):
    """Each file a diff shows, with its part of the diff; one that turns into a link has two, one after the other"""
    for part in re.split(r"\n(?=diff --git )", diff.removesuffix("\n")):
        if part:
            # Without renames the line names the same file twice, as a/name b/name
            names = part.partition("\n")[0][len("diff --git "):]
            yield unquoted(names[:len(names) // 2])[2:], part


def hunks_by_file(git: Git, old, new, paths):
    """Each of these files that lines change in, with the lines of each hunk"""
    for batch in map(dict.fromkeys, batches(paths)):
        # The names and lines found go into a commit message, which can't hold a NUL
        diff = changed_lines(git, old, new, literals(batch), "--text").replace("\0", "\ufffd")
        for path, parts in itertools.groupby(by_file(diff), key=lambda one: one[0]):
            hunks = [hunk.split("\n")[1:] for _, part in parts for hunk in part.split("\n@@")[1:]]
            # The name of a file that is now a folder also stands for the files in it, which have a turn of their own
            if path in batch and hunks:
                yield path, hunks


def shown_by_file(git: Git, old, new, paths, *options):
    """What git diff prints of each of these files, by file"""
    found = {}
    for batch in map(dict.fromkeys, batches(paths)):
        for path, part in by_file(show_diff(git, old, new, literals(batch), *options)):
            if path in batch:
                found[path] = found.get(path, "") + part + "\n"
    return found


def is_picture(path, change, seen):
    """Whether the file is a picture both before and after, going by its name and content, which nothing runs"""
    start = PICTURES.get(path.rpartition(".")[2].lower())
    return bool(start and {change.old_mode, change.new_mode} <= {"100644", None}
                and all(name in seen and re.match(start, seen[name].start) for name in change.ids()))


def in_short(path, change, seen):
    """A line that stands for a picture"""
    before, after = (f"{seen[name].size} bytes ({name[:7]})" if name else "no file" for name in change[1:3])
    # Another line, or one that reads in another order, could pass for one of the diff's own
    return f"Binary file {path if path.isprintable() else ascii(path)}: {before} before, {after} after\n"


def unquoted(name):
    """A file name from a diff header as it is"""
    # git quotes a name with ", \ or a control character even with core.quotepath=off
    if not name.startswith('"'):
        return name
    raw = re.sub(rb"\\([0-7]{3}|.)", lambda m: bytes([int(m[1], 8)]) if len(m[1]) == 3 else ESCAPES[m[1]],
                 name[1:-1].encode("utf-8", "surrogateescape"))
    return raw.decode("utf-8", "surrogateescape")


@functools.lru_cache(maxsize=1)
def hidden_in(git: Git, commit, paths):
    """Which of the paths the commit's own attributes tell git to show no lines of"""
    # git diff also brings over what a partial clone left out, which git can't do in the repo below
    folders = dict.fromkeys(path[:end] for path in paths
                            for end in (0, *(i + 1 for i, letter in enumerate(path) if letter == "/")))
    attributes = {}
    for batch in batches(f"{folder}.gitattributes" for folder in folders):
        attributes.update(changed_under(git, EMPTY_TREE, commit, literals(batch)))
    kind, objects = git.out("rev-parse", "--show-object-format", "--path-format=absolute", "--git-path",
                            "objects").splitlines()
    ignore_case = git.run("config", "--type=bool", "--get", "core.ignoreCase", check=False).stdout.strip() or "false"
    try:
        # A repo of its own with nothing in it, since git would go by this one's info/attributes too, which an agent
        # can write and no commit shows. Not from git init, which can write to this one when a variable names it
        with tempfile.TemporaryDirectory(prefix="plyline-") as folder:
            (Path(folder) / "refs").mkdir()
            (Path(folder) / "HEAD").write_bytes(b"ref: refs/heads/none\n")
            # The commit can hold names that no file on this system can have
            (Path(folder) / "config").write_bytes(
                f"[core]\nrepositoryFormatVersion = 1\nbare = true\nignoreCase = {ignore_case}\n"
                f"precomposeUnicode = false\nprotectNTFS = false\nprotectHFS = false\nattributesFile = /dev/null\n"
                f"[extensions]\nobjectFormat = {kind}\n".encode())
            # Every variable of git's goes, more than git rev-parse --local-env-vars lists, which leaves out some that
            # name settings or attributes. Without the alternates, git may not find the attributes
            environment = {name: value for name, value in os.environ.items()
                           if not name.upper().startswith("GIT_") or name == "GIT_ALTERNATE_OBJECT_DIRECTORIES"}
            environment.update(GIT_DIR=folder, GIT_INDEX_FILE=f"{folder}/index", GIT_OBJECT_DIRECTORY=objects,
                               GIT_ATTR_NOSYSTEM="1", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null")

            def run(*args, given):
                result = subprocess.run(["git", *args], input="".join(f"{one}\0" for one in given).encode(),
                                        cwd=git.cwd, capture_output=True, env=environment, pass_fds=git.inherited)
                if result.returncode:
                    raise GitError(f"git {' '.join(args)} failed:\n{result.stderr.decode('utf-8', 'replace').strip()}")
                return result.stdout.decode("utf-8")
            run("update-index", "-z", "--index-info",
                given=[f"100644 {change.new}\t{path}" for path, change in attributes.items()])
            said = run("check-attr", "--cached", "--stdin", "-z", "diff", given=paths).split("\0")
    except OSError as reason:
        raise GitError(f"can't read the attributes of {commit[:7]} in a temporary folder: {reason}")
    return {path for path, value in zip(said[::3], said[2::3]) if value == "unset"}
