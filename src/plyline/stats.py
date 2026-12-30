"""plyline stats: where the waits of this clone, or of all that share them, spent their time"""
import os
import statistics
import sys
import time
from typing import List

from . import shared_history, wait_history
from .git import Git
from .wait_history import Entry
from .wait_state import APPROVAL, CHECKING, WAITING

DAY = 24 * 60 * 60
# How each exit code reads in the list of results; the rest count as stopped for another reason
RESULTS = {2: "check failed", 4: "timed out", 5: "conflict", 10: "needs approval", 11: "needs a reason"}
OTHER = "other"


def clock(seconds):
    """65 as 1:05 and 3665 as 1:01:05"""
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def result(entry: Entry):
    if entry.code == 0:
        return "merged" if entry.merged else "already merged"
    return RESULTS.get(entry.code, OTHER)


def queued(entry: Entry):
    """Seconds the wait stood in the queue, or None when it never got that far: one that ends for want of a reason
    looks at the remote in the same phase, but never asked for the lock"""
    if entry.spent(CHECKING) is None and entry.code != 4:
        return None
    return entry.spent(WAITING)


def crowded(entries: List[Entry]):
    """How many checks began while another task waited for the same integration branch, and how many began at all"""
    checks = [(entry, phase.start) for entry in entries for phase in entry.phases if phase.name == CHECKING]

    def waited(other: Entry, moment):
        return any(phase.name == WAITING and phase.start <= moment < phase.end for phase in other.phases)
    found = sum(any(other.base == entry.base and other.branch != entry.branch and queued(other) is not None
                    and waited(other, moment) for other in entries) for entry, moment in checks)
    return found, len(checks)


def report(entries: List[Entry], days, where="this clone"):
    period = f"the last {days} {'day' if days == 1 else 'days'}"
    if not entries:
        return (f"No plyline wait ended in {where} in {period}. Each one is recorded when it ends, since the"
                " plyline that has this command.")
    lines = [f"plyline wait in {where}, {period}: {len(entries)} {'run' if len(entries) == 1 else 'runs'}", ""]
    rows = [("lock wait", [queued(entry) for entry in entries]),
            ("check", [entry.spent(CHECKING) for entry in entries]),
            ("approval", [entry.spent(APPROVAL) for entry in entries])]
    lines.append(f"{'':<10}{'median':>10}{'longest':>10}{'total':>11}")
    for name, spent in rows:
        spent = [seconds for seconds in spent if seconds is not None]
        cells = [clock(of(spent)) for of in (statistics.median, max, sum)] if spent else ["-"] * 3
        lines.append(f"{name:<10}{cells[0]:>10}{cells[1]:>10}{cells[2]:>11}")
    counts = {}
    for name in ("merged", "already merged", *RESULTS.values(), OTHER):
        count = sum(result(entry) == name for entry in entries)
        if count:
            counts[name] = count
    lines += ["", "Results: " + ", ".join(f"{name} {count}" for name, count in counts.items())]
    checked = sum(entry.spent(CHECKING) or 0 for entry in entries)
    failed = sum(entry.spent(CHECKING) or 0 for entry in entries if entry.code == 2)
    if checked:
        lines.append(f"Failed checks took {clock(failed)} of the {clock(checked)} spent checking")
    found, checks = crowded(entries)
    if checks:
        lines.append(f"Checks that began while another task waited: {found} of {checks} ({found / checks:.0%})")
    return "\n".join(lines)


def show(git: Git, days, as_json, everywhere=False):
    since, where = time.time() - days * DAY, "this clone"
    if everywhere:
        entries = shared_history.read(git, since)
        clones = len({entry.clone for entry in entries})
        where = f"{clones} clones" if clones > 1 else "1 clone" if clones else "any clone that shares its history"
    else:
        entries = wait_history.read(git.common_dir(), since)
    if as_json:
        try:
            for entry in entries:
                print(wait_history.as_line(entry))
        except BrokenPipeError:
            # Whoever reads has enough, such as head. Python would fail again when it flushes stdout at the end
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    else:
        print(report(entries, days, where))
