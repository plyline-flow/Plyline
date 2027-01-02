"""Settings, read from git config so they look the same in every shell and stay out of the repo's files"""
import re
from typing import List, NamedTuple

from . import risk
from .git import Git

DEFAULTS = {
    "remote": "origin",
    "base": "plyline/beta",
    "every": "10",  # seconds between looks at a lock someone else holds
    "turn": "60",  # seconds a lock may go unrenewed before its holder counts as gone
    "stale": "2h",  # idle time after which list marks a task stalled
    "timeout": "90m",  # how long wait waits at most
}
UNITS = {"": 1, "s": 1, "m": 60, "h": 3600}
# plyline.check set to this alone: the person chose to merge without checks, and each merge records that. It stays a
# value of plyline.check so that the setting agents look for still says Plyline is on
NO_CHECK = "none"
SELF_APPROVE = "plyline.selfApprove"
UPDATE_CHECK = "plyline.updateCheck"
SHARE_HISTORY = "plyline.shareHistory"
BATCH = "plyline.batch"


def seconds(text):
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smh]?)\s*", text)
    if not match:
        raise ValueError(f"not a duration: {text!r} (examples: 30, 90s, 10m, 3h)")
    return float(match.group(1)) * UNITS[match.group(2)]


class Settings(NamedTuple):
    remote: str
    base: str
    checks: List[str]
    risk_paths: List[str]
    every: float
    turn: float
    stale: float
    timeout: float
    self_approve: bool
    update_check: bool
    share_history: bool
    batch: bool

    @property
    def unchecked(self):
        return self.checks == [NO_CHECK]

    @property
    def commands(self):
        """The check commands, without the none that only marks a merge unchecked, so no file named none counts"""
        return [command for command in self.checks if command != NO_CHECK]


def self_approve(git: Git):
    """Whether the reason an agent writes for lost tests stands for a person's approval"""
    found = git.run("config", "--type=bool", "--get", SELF_APPROVE, check=False)
    # git ends with 1 when the setting isn't there, and with another code when its value is no boolean
    if found.returncode not in (0, 1):
        raise ValueError(f"{SELF_APPROVE} is neither true nor false; set it with plyline init --self-approve or"
                         f" --no-self-approve, or remove it with git config --unset {SELF_APPROVE}")
    return found.stdout.strip() == "true"


def update_check(git: Git):
    """Whether list and start look on PyPI for a newer plyline; on unless set to false"""
    found = git.run("config", "--type=bool", "--get", UPDATE_CHECK, check=False)
    if found.returncode not in (0, 1):
        raise ValueError(f"{UPDATE_CHECK} is neither true nor false; turn the check off with git config {UPDATE_CHECK}"
                         f" false, or remove it with git config --unset {UPDATE_CHECK}")
    return found.stdout.strip() != "false"


def share_history(git: Git):
    """Whether plyline wait sends this clone's history of waits to the remote"""
    found = git.run("config", "--type=bool", "--get", SHARE_HISTORY, check=False)
    if found.returncode not in (0, 1):
        raise ValueError(f"{SHARE_HISTORY} is neither true nor false; set it with plyline init --share-history or"
                         f" --no-share-history, or remove it with git config --unset {SHARE_HISTORY}")
    return found.stdout.strip() == "true"


def batch(git: Git):
    """Whether tasks of this clone that wait at the same time are checked and merged together"""
    found = git.run("config", "--type=bool", "--get", BATCH, check=False)
    if found.returncode not in (0, 1):
        raise ValueError(f"{BATCH} is neither true nor false; set it with plyline init --batch or --no-batch, or remove"
                         f" it with git config --unset {BATCH}")
    return found.stdout.strip() == "true"


def load(git: Git):
    def value(name):
        return git.config(f"plyline.{name}", DEFAULTS[name])

    # Setting any risky path replaces the defaults, so a repo can also drop one of them
    risk_paths = git.config_all("plyline.riskPath") or risk.RISK_PATHS
    return Settings(value("remote"), value("base"), git.config_all("plyline.check"), risk_paths,
                    seconds(value("every")), seconds(value("turn")), seconds(value("stale")), seconds(value("timeout")),
                    self_approve(git), update_check(git), share_history(git), batch(git))
