"""The section init writes into AGENTS.md and CLAUDE.md, so agents in the repo know to follow plyline rules"""
import re
from pathlib import Path

START = "<!-- plyline:start -->"
END = "<!-- plyline:end -->"
# Only a pointer: the rules come from the installed plyline, so an upgrade never has to touch the repo. The condition
# keeps the section harmless for teammates whose clones don't use plyline
BODY = """## Plyline

If `git config plyline.check` prints anything in your clone, run `plyline rules` before you start a task and follow the rules it prints. If the `plyline` command is missing, tell the person who gave you the task. If `git config plyline.check` prints nothing, Plyline isn't set up in your clone: ignore this section."""
SECTION = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
FILES = ("AGENTS.md", "CLAUDE.md")
# Claude Code reads only CLAUDE.md when both files exist, unless CLAUDE.md imports AGENTS.md
IMPORTS_AGENTS = re.compile(r"^[ \t]*@(\./)?AGENTS\.md[ \t]*\r?$", re.M)


def _read(path: Path):
    # newline="" keeps the file's own line endings, so a Windows file stays CRLF
    with open(path, encoding="utf-8", newline="") as file:
        return file.read()


def _write(path: Path, text):
    with open(path, "w", encoding="utf-8", newline="") as file:
        file.write(text)


def _section(eol):
    return eol.join([START, *BODY.split("\n"), END])


def _with_section(text):
    eol = "\r\n" if "\r\n" in text else "\n"
    if SECTION.search(text):
        return SECTION.sub(lambda _: _section(eol), text, count=1)
    if text and not text.endswith(eol):
        text += eol
    return text + (eol if text else "") + _section(eol) + eol


def _targets(root: Path):
    present = [root / name for name in FILES if (root / name).exists()]
    if not present:
        return [root / FILES[0]]
    agents = root / "AGENTS.md"
    claude = root / "CLAUDE.md"
    if agents in present and claude in present and IMPORTS_AGENTS.search(_read(claude)):
        present.remove(claude)
    return present


def _has(root: Path):
    return any(SECTION.search(_read(path)) for path in (root / name for name in FILES) if path.exists())


def carry(main: Path, worktree: Path):
    """init writes the section into the main checkout, which can't reach the integration branch: a task worktree
    whose base lacks it gets a copy to commit. A main checkout without it means the person deleted it. Returns the
    files changed"""
    if not _has(main) or _has(worktree):
        return []
    return update(worktree, add=True)


def update(root: Path, add):
    """Rewrites the section where it is; with add, also puts it where agents would miss it. Returns the files changed"""
    targets = _targets(root) if add else []
    present = [root / name for name in FILES if (root / name).exists()]
    changed = []
    for path in dict.fromkeys([*present, *targets]):
        text = _read(path) if path.exists() else ""
        if path not in targets and not SECTION.search(text):
            continue
        new = _with_section(text)
        if new != text:
            _write(path, new)
            changed.append(path.name)
    return changed
