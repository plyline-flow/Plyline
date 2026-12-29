"""What is left behind when the dashboard is killed or its terminal goes away: nothing"""
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

import scene  # noqa: F401 - puts the helpers of tests/ on the path
from support import INSTALLED, PYTHON, SRC, PlylineTest, git, plyline_command

PATIENCE = 60
# Beats while it runs, so that a test can tell whether it still does on every platform
HANG = '''import sys, time
while True:
    with open(sys.argv[1], "a") as file:
        file.write("x")
    time.sleep(0.05)
'''
# The command with a screen that needs no terminal, and a signal once git waits for the remote
HEADLESS = '''import os, signal, sys, threading, time
from unittest import mock
from plyline import cli
from plyline.dashboard.screen import Dashboard
run = Dashboard.run

def end():
    while not os.path.exists(sys.argv[2]):
        time.sleep(0.05)
    signal.raise_signal(int(sys.argv[1]))

threading.Thread(target=end, daemon=True).start()
with mock.patch.object(Dashboard, "run", lambda app: run(app, headless=True)):
    for name in ("stdin", "stdout", "stderr"):
        setattr(sys, name, mock.Mock(wraps=getattr(sys, name), isatty=lambda: True))
    code = cli.main(["dashboard"])
os._exit(code)
'''


class StoppingTest(PlylineTest):
    def setUp(self):
        super().setUp()
        self.beat = self.tmp / "beat"
        program = self.tmp / "hang.py"
        program.write_text(HANG)
        git(self.main, "remote", "set-url", "origin", "ssh://git.example.invalid/shop")
        command = f'"{Path(PYTHON).as_posix()}" "{program.as_posix()}" "{self.beat.as_posix()}"'
        self.environ = {**os.environ, "CLAUDE_CONFIG_DIR": str(self.tmp / "claude"), "TERM": "xterm-256color",
                        "GIT_SSH_COMMAND": command}
        if not INSTALLED:
            self.environ["PYTHONPATH"] = str(SRC)

    def assertNothingRuns(self):
        size = self.beat.stat().st_size
        time.sleep(0.5)
        self.assertEqual(self.beat.stat().st_size, size, "what git started still runs")
        self.beat.unlink()

    def headless(self, number):
        program = self.tmp / "headless.py"
        program.write_text(HEADLESS)
        done = subprocess.run([PYTHON, str(program), str(int(number)), str(self.beat)], cwd=self.main,
                              env=self.environ, timeout=PATIENCE, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(done.returncode, 128 + number, done.stdout)
        self.assertNothingRuns()

    def test_a_signal_ends_it_and_the_git_it_started(self):
        for number in {signal.SIGTERM, signal.SIGINT, getattr(signal, "SIGHUP", signal.SIGTERM)}:
            with self.subTest(number):
                self.headless(number)

    def test_the_terminal_is_as_before_whichever_way_it_ends(self):
        if sys.platform == "win32":
            # No other process can send a signal there, and none tells that the window closes
            self.assertFalse(hasattr(signal, "SIGHUP"))
            self.headless(signal.SIGTERM)
            return
        for way in (b"q", signal.SIGTERM, signal.SIGHUP):
            with self.subTest(way):
                code, before, after, written = self.at_a_terminal(way)
                self.assertEqual(code, 0 if way == b"q" else 128 + way)
                self.assertEqual(after, before)
                for on, off in ((b"\x1b[?1049h", b"\x1b[?1049l"), (b"\x1b[?25l", b"\x1b[?25h"),
                                (b"\x1b[?1000h", b"\x1b[?1000l"), (b"\x1b[?1003h", b"\x1b[?1003l"),
                                (b"\x1b[?2004h", b"\x1b[?2004l")):
                    self.assertIn(on, written)
                    self.assertGreater(written.rfind(off), written.rfind(on), on)
                self.assertNothingRuns()

    def test_a_terminal_that_is_gone_or_takes_nothing_does_not_keep_it(self):
        if sys.platform == "win32":
            self.headless(signal.SIGTERM)
            return
        for way, number in (("closed", signal.SIGHUP), ("stuck", signal.SIGTERM)):
            with self.subTest(way):
                self.assertEqual(self.at_a_terminal(way)[0], 128 + number)
                self.assertNothingRuns()

    def at_a_terminal(self, way):
        """(exit code, the terminal's settings before and after, all that was written to it)"""
        import fcntl
        import pty
        import struct
        import termios
        ours, theirs = pty.openpty()
        fcntl.ioctl(theirs, termios.TIOCSWINSZ, struct.pack("HHHH", 60, 200, 0, 0))
        before = termios.tcgetattr(theirs)
        # Only the process that leads the terminal's session gets SIGHUP when the terminal closes. The others don't
        # lead, as in a shell: when a leader ends, macOS takes the terminal away from the test, and keeps the process
        # until all it wrote is read
        lead = (lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0)) if way == "closed" else None
        process = subprocess.Popen(plyline_command("dashboard")[0], cwd=self.main, env=self.environ, stdin=theirs,
                                   stdout=theirs, stderr=theirs, start_new_session=True, preexec_fn=lead)
        self.addCleanup(process.kill)
        written, reading = [], way not in ("closed", "stuck")

        def read():
            while reading:
                try:
                    written.append(os.read(ours, 65536))
                except OSError:
                    return

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        deadline = time.monotonic() + PATIENCE
        while not self.beat.exists():
            self.assertLess(time.monotonic(), deadline, b"".join(written))
            time.sleep(0.05)
        if way == "closed":
            os.close(theirs)
            os.close(ours)
        elif way == b"q":
            os.write(ours, way)
        else:
            process.send_signal(signal.SIGTERM if way == "stuck" else way)
        code = process.wait(PATIENCE)
        if way == "closed":
            return code, None, None, b""
        after = termios.tcgetattr(theirs)
        reading = False
        os.close(theirs)
        reader.join(PATIENCE)
        os.close(ours)
        return code, before, after, b"".join(written)


if __name__ == "__main__":
    unittest.main()
