"""The line list and start print when PyPI has a newer plyline, looked up at most once a day"""
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

from . import VERSION
from .settings import Settings

# Only the tests point it elsewhere, at a server of their own
URL = os.environ.get("PLYLINE_UPDATE_URL", "https://pypi.org/pypi/plyline/json")
TIMEOUT = 2  # seconds: list and start are run all day, and PyPI being slow must not make them slow
DAY = 24 * 3600


def cache_file():
    if os.name == "nt":
        folder = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    else:
        folder = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(folder) / "plyline" / "newest-release"


def release(text):
    """The numbers of a final release such as 1.2.3, so 1.10 comes after 1.9 and 1.0 equals 1.0.0; None for a
    pre-release or anything else"""
    if not re.fullmatch(r"\d+(\.\d+)*", text):
        return None
    numbers = [int(part) for part in text.split(".")]
    while len(numbers) > 1 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


def newest(project):
    """The newest final release in PyPI's JSON about the project, or "" when it has none"""
    # pip skips a yanked release, so upgrading to one would do nothing and the notice would never go away
    found = [version for version, files in project["releases"].items()
             if release(version) and any(not file.get("yanked") for file in files)]
    return max(found, key=release, default="")


def newest_release():
    """The newest release, from the cache while it is less than a day old; "" when the last lookup failed"""
    path = cache_file()
    if path.is_file() and 0 <= time.time() - path.stat().st_mtime < DAY:
        return path.read_text(encoding="utf-8")
    found = ""
    try:
        with urllib.request.urlopen(URL, timeout=TIMEOUT) as response:
            found = newest(json.load(response))
    finally:
        # A failed lookup is kept too, so an offline machine waits for it once a day and not on every command
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(found, encoding="utf-8")
    return found


def notice(settings: Settings):
    """Prints to stderr, so the output agents read from list and start stays as it was"""
    if not settings.update_check:
        return
    try:
        found = newest_release()
    # Optional news must never stop or fail the command it rides on: no network, a proxy page instead of JSON, JSON
    # of another shape or a cache folder that can't be written all mean no notice, and nothing else changes
    except Exception:
        return
    final, candidate, _ = VERSION.partition("rc")
    installed, latest = release(final), release(found)
    # A release candidate such as 1.2.0rc1 comes before 1.2.0
    if installed and latest and (latest > installed or (candidate and latest == installed)):
        # A candidate is installed by its exact version, which uv tool upgrade and pipx upgrade then keep to
        how = ('uv tool install --upgrade plyline, or pipx install --force plyline, whichever installed it, with'
               ' "plyline[dashboard]" for plyline if you use the dashboard.' if candidate else
               "uv tool upgrade plyline, or pipx upgrade plyline, whichever installed it.")
        print(f"Plyline: {VERSION} -> {found} available. To upgrade: {how}"
              " Agents: tell the person once, and don't upgrade it on your own.", file=sys.stderr)
