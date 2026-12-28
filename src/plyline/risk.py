"""The changes a person reads first, because an agent can turn its own task green with them.

A task that changes a risky path, or whose test files lose lines, needs a reason on its record that names the digest
of those changes. One that removes more tests than it adds or adds a marker that skips tests or runs only some needs
a person's approval of its digest, unless plyline.selfApprove lets that reason stand for it. Hollow tests (empty test
bodies or tautological boolean assertions) always need a person's approval, even with plyline.selfApprove on.
"""
import ast
import codecs
import functools
import hashlib
import itertools
import re
import shlex
import tempfile
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from typing import NamedTuple

from .git import AS_NAMED, Git, GitError, not_utf_8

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

# A setting of whoever runs plyline, or an attribute the task itself brings, could hide part of a change, or show it in
# another way, which gives it another digest. The defaults are written out for the same reason
DIFF = ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/",
        "--diff-algorithm=default", "--indent-heuristic", "--inter-hunk-context=0", "-O/dev/null",
        "--submodule=short", "--ignore-submodules=none",
        # A moved test shows as removed, which is right: the check may not run it in its new place
        "--no-renames"]
# Bytes from which on git takes a file for binary, as it does unless core.bigFileThreshold is set. It can't compare
# files not much larger than this
TOO_LARGE = 512 * 1024 * 1024
# Stands where a marker would, since a person has to look at the file for what wait can't tell
UNREAD = f"(over {TOO_LARGE >> 20} MB, too large to look for tests in)"
# Characters of file names one git command gets, below what Windows allows a command line
MOST_NAMES = 20000
# These win over the options, or have none
DIFF_ENVIRONMENT = {"GIT_DIFF_OPTS": "", "GIT_LITERAL_PATHSPECS": "0", "GIT_GLOB_PATHSPECS": "0",
                    "GIT_NOGLOB_PATHSPECS": "0", "GIT_ICASE_PATHSPECS": "0"}

# The languages whose tests are counted, by file extension. Others, such as C#, PHP, Swift or C++, only go on record.
LANGUAGES = {"py": "python", "go": "go", "rs": "rust", "rb": "ruby", "java": "jvm", "kt": "jvm", "kts": "jvm",
             **dict.fromkeys(("js", "jsx", "ts", "tsx", "mjs", "cjs", "mts", "cts"), "js")}
