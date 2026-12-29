"""How the dashboard reads git and this machine's files again and again, whatever goes wrong with either"""
import json
import os
import sys
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from support import BASE, PYTHON, SRC, PlylineTest, git, write

sys.path.insert(0, str(SRC))

from plyline import settings  # noqa: E402
from plyline.dashboard import feed as feeds  # noqa: E402
from plyline.dashboard.background_git import BackgroundGit, batch_ssh  # noqa: E402
from plyline.dashboard.board import EventKind, Stage  # noqa: E402
from plyline.dashboard.feed import Feed  # noqa: E402
from plyline.git import Git, GitError  # noqa: E402

# Beats while it runs, so that a test can tell whether it still does on every platform
HANG = '''import sys, time
while True:
    with open(sys.argv[1], "a") as file:
        file.write("x")
    time.sleep(0.05)
'''
PATIENCE = 60


def until(holds, what):
    deadline = time.monotonic() + PATIENCE
    while not holds():
        if time.monotonic() > deadline:
            raise AssertionError(f"waited {PATIENCE}s for {what}")
        time.sleep(0.02)


class GitTest(PlylineTest):
    def hanging(self, **options):
        """A git whose remote never answers, and the file that grows as long as what it waits for runs"""
        program, beat = self.tmp / "hang.py", self.tmp / "beat"
        program.write_text(HANG)
        git(self.main, "remote", "set-url", "origin", "ssh://git.example.invalid/shop")
        command = f'"{Path(PYTHON).as_posix()}" "{program.as_posix()}" "{beat.as_posix()}"'
        patched = mock.patch.dict(os.environ, {"GIT_SSH_COMMAND": command})
        patched.start()
        self.addCleanup(patched.stop)
        made = BackgroundGit(self.main, **options)
        self.addCleanup(made.close)
        return made, beat

    def assertStopped(self, beat):
        size = beat.stat().st_size
        time.sleep(0.5)
        self.assertEqual(beat.stat().st_size, size, "what git started still runs")

    def ssh_told(self, prefix="", **environ):
        """What git gives ssh and the environment it runs in, seen by a stand-in named ssh"""
        folder = self.tmp / "bin"
        folder.mkdir(exist_ok=True)
        with open(folder / "ssh", "w", newline="\n") as file:
            file.write('#!/bin/sh\n{ printf "%s\\n" "$*"; env; } > "$0.told"\nexit 1\n')
        os.chmod(folder / "ssh", 0o755)
        git(self.main, "remote", "set-url", "origin", "ssh://git.example.invalid/shop")
        path = {"PATH": f"{folder}{os.pathsep}{os.environ['PATH']}"}
        given = {name: value.format(ssh=(folder / "ssh").as_posix()) for name, value in environ.items()}
        with mock.patch.dict(os.environ, {**path, **given}):
            with self.assertRaises(GitError):
                BackgroundGit(self.main).remote_refs("refs/heads/*")
        return (folder / "ssh.told").read_text(errors="replace")


