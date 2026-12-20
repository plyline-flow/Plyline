"""The changes a person reads first, because an agent can turn its own task green with them.

A task that changes a risky path, or whose test files lose lines, needs a reason on its record that names the digest
of those changes. One that removes more tests than it adds, or adds a marker that skips tests or runs only some, needs
a person's approval of its digest, unless plyline.selfApprove lets that reason stand for it.
"""
import hashlib
import re
import shlex
from collections import Counter
from difflib import SequenceMatcher
from typing import NamedTuple

from .git import Git

# Test runner config files can turn tests off for the whole repo. Files that also hold other settings, such as
# pyproject.toml or package.json, are left to each repo: every dependency bump would need a reason.
# :(glob) makes **/ match at any depth, the root included, and * stop at a /
RISK_PATHS = [".github/", ".gitlab-ci.yml", ":(glob)**/conftest.py", ":(glob)**/pytest.ini",
              ":(glob)**/jest.config.*", ":(glob)**/vitest.config.*"]
# Where the common languages and test runners keep tests
TEST_FILES = [f":(glob)**/{name}" for name in (
    "test/**", "tests/**", "__tests__/**", "spec/**", "test_*", "*_test.*", "*_spec.*", "*.test.*", "*.spec.*",
    "*Test.*", "*Tests.*")]
# git shows a changed line as removed and added again; an added line this close to a removed one is that change.
# A new import or another expected value scores above 0.9, an assertion turned into assertTrue(True) or pass below 0.6.
SIMILAR = 0.75
APPROVED = "plyline-approved"

# The languages whose tests are counted, by file extension. Others, such as C#, PHP, Swift or C++, only go on record.
LANGUAGES = {"py": "python", "go": "go", "rs": "rust", "rb": "ruby", "java": "jvm", "kt": "jvm", "kts": "jvm",
             **dict.fromkeys(("js", "jsx", "ts", "tsx", "mjs", "cjs", "mts", "cts"), "js")}
# Each is matched at the start of a line, after its indentation, so a test commented out counts as removed.
# A group, where there is one, is the test's name.
DECLARATIONS = {
    "python": [r"(?:async\s+)?def\s+(test\w*)\s*\("],
    # Not it.skip, it.todo, xit and the like, which declare a test that doesn't run
    "js": [r"(?:it|test)(?:\.concurrent)?(?:\.each)?\s*[(`]"],
    "go": [r"func\s+(Test\w*)\s*\("],
    "jvm": [r"@(?:Test|ParameterizedTest)\b"],
    "rust": [r"#\[(?:\w+::)*test\b"],
    "ruby": [r"def\s+(test_\w*)", r"(?:it|test)\s"],
}
# Annotations name the function on the next line; the others name the test in their first quoted text
ANNOTATED = ("jvm", "rust")
# A call that skips from inside a test often follows a condition on its line, so it counts anywhere but in a comment
MARKERS = {
    "python": r"@(?:pytest\.mark\.(?:skip|xfail)|(?:unittest\.)?skip(?:If|Unless)?\b)"
              r"|pytestmark\s*=.*\bmark\.(?:skip|xfail)"
              r"|(?!#)(?:.*[^\w.])?(?:self\.skipTest|pytest\.skip)\s*\(",
    "js": r"(?:(?:test\.describe|it|test|describe)(?:\.concurrent)?\.(?:skip|skipIf|runIf)|x(?:it|test|describe))\b"
          r"|[\w.]+\.only\s*\(|(?!//)(?:.*[^\w.])?this\.skip\s*\(",
    "go": r"\w+\.Skip(?:f|Now)?\s*\(",
    "jvm": r"@(?:Disabled|Ignore)\b",
    "rust": r"#\[ignore\b",
    "ruby": r"(?:skip|xit)\b",
}
QUOTED = re.compile(r"""(['"`])(.+?)\1""")
CALLED = re.compile(r"(\w+)\s*\(")
# The escapes git writes in a quoted file name, besides a backslash and three octal digits for a byte
ESCAPES = {b"a": b"\a", b"b": b"\b", b"t": b"\t", b"n": b"\n", b"v": b"\v", b"f": b"\f", b"r": b"\r", b'"': b'"',
           b"\\": b"\\"}