# A lone CR ends a line in these, though not to git; in the others it is a space, and a comment goes on after it
CR_ENDS_LINES = ("python", "js", "jvm")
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
# Tautological boolean assertions that pass regardless of the code under test. Matched at the start of a stripped
# line so commented-out assertions don't count, and narrowed to literal booleans to avoid false positives.
TAUTOLOGIES = {
    "python": r"assert\s+True(?:\s*(?:,|#|;|$))"
              r"|(?:[\w.]+\.)?assertTrue\s*\(\s*True\s*(?:,|\))"
              r"|(?:[\w.]+\.)?assertFalse\s*\(\s*False\s*(?:,|\))",
    "js": r"expect\s*\(\s*true\s*\)\s*\.\s*(?:(?:toBe|toEqual|toStrictEqual)\s*\(\s*true\s*\)|toBeTruthy\s*\(\s*\))"
          r"|expect\s*\(\s*false\s*\)\s*\.\s*(?:(?:toBe|toEqual|toStrictEqual)\s*\(\s*false\s*\)|toBeFalsy\s*\(\s*\))"
          r"|assert(?:\.ok)?\s*\(\s*true\s*(?:,|\))"
          r"|assert\.(?:strictEqual|equal|deepEqual|deepStrictEqual)\s*\(\s*(?:true\s*,\s*true|false\s*,\s*false)\s*(?:,|\))",
    "go": r"(?:assert|require)\.(?:True\s*\([^,]+,\s*true|False\s*\([^,]+,\s*false)\s*(?:,|\))",
    "rust": r"(?:debug_)?assert!\s*\(\s*true\s*(?:,|\))"
            r"|(?:debug_)?assert_eq!\s*\(\s*(?:true\s*,\s*true|false\s*,\s*false)\s*(?:,|\))",
    "jvm": r"(?:[\w.]+\.)?assertTrue\s*\(\s*true\s*(?:,|\))"
           r"|(?:[\w.]+\.)?assertFalse\s*\(\s*false\s*(?:,|\))",
    "ruby": r"assert(?:\s*\(\s*true\s*(?:,|\))|\s+true(?:\s*(?:,|#|;|$)))"
            r"|expect\s*\(\s*true\s*\)\.to\s+(?:(?:eq|be)\s*\(\s*true\s*\)|be_truthy\b)"
            r"|expect\s*\(\s*false\s*\)\.to\s+(?:(?:eq|be)\s*\(\s*false\s*\)|be_falsy\b)",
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
            if path and not path.startswith(("/", "-")) and ":" not in path:
                found |= {literal(name) for name in spellings(path)
                          if any(is_file(git, commit, name) for commit in commits)}
    return sorted(found)


def spellings(name):
    """The name as it is, and with its accents composed and apart, which look the same but are other names to git"""
    return name, unicodedata.normalize("NFC", name), unicodedata.normalize("NFD", name)


def show_diff(git: Git, old, new, pathspecs, *options):
    """What git diff prints, with the line ends of the files, the same wherever and for whomever it runs"""
    # Pathspecs count from the folder git runs in
    return git.run("-C", git.up_to_root, *AS_NAMED, "-c", "core.quotepath=off",
                   "-c", f"core.bigFileThreshold={TOO_LARGE}", *DIFF, *options, old, new, "--", *pathspecs,
                   env=DIFF_ENVIRONMENT, keep_cr=True).stdout


def changed_lines(git: Git, old, new, pathspecs, *options):
    """The diff without context. CRLF reads as LF, but a lone CR stays, since what follows it isn't a line of the diff"""
    return show_diff(git, old, new, pathspecs, "-U0", *options).replace("\r\n", "\n")


def changed_files(git: Git, old, new, pathspecs):
    """The files changed from old to new under these pathspecs, each with the number of lines it removed, or None where
    git counts no lines"""
    if not pathspecs:
        return {}
    # Whole lists in one spelling, so that a pathspec that leaves files out never does so for more than it says.
    # -z keeps names as they are; otherwise git quotes non-ASCII ones, and they no longer match as a pathspec
    lists = dict.fromkeys(zip(*map(spellings, pathspecs)))
    out = "".join(show_diff(git, old, new, names, "--numstat", "-z") for names in lists)
    files = [record.split("\t", 2) for record in out.split("\0") if record]
    for _, _, path in files:
        # Not every system can hand such a name back to git, which then finds no such file and shows no change in it
        if not_utf_8(path):
            raise GitError(f"can't tell what changed in {path}: its name isn't UTF-8")
    return {path: None if removed == "-" else int(removed) for _, removed, path in files}


def has_nul(git: Git, commit, path):
    """Whether git would call the file binary going by its content alone"""
    return b"\0" in next(git.parts(f"{commit}:{path}"), b"")


def is_utf_8(git: Git, commit, path):
    try:
        return all(True for _ in codecs.iterdecode(git.parts(f"{commit}:{path}"), "utf-8"))
    except UnicodeDecodeError:
        return False


def too_large(git: Git, commit, path):
    found = git.run(*AS_NAMED, "cat-file", "-s", f"{commit}:{path}", check=False)
    return found.returncode == 0 and int(found.stdout) > TOO_LARGE


def is_data(git: Git, old, new, path):
    """Whether a file git counts no lines in holds none worth comparing, such as an image. Neither an attribute, a
    setting nor what the change makes of the file decides that. Code is data only when it isn't UTF-8 either, as in a
    video that ends in .ts"""
    if not language(path):
        return not is_file(git, old, path) or has_nul(git, old, path) or too_large(git, old, path)
    return all(has_nul(git, commit, path) and not is_utf_8(git, commit, path)
               for commit in (old, new) if is_file(git, commit, path))


def batches(paths):
    """The files in lists that are each short enough for one command"""
    batch, length = [], 0
    for path in paths:
        if batch and length + len(path) > MOST_NAMES:
            yield batch
            batch, length = [], 0
        batch.append(path)
        length += len(literal(path)) + 1
    if batch:
        yield batch


def literal(path):
    if "\\" not in path:
        return f":(literal){path}"
    # On Windows git takes \ in a pathspec for /, and finds no such file
    return ":(glob)" + re.sub(r"[*?[\\]", lambda found: "?" if found[0] == "\\" else f"[{found[0]}]", path)


@functools.lru_cache(maxsize=1)
def hidden_before(git: Git, old, new):
    """The changed test code that the tree before the change itself told git to show no lines of"""
    paths = [path for path in changed_files(git, old, new, TEST_FILES) if language(path)]
    tree, kind = git.out("rev-parse", f"{old}^{{tree}}"), git.out("rev-parse", "--show-object-format")
    objects = git.out("rev-parse", "--path-format=absolute", "--git-path", "objects")
    found = set()
    # An empty repo, since git would go by this one's info/attributes too, which an agent can write and no commit shows
    with tempfile.TemporaryDirectory(prefix="plyline-") as folder:
        own = {"GIT_DIR": folder, "GIT_INDEX_FILE": f"{folder}/index", "GIT_ATTR_NOSYSTEM": "1"}
        git.run("init", "-q", "--bare", "--template=", f"--object-format={kind}", env=own)
        own["GIT_OBJECT_DIRECTORY"] = objects
        git.run("read-tree", tree, env=own)
        for batch in batches(paths):
            out = git.run(*AS_NAMED, "-c", "core.attributesFile=/dev/null", "check-attr", "--cached", "-z", "diff",
                          "--", *batch, env=own, keep_cr=True).stdout.split("\0")
            found |= {path for path, value in zip(out[::3], out[2::3]) if value == "unset"}
    return found


def is_hidden_data(git: Git, old, new, path, hunks):
    """Whether lines of code that can't be read were never meant to be, as in a minified file in another encoding"""
    return any(not_utf_8("".join(hunk)) for hunk in hunks) and path in hidden_before(git, old, new)


def removed_lines(git: Git, old, new, path):
    """The lines removed from this file from old to new that no added line in the same hunk resembles"""
    found = [hunk for _, hunk in hunks(changed_lines(git, old, new, [literal(path)], "--text"))]
    if language(path) and is_hidden_data(git, old, new, path, found):
        return 0
    return sum(unmatched(path, hunk) for hunk in found)


def signed(path, hunk, sign):
    """The lines a hunk removes or adds, as the file's language reads them"""
    lines = [line[1:] for line in hunk if line.startswith(sign)]
    if language(path) in CR_ENDS_LINES:
        return [part for line in lines for part in line.split("\r")]
    return [line.replace("\r", " ") for line in lines]


def unmatched(path, hunk):
    added = [line.strip() for line in signed(path, hunk, "+")]
    count = 0
    for line in (line.strip() for line in signed(path, hunk, "-")):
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
        if removed == 0 or removed is None and is_data(git, old, new, path):
            continue
        if removed is None and any(too_large(git, commit, path) for commit in (old, new)):
            # Code gets a marker instead
            if not language(path):
                found[path] = max(1, sum(part.count(b"\n") for part in git.parts(f"{old}:{path}")))
            continue
        if lost := removed_lines(git, old, new, path):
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


def tautology(path, line):
    """Whether the line is a tautological boolean assertion that always passes"""
    pattern = TAUTOLOGIES.get(language(path))
    return bool(pattern and re.match(pattern, line.lstrip()))


def _skip_ws_and_comments(text, pos):
    """Index of the next character in text at or after pos that isn't whitespace or a // or /* */ comment"""
    n = len(text)
    while pos < n:
        if text[pos].isspace():
            pos += 1
        elif text.startswith("//", pos):
            end = text.find("\n", pos + 2)
            pos = n if end == -1 else end + 1
        elif text.startswith("/*", pos):
            end = text.find("*/", pos + 2)
            if end == -1:
                return n
            pos = end + 2
        else:
            break
    return pos


def _brace_body_empty(text, open_brace):
    """Whether the { ... } block starting at open_brace holds only comments, whitespace, or a bare return"""
    pos = _skip_ws_and_comments(text, open_brace + 1)
    if pos < len(text) and text[pos] == "}":
        return True
    if text.startswith("return", pos):
        after = pos + 6
        if after == len(text) or not (text[after].isalnum() or text[after] == "_"):
            pos = _skip_ws_and_comments(text, after)
            if pos < len(text) and text[pos] == ";":
                pos = _skip_ws_and_comments(text, pos + 1)
            if pos < len(text) and text[pos] == "}":
                return True
    return False


def _matching_paren(text, open_paren):
    """Index of the ')' matching the '(' at open_paren, or -1 if unmatched"""
    depth, i, n = 0, open_paren, len(text)
    quote = None
    while i < n:
        ch = text[i]
        if quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ("'", '"', "`"):
            quote = ch
        elif text.startswith("//", i):
            end = text.find("\n", i + 2)
            i = n if end == -1 else end + 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end == -1:
                return -1
            i = end + 2
            continue
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _is_abstractmethod(node):
    for dec in node.decorator_list:
        if isinstance(dec, ast.Name) and dec.id == "abstractmethod":
            return True
        if isinstance(dec, ast.Attribute) and dec.attr == "abstractmethod":
            return True
    return False


def _is_noop_stmt(stmt):
    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
        return True
    if isinstance(stmt, ast.Return) and (
        stmt.value is None or (isinstance(stmt.value, ast.Constant) and stmt.value.value is None)
    ):
        return True
    return False


def _python_empty_tests(text):
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    found = []

    def scan(stmts):
        for node in stmts:
            if isinstance(node, ast.ClassDef):
                scan(node.body)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if not node.name.startswith("test") or _is_abstractmethod(node):
                    continue
                body = node.body
                if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    body = body[1:]
                if all(_is_noop_stmt(stmt) for stmt in body):
                    found.append(node.name)

    scan(tree.body)
    return found


def _js_empty_tests(text):
    found = []
    for match in re.finditer(r"^[ \t]*(?:it|test)(?:\.concurrent)?(?:\.each)?\s*\(", text, re.MULTILINE):
        call_open = match.end() - 1
        if match[0].rstrip().endswith(".each("):
            after_each = _matching_paren(text, call_open)
            if after_each == -1:
                continue
            pos = _skip_ws_and_comments(text, after_each + 1)
            if pos >= len(text) or text[pos] != "(":
                continue
            call_open = pos
        call_close = _matching_paren(text, call_open)
        if call_close == -1:
            continue
        call = text[call_open:call_close + 1]
        named = QUOTED.search(call)
        name = named[2] if named else match[0].strip()
        # Find the callback's opening brace after the test title, skipping => or { inside the title string
        start = named.end() if named else 0
        cb = re.search(r"(?:=>|function(?:\s+\w+)?\s*\([^)]*\)(?:\s*:[^{;]+)?)\s*\{", call[start:])
        if cb and _brace_body_empty(text, call_open + start + cb.end() - 1):
            found.append(name)
    return found


def _go_empty_tests(text):
    found = []
    for match in re.finditer(r"^[ \t]*func\s+(Test\w*)\s*\(", text, re.MULTILINE):
        close = _matching_paren(text, match.end() - 1)
        if close == -1:
            continue
        pos = _skip_ws_and_comments(text, close + 1)
        if pos < len(text) and text[pos] == "{" and _brace_body_empty(text, pos):
            found.append(match[1])
    return found


def _rust_empty_tests(text):
    found = []
    for match in re.finditer(r"^[ \t]*#\[(?:\w+::)*test\b[^\n]*", text, re.MULTILINE):
        pos = _skip_ws_and_comments(text, match.end())
        should_panic = False
        while pos < len(text) and text.startswith("#[", pos):
            end = text.find("]", pos + 2)
            if end == -1:
                break
            if "should_panic" in text[pos:end + 1]:
                should_panic = True
            pos = _skip_ws_and_comments(text, end + 1)
        if should_panic:
            continue
        fn = re.match(r"(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+(\w+)\s*\(", text[pos:])
        if not fn:
            continue
        close = _matching_paren(text, pos + fn.end() - 1)
        if close == -1:
            continue
        brace = re.search(r"[{;]", text[close + 1:])
        if brace and brace[0] == "{" and _brace_body_empty(text, close + 1 + brace.start()):
            found.append(fn[1])
    return found


def _jvm_empty_tests(text):
    found = []
    for match in re.finditer(r"^[ \t]*@(?:Test|ParameterizedTest)\b[^\n]*", text, re.MULTILINE):
        pos = _skip_ws_and_comments(text, match.end())
        while pos < len(text) and text[pos] == "@":
            end = text.find("\n", pos)
            if end == -1:
                pos = len(text)
                break
            pos = _skip_ws_and_comments(text, end + 1)
        sig = re.match(r"[^;{}]*?(\w+)\s*\(", text[pos:])
        if not sig:
            continue
        close = _matching_paren(text, pos + sig.end() - 1)
        if close == -1:
            continue
        brace = re.search(r"[{;]", text[close + 1:])
        if brace and brace[0] == "{" and _brace_body_empty(text, close + 1 + brace.start()):
            found.append(sig[1])
    return found


def _ruby_block_empty(lines, start):
    for line in lines[start:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if re.match(r"end\b", stripped):
            return True
        if stripped in ("return", "nil"):
            continue
        return False
    return False


def _ruby_empty_tests(text):
    found = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^[ \t]*def\s+(test_\w*)\b", line)
        if m:
            if _ruby_block_empty(lines, i + 1):
                found.append(m[1])
            continue
        m = re.match(r"^[ \t]*(?:it|test)\b(.*)", line)
        if not m:
            continue
        rest = m[1]
        named = QUOTED.search(rest)
        name = named[2] if named else line.strip()
        brace = rest.find("{")
        if brace != -1:
            if _brace_body_empty(rest, brace):
                found.append(name)
        elif re.search(r"\bdo(?:\s*\|[^|]*\|)?\s*(?:#.*)?$", rest):
            if _ruby_block_empty(lines, i + 1):
                found.append(name)
    return found


EMPTY_CHECKERS = {
    "python": _python_empty_tests,
    "js": _js_empty_tests,
    "go": _go_empty_tests,
    "rust": _rust_empty_tests,
    "jvm": _jvm_empty_tests,
    "ruby": _ruby_empty_tests,
}


def empty_tests(lang, text):
    """Names of tests in text whose body does nothing"""
    checker = EMPTY_CHECKERS.get(lang)
    return checker(text) if checker and text else []


class Tests(NamedTuple):
    """The tests a change declares and no longer declares, the markers it adds, and hollow tests it introduces,
    each as (path, name or line)"""
    added: list
    removed: list
    markers: list
    hollow: list = []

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
        """Whether a person approves the change: it removes more tests than it adds, adds a marker, or leaves hollow tests"""
        return len(self.removed) > len(self.added) or bool(self.markers) or bool(self.hollow)

    def losing(self):
        """The files that lose more tests than they gain, gain a marker, or introduce a hollow test"""
        net = Counter(path for path, _ in self.removed)
        net.subtract(path for path, _ in self.added)
        return ({path for path, count in net.items() if count > 0}
                | {path for path, _ in self.markers}
                | {path for path, _ in self.hollow})


def parsable(text):
    """The text with a letter for each byte that isn't UTF-8, which in the middle of a name would end the parsing, and
    another character for a NUL, which ast.parse refuses with another error in each Python"""
    # A different one for each byte, or tests whose names differ only there would count as the same
    return re.sub("[\udc80-\udcff]", lambda byte: chr(ord(byte[0]) - 0xdc80 + ord("\u0400")),
                  text.replace("\0", "\ufffd"))


def test_changes(git: Git, old, new):
    """The tests the change from old to new declares and no longer declares, in the languages it reads"""
    # Without rename detection a moved test shows as removed here and added there, so it nets out
    tests = Tests([], [], [], [])
    touched = []
    readable = []
    for path, removed in changed_files(git, old, new, TEST_FILES).items():
        if not language(path) or removed is None and is_data(git, old, new, path):
            continue
        if removed is None and any(too_large(git, commit, path) for commit in (old, new)):
            tests.markers.append((path, UNREAD))
        else:
            readable.append(path)
    for path, hunk in code_hunks(git, old, new, readable):
        if path not in touched[-1:]:
            touched.append(path)
        for sign, found in (("-", tests.removed), ("+", tests.added)):
            lines = signed(path, hunk, sign)
            for i, line in enumerate(lines):
                name = declaration(path, line, lines[i + 1] if i + 1 < len(lines) else "")
                if name:
                    found.append((path, name))
        # Here a CR starts a line in every language: a marker it hides matters more than one it makes out of a comment
        for line in (part for line in hunk if line.startswith("+") for part in line[1:].split("\r")):
            if marker(path, line):
                tests.markers.append((path, line.strip()))
            if tautology(path, line):
                tests.hollow.append((path, line.strip()))
    # Compare empty test bodies in the whole file so emptying an existing test is caught even when its header didn't move
    for path in touched:
        new_text = read_file(git, new, path)
        if new_text is None:
            continue
        lang = language(path)
        before = Counter(empty_tests(lang, parsable(read_file(git, old, path) or "")))
        for name in empty_tests(lang, parsable(new_text)):
            if before[name]:
                before[name] -= 1
            else:
                tests.hollow.append((path, f"{name} (empty)"))
    return tests


def code_hunks(git: Git, old, new, paths):
    """Each hunk of these files, as the file and its lines"""
    for batch in batches(paths):
        # The names and lines found go into a commit message, which can't hold a NUL
        diff = changed_lines(git, old, new, map(literal, batch), "--text").replace("\0", "\ufffd")
        for path, group in itertools.groupby(hunks(diff), key=lambda one: one[0]):
            # The name of a file that is now a folder also stands for the files in it, which have a turn of their own
            if path not in batch:
                continue
            found = [hunk for _, hunk in group]
            if is_hidden_data(git, old, new, path, found):
                continue
            # A name can hold a letter that isn't one here, so a test could come or go unseen
            if any(not_utf_8("".join(hunk)) for hunk in found):
                raise GitError(f"can't tell which tests change in {path}: the lines that change aren't all UTF-8")
            yield from ((path, hunk) for hunk in found)


def test_diff(git: Git, old, new):
    """The whole change to the test files, for a person to read; no digest comes from it"""
    large = [path for path, removed in changed_files(git, old, new, TEST_FILES).items()
             if removed is None and any(too_large(git, commit, path) for commit in (old, new))]
    # git can't compare those as text, and only says that they differ
    others = TEST_FILES + [literal(path).replace(":(", ":(exclude,", 1) for path in large]
    return show_diff(git, old, new, others, "--text") + "".join(
        show_diff(git, old, new, map(literal, batch)) for batch in batches(large))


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
        notes += [f"hollow test: {item}" for where, item in tests.hollow if where == path]
        described[path] = f"{path} ({'; '.join(notes)})" if notes else path
    return described


def loses_tests(found, tests):
    """Whether the files found, or those that make a person approve the change, lose test lines or tests, or gain a
    marker or a hollow test"""
    return any(found.values()) or tests.blocks() or any(path in found for path, _ in tests.lost())


def is_file(git: Git, commit, path):
    """Whether the commit has a file at the path; a folder a command names, such as tests in -s tests, isn't one"""
    found = git.run(*AS_NAMED, "cat-file", "-t", f"{commit}:{path}", check=False)
    return found.returncode == 0 and found.stdout.strip() == "blob"


def blob(git: Git, commit, path):
    """The file's object id in the commit, or None when the commit doesn't have it"""
    found = git.run("rev-parse", "--verify", "-q", f"{commit}:{path}", check=False)
    return found.stdout.strip() if found.returncode == 0 else None


def read_file(git: Git, commit, path):
    """The file's text in the commit, or None when the commit doesn't have it"""
    found = git.run(*AS_NAMED, "cat-file", "-p", f"{commit}:{path}", check=False)
    return found.stdout if found.returncode == 0 else None


def digest(git: Git, old, head, paths):
    """A short hash of the task's own changes to the files, which a reason or a person's approval names.

    An update from the base leaves it as it is, even one that changes other lines of these files; a change the task
    makes to one of them, or another file found, changes it.
    """
    changes = [f"{path}\0{own_changes(git, old, head, path)}" for path in sorted(paths)]
    return hashlib.sha256("\0".join(changes).encode("utf-8", "surrogateescape")).hexdigest()[:8]


def own_changes(git: Git, old, head, path):
    """The lines the task adds and removes in the file, or its content at head when git shows no lines"""
    diff = changed_lines(git, old, head, [literal(path)], "--numstat", "-p").strip()
    if diff.startswith("-"):
        # git counts no lines in a file for its content, where every byte matters, but also for an attribute
        if any(has_nul(git, commit, path) or too_large(git, commit, path) for commit in (old, head)):
            return blob(git, head, path) or "deleted"
        diff = changed_lines(git, old, head, [literal(path)], "--text").strip()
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