class BackgroundGitTest(GitTest):
    def test_it_reads_the_same_as_the_git_of_the_other_commands(self):
        found = BackgroundGit(self.main).remote_refs("refs/heads/*")
        self.assertIn(f"refs/heads/{BASE}", found)
        self.assertEqual(found, Git(self.main).remote_refs("refs/heads/*"))

    def test_a_remote_that_never_answers_ends_with_an_error_and_leaves_nothing_running(self):
        # Long enough for a slow machine to start git, the shell and Python
        hanging, beat = self.hanging(timeout=10)
        with self.assertRaisesRegex(GitError, "git ls-remote gave no answer for 10s"):
            hanging.remote_refs("refs/heads/*")
        self.assertStopped(beat)

    def test_a_fetch_may_take_longer_than_the_rest(self):
        hanging, _ = self.hanging(timeout=0.01, fetch_timeout=3)
        hanging._ssh = {}  # asking git for the ssh command would take longer than the time allowed here
        with self.assertRaisesRegex(GitError, "git fetch gave no answer for 3s"):
            hanging.fetch(f"refs/heads/{BASE}")

    def test_closing_ends_a_running_command_at_once_and_refuses_new_ones(self):
        hanging, beat = self.hanging(timeout=PATIENCE)
        results = {}

        def read():
            try:
                hanging.remote_refs("refs/heads/*")
            except GitError as error:
                results["error"] = error

        thread = threading.Thread(target=read)
        thread.start()
        until(beat.exists, "git to start ssh")
        hanging.close()
        thread.join(PATIENCE / 2)
        self.assertFalse(thread.is_alive())
        self.assertIn("error", results)
        self.assertStopped(beat)
        with self.assertRaises(GitError):
            hanging.out("--version")

    def test_nothing_can_ask_for_a_password(self):
        told = self.ssh_told(GIT_ASKPASS="ask", SSH_ASKPASS="ask")
        self.assertIn("BatchMode=yes", told.splitlines()[0])
        for line in ("GIT_TERMINAL_PROMPT=0", "GIT_ASKPASS=", "GIT_OPTIONAL_LOCKS=0", "SSH_ASKPASS_REQUIRE=never"):
            self.assertIn(line, told.splitlines())

    def test_the_persons_own_ssh_command_stays_and_gets_the_option_too(self):
        told = self.ssh_told(GIT_SSH_COMMAND='"{ssh}" -i key').splitlines()[0]
        self.assertIn("-i key -o BatchMode=yes", told)
        git(self.main, "config", "core.sshCommand", f'"{(self.tmp / "bin" / "ssh").as_posix()}" -i other')
        self.assertIn("-i other -o BatchMode=yes", self.ssh_told().splitlines()[0])

    def test_a_command_that_may_not_take_the_option_stays_as_it_is(self):
        for command in ("plink -batch", "/usr/bin/my-wrapper", "ssh -i key; true", "ssh 'unclosed", "", "A=1 ssh"):
            with self.subTest(command):
                self.assertIsNone(batch_ssh(command))
        self.assertEqual(batch_ssh("C:/OpenSSH/ssh.exe -v"), "C:/OpenSSH/ssh.exe -v -o BatchMode=yes")

    def test_bytes_that_are_no_utf_8_do_not_end_the_read(self):
        blob = self.tmp / "blob"
        blob.write_bytes(b"caf\xe9\n")
        sha = git(self.main, "hash-object", "-w", str(blob))
        self.assertEqual(BackgroundGit(self.main).out("cat-file", "blob", sha), "caf\udce9")