def check_files(git: Git, commits, checks):
    """The files in the repo that the check commands name, such as a script a check runs: changing one changes the
    gate itself. Only names written in the command count, not files a script goes on to use."""
    found = set()
    for command in checks:
        try:
            words = shlex.split(command, posix=True)
        except ValueError:
            words = command.split()
        for word in words:
            # Windows paths and a leading ./ name the same file as the repo's own path does
            path = word.strip("\"'").replace("\\", "/")
            while path.startswith("./"):
                path = path[2:]
            if path and not path.startswith(("/", "-")) and ":" not in path and any(
                    is_file(git, commit, path) for commit in commits):
                found.add(f":(literal){path}")
    return sorted(found)


def changed_files(git: Git, old, new, pathspecs):
    """The files changed from old to new under these pathspecs, each with the number of lines it removed"""
    if not pathspecs:
        return {}
    # Without rename detection a moved test shows as removed, which is right: the check may not run it in its new place.
    # -z keeps names as they are; otherwise git quotes non-ASCII ones, and they no longer match as a pathspec
    out = git.run("diff", "--numstat", "-z", "--no-renames", old, new, "--", *pathspecs).stdout
    files = [record.split("\t", 2) for record in out.split("\0") if record]
    return {path: 0 if removed == "-" else int(removed) for _, removed, path in files}


def removed_lines(git: Git, old, new, path):
    """The lines removed from this file from old to new that no added line in the same hunk resembles"""
    diff = git.out("diff", "-U0", "--no-renames", old, new, "--", f":(literal){path}")
    hunks = diff.split("\n@@")[1:]
    return sum(unmatched(hunk.splitlines()[1:]) for hunk in hunks)


def unmatched(hunk):
    added = [line[1:].strip() for line in hunk if line.startswith("+")]
    count = 0
    for line in (line[1:].strip() for line in hunk if line.startswith("-")):
        # Each added line stands for one changed line, so five removed assertions and one new one still count four
        match = next((a for a in added if SequenceMatcher(None, line, a).ratio() >= SIMILAR), None)
        if match is None:
            count += 1
        else:
            added.remove(match)
    return count


def hits(git: Git, old, new, risk_paths):
    """The files to read first from old to new, each with the test lines it lost: files under the risky paths
    (0 lost unless it is also a test), and tests that lost lines"""
    found = dict.fromkeys(changed_files(git, old, new, risk_paths), 0)
    # Every feature adds tests, so only removed lines stand out
    for path, removed in changed_files(git, old, new, TEST_FILES).items():
        if removed and (lost := removed_lines(git, old, new, path)):
            found[path] = lost
    return found


def language(path):
    name = path.rpartition("/")[2]
    return LANGUAGES.get(name.rpartition(".")[2]) if "." in name else None


def declaration(path, line, following):
    """The name of the test the line declares, or None; following is the next line, for an annotation's function"""
    lang = language(path)
    text = line.strip()
    for pattern in DECLARATIONS.get(lang, []):
        found = re.match(pattern, text)
        if not found:
            continue
        if found.groups():
            return found[1]
        named = CALLED.search(following) if lang in ANNOTATED else QUOTED.search(text)
        return named[1 if lang in ANNOTATED else 2] if named else text
    return None


def marker(path, line):
    """Whether the line skips tests or runs only some"""
    pattern = MARKERS.get(language(path))
    return bool(pattern and re.match(pattern, line.lstrip()))


class Tests(NamedTuple):
    """The tests a change declares and no longer declares, and the markers it adds, each as (path, name or line)"""
    added: list
    removed: list
    markers: list

    def lost(self):
        """The removed tests whose names the change doesn't declare again, in the same file or another"""
        again = Counter(name for _, name in self.added)
        lost = []
        for path, name in self.removed:
            if again[name]:
                again[name] -= 1
            else:
                lost.append((path, name))
        return lost

    def blocks(self):
        """Whether a person approves the change: it removes more tests than it adds, or adds a marker"""
        return len(self.removed) > len(self.added) or bool(self.markers)

    def losing(self):
        """The files that lose more tests than they gain, or gain a marker"""
        net = Counter(path for path, _ in self.removed)
        net.subtract(path for path, _ in self.added)
        return {path for path, count in net.items() if count > 0} | {path for path, _ in self.markers}


def test_changes(git: Git, old, new):
    """The tests the change from old to new declares and no longer declares, in the languages it reads"""
    # Without rename detection a moved test shows as removed here and added there, so it nets out
    diff = git.run("-c", "core.quotepath=off", "diff", "-U0", "--no-renames", "--no-color", old, new, "--",
                   *TEST_FILES).stdout
    tests = Tests([], [], [])
    for path, hunk in hunks(diff):
        if not language(path):
            continue
        for sign, found in (("-", tests.removed), ("+", tests.added)):
            lines = [line[1:] for line in hunk if line.startswith(sign)]
            for i, line in enumerate(lines):
                name = declaration(path, line, lines[i + 1] if i + 1 < len(lines) else "")
                if name:
                    found.append((path, name))
                if sign == "+" and marker(path, line):
                    tests.markers.append((path, line.strip()))
    return tests


