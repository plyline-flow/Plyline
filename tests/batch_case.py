"""Shared setup for the tests of plyline.batch: real plyline wait processes that run at once, and a check that counts how
often it ran and can be held up"""
import contextlib
import json
import subprocess
import time
from pathlib import Path
from typing import List

from support import BASE, CHECK_COMMAND, INSTALLED, PYTHON, SRC, LockHolder, PlylineTest, Result, git, plyline_command

LONG = 90
# Long enough that a test which has to sit through it fails
NEVER = 600


def task_files(name, text="def main(): pass\n"):
    return {f"feature_{name}.py": text}


class BatchCase(PlylineTest):
    def setUp(self):
        super().setUp()
        self.runs, self.hold, self.started = (self.tmp / name for name in ("check_runs", "hold", "started"))
        # While the hold file is there, the check goes no further once it left the started file
        script = self.tmp / "counting_check.py"
        script.write_text(
            "import json, os, subprocess, time\n"
            "head = subprocess.run(['git', 'rev-parse', 'HEAD'], stdout=subprocess.PIPE, check=True).stdout\n"
            "seen = {**{k: v for k, v in os.environ.items() if k.startswith('PLYLINE_')}, 'HEAD': head.decode().strip()}\n"
            f"open({str(self.runs)!r}, 'a').write(json.dumps(seen) + '\\n')\n"
            f"if os.path.exists({str(self.hold)!r}):\n"
            f"    open({str(self.started)!r}, 'w').close()\n"
            f"while os.path.exists({str(self.hold)!r}):\n"
            "    time.sleep(0.05)\n")
        self.counting = f'"{PYTHON}" "{script}"'
        self.set_up_batches(self.main)
        self.seeded = self.sha(f"refs/heads/{BASE}")
        self.outputs = 0

    def set_up_batches(self, clone, batch="true"):
        git(clone, "config", "--unset-all", "plyline.check")
        for command in (self.counting, CHECK_COMMAND):
            git(clone, "config", "--add", "plyline.check", command)
        git(clone, "config", "plyline.batch", batch)

    def checks(self):
        """What each run of the check saw"""
        return [json.loads(line) for line in self.runs.read_text().splitlines()] if self.runs.exists() else []

    def wait_in_background(self, worktree, *args, settle=NEVER, longest=NEVER, settings=None, env=None):
        """plyline wait with the seconds it gives others to join replaced. settings and env are for this wait alone"""
        command, environ = plyline_command()
        environ.update(env or {})
        if INSTALLED:
            python = next(path for path in Path(INSTALLED).parent.iterdir() if path.stem == "python")
        else:
            python = PYTHON
            environ = {**environ, "PYTHONPATH": str(SRC)}
        for n, (key, value) in enumerate((settings or {}).items()):
            environ.update({f"GIT_CONFIG_KEY_{n}": key, f"GIT_CONFIG_VALUE_{n}": value, "GIT_CONFIG_COUNT": str(n + 1)})
        self.outputs += 1
        out = self.tmp / f"wait-{self.outputs}.out"
        with open(out, "w") as file:
            process = subprocess.Popen(
                [str(python), "-c", "import sys\nfrom plyline import batching, cli\n"
                 f"batching.SETTLE, batching.LONGEST = {settle}, {longest}\nsys.exit(cli.main(sys.argv[1:]))",
                 "wait", *args], cwd=worktree, env=environ, stdout=file, stderr=subprocess.STDOUT)
        process.out = out
        self.addCleanup(self.end, process)
        return process

    @staticmethod
    def end(process):
        if process.poll() is None:
            process.kill()
        process.wait()

    def result(self, process, timeout=LONG):
        try:
            process.wait(timeout)
        except subprocess.TimeoutExpired:
            self.fail(f"plyline wait didn't end:\n{process.out.read_text()}")
        return Result(process.returncode, process.out.read_text())

    def until(self, happened, what, timeout=LONG):
        deadline = time.monotonic() + timeout
        while not happened():
            self.assertLess(time.monotonic(), deadline, f"{what} didn't happen")
            time.sleep(0.05)

    def in_line(self, clone=None) -> List[dict]:
        found = []
        for path in (Path(clone or self.main) / ".git" / "plyline" / "batch").glob("*/line/*.json"):
            with contextlib.suppress(OSError, ValueError):  # just being written, or gone by now
                found.append(json.loads(path.read_text()))
        return found

    def wait_for_line(self, *branches):
        self.until(lambda: {entry["branch"] for entry in self.in_line()} >= set(branches), f"{branches} in line")

    def wait_for_check(self):
        """Until the check that is held up runs"""
        self.until(self.started.exists, "the check")
        self.started.unlink()

    def line_up(self, worktrees, **options):
        """Starts a wait for each {branch: worktree}, which all stand in line before any of them gets the lock"""
        with LockHolder(self.store):
            waits = {branch: self.wait_in_background(worktree, **options) for branch, worktree in worktrees.items()}
            self.wait_for_line(*worktrees)
        return waits

    def line_up_behind(self, first, worktrees, **options):
        """line_up, in the order given, with the lock going to the first as the others rarely look whether it is free"""
        rarely = {"settings": {"plyline.every": "5"}}
        waits = {}
        with LockHolder(self.store):
            for branch, worktree in worktrees.items():
                waits[branch] = self.wait_in_background(worktree, **({} if branch == first else rarely), **options)
                self.wait_for_line(branch)
        return waits

    def checked_together(self, worktrees, **options):
        """line_up, with the check they share held up: until go_on()"""
        self.hold.touch()
        waits = self.line_up(worktrees, **options)
        self.wait_for_check()
        return waits

    def go_on(self):
        self.hold.unlink()

    def messages(self, since=None):
        return [git(self.store, "log", "-1", "--format=%B", sha) for sha in self.merges(since or self.seeded)]

    def merged_branches(self):
        """The branches merged since the start, by the subjects of the base's first-parent commits"""
        return [message.splitlines()[0].split()[1] for message in self.messages()]

    def batch_ids(self):
        return [[line.partition(": ")[2] for line in message.splitlines() if line.startswith("batch: ")]
                for message in self.messages()]

    def assertAllMerged(self, waits):
        for branch, wait in waits.items():
            self.assertExit(self.result(wait), 0, f"{branch} merged into {BASE}")
            self.assertNotIn(f"refs/heads/{branch}", self.refs())
            self.assertNotIn(f"refs/plyline/work/{branch}", self.refs())

    def checker(self, waits):
        """(branch, wait) of the one that runs the check now"""
        found = [(branch, wait) for branch, wait in waits.items() if "tasks together" in wait.out.read_text()]
        self.assertEqual(len(found), 1, [wait.out.read_text() for wait in waits.values()])
        return found[0]