class FeedTest(GitTest):
    def setUp(self):
        super().setUp()
        self.now = time.time()
        self.config = self.tmp / "claude"
        (self.config / "projects").mkdir(parents=True)
        patched = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.config)})
        patched.start()
        self.addCleanup(patched.stop)

    def feed(self, path=None, **options):
        path = path or self.main
        loaded = settings.load(Git(path))
        feed = Feed(BackgroundGit(path, loaded.remote), loaded, clock=lambda: self.now, **options)
        self.addCleanup(feed.stop)
        return feed

    def agent(self, name, ago, folder=None):
        """The records of one that finished that many seconds ago, working in the folder"""
        there = self.config / "projects" / "-work" / "5e55" / "subagents"
        there.mkdir(parents=True, exist_ok=True)
        at = datetime.fromtimestamp(self.now - ago, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        records = [{"type": "user", "timestamp": at, "message": {"role": "user", "content": "Go"}}]
        if folder:
            records.append({"type": "assistant", "timestamp": at, "cwd": str(self.main), "message": {
                "role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "Edit",
                                                  "input": {"file_path": str(Path(folder) / "login.txt")}}]}})
        path = there / f"agent-{name}.jsonl"
        path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
        path.with_name(f"agent-{name}.meta.json").write_text(json.dumps({"description": name, "finished": True}))
        for file in (path, path.with_name(f"agent-{name}.meta.json")):
            os.utime(file, (self.now - ago, self.now - ago))

    def read(self, feed):
        feed.read_remote()
        feed.read_local()
        return feed.look

    def test_a_task_and_the_branch_it_goes_to_show_after_one_read(self):
        self.start("feat/login", {"login.txt": "a\n"}, title="Login")
        look = self.read(self.feed())
        self.assertEqual([(row.branch, row.title) for row in look.board.tasks], [("feat/login", "Login")])
        self.assertEqual((look.target, look.read_at, look.trouble), ("main", self.now, None))

    def test_without_bases_those_of_the_tasks_show_too(self):
        git(self.main, "push", "-q", "origin", "origin/main:refs/heads/next")
        self.assertExit(self.plyline(self.main, "start", "feat/a", "A", "a", "--base", "next"), 0)
        self.assertEqual([base.name for base in self.read(self.feed()).board.bases], [BASE, "next"])
        self.assertEqual([base.name for base in self.read(self.feed(bases=[BASE])).board.bases], [BASE])

    def start_on_next(self, branch="feat/a"):
        """A task that merges into an integration branch other than plyline.base"""
        if not self.sha("refs/heads/next"):
            git(self.main, "push", "-q", "origin", "origin/main:refs/heads/next")
        return self.start(branch, {f"{Path(branch).name}.txt": "a\n"}, base="next")

    def bases(self, feed):
        look = self.read(feed)
        self.assertEqual((look.trouble, look.local_trouble, look.missing), (None, None, ()))
        return [base.name for base in look.board.bases]

    def test_a_base_stays_after_its_last_task_merged_until_that_is_delivered(self):
        worktree = self.start_on_next()
        feed, given = self.feed(), self.feed(bases=[BASE])
        self.assertEqual((self.bases(feed), self.bases(given)), ([BASE, "next"], [BASE]))
        self.assertExit(self.plyline(worktree, "wait"), 0)
        for _ in range(2):
            self.assertEqual((self.bases(feed), self.bases(given)), ([BASE, "next"], [BASE]))
        board = feed.look.board
        self.assertEqual([(row.branch, row.into) for row in board.done], [("feat/a", "next")])
        self.assertEqual([item.base for item in board.attention], ["next"])
        self.assertIn(EventKind.MERGED, [event.kind for event in board.events])

        git(self.remote, "update-ref", "refs/heads/main", "refs/heads/next")
        self.assertEqual(self.bases(feed), [BASE])
        self.start_on_next("feat/b")
        self.assertEqual(self.bases(feed), [BASE, "next"])

    def test_a_base_that_is_deleted_after_its_last_task_merged_goes(self):
        worktree = self.start_on_next()
        feed = self.feed()
        self.read(feed)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertEqual(self.bases(feed), [BASE, "next"])
        git(self.remote, "update-ref", "-d", "refs/heads/next")
        self.assertEqual(self.bases(feed), [BASE])

    def test_the_target_stays_what_it_was_when_the_dashboard_opened(self):
        git(self.main, "config", "plyline.remote", ".")
        git(self.main, "branch", BASE, f"origin/{BASE}")
        feed = self.feed()
        self.assertEqual(self.read(feed).target, "main")
        git(self.main, "switch", "-q", "-c", "side")
        self.assertEqual(self.read(feed).target, "main")
        self.assertEqual(self.read(self.feed()).target, "side")
        self.assertEqual(self.read(self.feed(into="main")).target, "main")

    def test_a_base_that_does_not_exist_is_named(self):
        self.assertEqual(self.read(self.feed(bases=[BASE, "typo"])).missing, ("typo",))
        self.assertEqual(self.read(self.feed()).missing, ())
        git(self.main, "config", "plyline.base", "nowhere")
        self.assertEqual(self.read(self.feed()).missing, ("nowhere",))

    def test_a_remote_that_fails_keeps_what_was_known_until_it_answers_again(self):
        self.start("feat/login", {"login.txt": "a\n"})
        feed = self.feed()
        self.read(feed)
        read_at = self.now
        self.now += 300
        moved = self.remote.rename(self.tmp / "away")
        look = self.read(feed)
        self.assertEqual([row.branch for row in look.board.tasks], ["feat/login"])
        self.assertEqual(look.read_at, read_at)
        self.assertIn("can't read origin", look.trouble)
        self.assertNotIn("\n", look.trouble)
        moved.rename(self.remote)
        look = self.read(feed)
        self.assertEqual((look.trouble, look.read_at), (None, self.now))

    def test_this_machines_side_goes_on_while_the_remote_fails(self):
        self.start("feat/login", {"login.txt": "a\n"})
        feed = self.feed()
        self.assertEqual(self.read(feed).board.running, 0)
        self.remote.rename(self.tmp / "away")
        self.agent("a1", 5)
        look = self.read(feed)
        self.assertIn("can't read origin", look.trouble)
        self.assertEqual([agent.id for agent in look.board.unmatched], ["a1"])

    def test_a_read_counts_from_when_it_began(self):
        """What happens while git reads may be missing from what it read"""
        feed = self.feed()
        began, read = self.now, feeds.overview.read

        def slowly(*given):
            self.now += 40
            return read(*given)

        with mock.patch.object(feeds.overview, "read", slowly):
            self.assertEqual(self.read(feed).read_at, began)

    def test_a_tasks_agents_are_remembered_for_seven_days(self):
        folder = self.start("feat/login", {"login.txt": "a\n"})
        for name, days in (("new", 6.9), ("old", 7.1)):
            self.agent(name, days * 24 * 3600, folder)
        row, = self.read(self.feed()).board.tasks
        self.assertEqual([agent.id for agent in row.agents], ["new"])

    def test_a_remote_that_never_answered_leaves_no_board_but_a_reason(self):
        self.remote.rename(self.tmp / "away")
        look = self.read(self.feed())
        self.assertIsNone(look.board)
        self.assertIn("can't read origin", look.trouble)

    def test_whatever_a_read_raises_becomes_a_line_and_the_next_read_tries_again(self):
        self.start("feat/login", {"login.txt": "a\n"})
        feed = self.feed()
        self.read(feed)
        with mock.patch.object(feeds.overview, "read", side_effect=RuntimeError("odd\nthing")):
            look = self.read(feed)
        self.assertEqual(look.trouble, "RuntimeError: odd thing")
        with mock.patch.object(feeds.wait_state, "read", side_effect=RuntimeError("odd")):
            look = self.read(feed)
        self.assertEqual((look.trouble, look.local_trouble), (None, "RuntimeError: odd"))
        self.assertEqual(len(look.board.tasks), 1)
        self.assertIsNone(self.read(feed).local_trouble)

    def test_tasks_show_though_the_agents_cannot_be_read(self):
        self.start("feat/login", {"login.txt": "a\n"})
        feed = self.feed()
        with mock.patch.object(feeds.ClaudeSource, "read", side_effect=RuntimeError("odd")):
            look = self.read(feed)
        self.assertEqual(len(look.board.tasks), 1)
        self.assertIn("RuntimeError: odd", look.board.problem)
        self.assertIsNone(self.read(feed).board.problem)

    def test_events_stay_after_what_they_were_about_is_over(self):
        worktree = self.start("feat/login", {"FAIL": ""})
        self.assertExit(self.plyline(worktree, "wait"), 2)
        feed = self.feed()
        self.now = time.time()
        self.assertIs(self.read(feed).board.tasks[0].stage, Stage.FAILED)
        write(worktree, {"FAIL": None}, "fix it")
        self.push(worktree)
        self.now = time.time()
        look = self.read(feed)
        self.assertIsNot(look.board.tasks[0].stage, Stage.FAILED)
        self.assertTrue(any("check failed" in event.text for event in look.board.events))

    def test_it_reads_on_by_itself_and_a_new_task_shows(self):
        feed = self.feed()
        feed.start()
        until(lambda: feed.look.board, "the first read")
        self.start("feat/login", {"login.txt": "a\n"})
        until(lambda: feed.look.board.tasks, "the new task")

    def test_a_slow_remote_does_not_hold_up_this_machines_side(self):
        feed = self.feed()
        self.read(feed)
        hanging, beat = self.hanging(timeout=PATIENCE)
        feed.git = hanging
        feed.start()
        until(beat.exists, "git to start ssh")
        looks = [feed.look]
        until(lambda: feed.look is not looks[0], "another look at this machine")
        feed.stop()
        self.assertStopped(beat)

    def test_a_repo_of_its_own_is_read_as_often_as_this_machine(self):
        self.assertEqual(self.feed().remote_every, max(feeds.SHORTEST, 0.2))
        git(self.main, "config", "plyline.remote", ".")
        self.assertEqual(self.feed().remote_every, feeds.LOCAL_EVERY)
        self.assertLess(feeds.LOCAL_EVERY, 5)


if __name__ == "__main__":
    unittest.main()