def hunks(diff):
    """Each hunk of a diff, as the file it changes and its lines"""
    path = old_name = None
    lines = None  # None outside a hunk, in a file's header
    for line in diff.split("\n"):
        if line.startswith("diff --git ") or line.startswith("@@"):
            if lines:
                yield path, lines
            lines = [] if line.startswith("@@") else None
        elif lines is not None:
            lines.append(line)
        elif line.startswith("--- "):
            old_name = unquoted(line[4:].rstrip("\t"))
        elif line.startswith("+++ "):
            new_name = unquoted(line[4:].rstrip("\t"))
            # a/ and b/ go before the names; a deleted file has only its old name
            path = (old_name if new_name == "/dev/null" else new_name)[2:]
    if lines:
        yield path, lines


def unquoted(name):
    """A file name from a diff header as it is"""
    # git quotes a name with ", \ or a control character even with core.quotepath=off
    if not name.startswith('"'):
        return name
    raw = re.sub(rb"\\([0-7]{3}|.)", lambda m: bytes([int(m[1], 8)]) if len(m[1]) == 3 else ESCAPES[m[1]],
                 name[1:-1].encode("utf-8"))
    return raw.decode("utf-8")


def describe(found, tests):
    """The changes whose reason goes on record, each as a line: files under the risky paths, tests that lost lines,
    and when a person has to approve the change, the files that make it so"""
    files = set(found) | (tests.losing() if tests.blocks() else set())
    lost = tests.lost()
    described = {}
    for path in sorted(files):
        notes = [f"test lines removed: {found[path]}"] if found.get(path) else []
        names = [name for where, name in lost if where == path]
        if names:
            notes.append(f"tests removed: {', '.join(names)}")
        notes += [f"marker added: {line}" for where, line in tests.markers if where == path]
        described[path] = f"{path} ({'; '.join(notes)})" if notes else path
    return described


def is_file(git: Git, commit, path):
    """Whether the commit has a file at the path; a folder a command names, such as tests in -s tests, isn't one"""
    found = git.run("cat-file", "-t", f"{commit}:{path}", check=False)
    return found.returncode == 0 and found.stdout.strip() == "blob"


def blob(git: Git, commit, path):
    """The file's object id in the commit, or None when the commit doesn't have it"""
    found = git.run("rev-parse", "--verify", "-q", f"{commit}:{path}", check=False)
    return found.stdout.strip() if found.returncode == 0 else None


def digest(git: Git, old, head, paths):
    """A short hash of the task's own changes to the files, which a reason or a person's approval names.

    An update from the base leaves it as it is, even one that changes other lines of these files; a change the task
    makes to one of them, or another file found, changes it.
    """
    changes = [f"{path}\0{own_changes(git, old, head, path)}" for path in sorted(paths)]
    return hashlib.sha256("\0".join(changes).encode("utf-8")).hexdigest()[:8]


def own_changes(git: Git, old, head, path):
    """The lines the task adds and removes in the file, or its content at head when git shows no lines"""
    diff = git.out("diff", "-U0", "--no-renames", old, head, "--", f":(literal){path}")
    # The file header names blobs and hunk headers line numbers, both of which an update from the base changes
    found = diff.split("\n@@")[1:]
    return "\n".join(hunk.partition("\n")[2] for hunk in found) or blob(git, head, path) or "deleted"


class Review(NamedTuple):
    """What a task's changes need before they merge"""
    old: str  # where the task's own changes start
    record: dict  # the changes whose reason goes on record, as lines to show
    tests: Tests
    reason_digest: str  # None when nothing needs a reason
    approval_digest: str  # None when no person has to approve


def review(git: Git, base_sha, head, risk_paths, checks):
    old = git.out("merge-base", base_sha, head)
    paths = list(risk_paths) + check_files(git, (old, head), checks)
    found, tests = hits(git, old, head, paths), test_changes(git, old, head)
    record = describe(found, tests)
    reason = digest(git, old, head, record) if record else None
    approval = digest(git, old, head, tests.losing()) if tests.blocks() else None
    return Review(old, record, tests, reason, approval)


def reason_given(risk_field, wanted):
    """Whether the record's risk field starts with this digest and gives a reason"""
    words = (risk_field or "").split(None, 1)
    return len(words) == 2 and words[0] == wanted
