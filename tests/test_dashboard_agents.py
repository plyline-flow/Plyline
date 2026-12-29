"""Claude Code's subagent transcripts, read from made-up records laid out the way Claude Code writes them"""
import errno
import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from support import ROOT

sys.path.insert(0, str(ROOT / "src"))

from plyline.dashboard import places, sessions  # noqa: E402
from plyline.dashboard.claude_source import ClaudeSource, State  # noqa: E402

NOW = float(int(time.time()))  # the files these tests write are as new as the times in them
SESSION = "11111111-aaaa-4aaa-8aaa-111111111111"
OTHER_SESSION = "22222222-bbbb-4bbb-8bbb-222222222222"
BRANCHES = ["feat/login", "feat/search"]


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def user(at, text="Do the task", **more):
    return {"type": "user", "timestamp": stamp(at), "message": {"role": "user", "content": text}, **more}


def tool(at, name, cwd=None, **given):
    content = [{"type": "tool_use", "id": "t", "name": name, "input": given}]
    record = {"type": "assistant", "timestamp": stamp(at), "message": {"role": "assistant", "content": content}}
    if cwd is not None:
        record["cwd"] = str(cwd)
    return record


def interrupted(at, how=" for tool use"):
    return user(at, [{"type": "text", "text": f"[Request interrupted by user{how}]"}])


def goto(at, folder, started_in):
    """A command that names the folder it works in, from an agent that was started in another"""
    return tool(at, "Bash", started_in, command=f"cd {folder.as_posix()} && ls")


def state_of(linux, windows=State.UNKNOWN, other=None):
    """The state to expect on the platform the tests run on. Windows never tells whether a process is alive"""
    return {"linux": linux, "win32": windows}.get(sessions.sys.platform, other or linux)


def platform(name):
    """Makes only the check of a session's process believe it runs on this platform"""
    return mock.patch.object(sessions, "sys", types.SimpleNamespace(platform=name))


def lines(records):
    return "".join(json.dumps(record) + "\n" for record in records)


class Case(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve()
        self.config = self.root / "claude"
        self.sessions = self.config / "sessions"
        self.sessions.mkdir(parents=True)
        self.repo = self.root / "shop"
        (self.repo / ".git").mkdir(parents=True)
        self.worktrees = self.root / "shop-worktrees"
        self.login = self.worktrees / "feat-login"
        self.search = self.worktrees / "feat-search"
        self.source = self.new_source()

    def new_source(self, **options):
        return ClaudeSource(self.repo / ".git", self.worktrees, config=self.config, **options)

    def folder(self, session=SESSION, project="-work"):
        path = self.config / "projects" / project / session / "subagents"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def agent(self, name, records, session=SESSION, folder=None, meta=True, **more):
        folder = folder or self.folder(session)
        path = folder / f"agent-{name}.jsonl"
        path.write_text(lines(records), encoding="utf-8")
        if meta:
            self.meta(path, **more)
        return path

    def meta(self, path, description="Build it", finished=True, **more):
        data = {"agentType": "implementer", "description": description, "model": "claude-x", **more}
        if finished:
            data["finished"] = True
        path.with_name(path.name[:-len(".jsonl")] + ".meta.json").write_text(json.dumps(data), encoding="utf-8")

    def session(self, pid=None, session=SESSION, **more):
        pid = os.getpid() if pid is None else pid
        data = {"pid": pid, "sessionId": session, "startedAt": int((NOW - 9000) * 1000), **more}
        (self.sessions / f"{pid}.json").write_text(json.dumps(data), encoding="utf-8")

    def append(self, path, text):
        with open(path, "ab") as file:
            file.write(text.encode("utf-8"))

    def read(self, source=None, now=NOW, branches=BRANCHES):
        return (source or self.source).read(branches, now=now)

    def agents(self, **options):
        return {agent.id: agent for agent in self.read(**options).agents}

    def only(self, **options):
        agents = self.read(**options).agents
        self.assertEqual(len(agents), 1, agents)
        return agents[0]


class ReadingAnAgent(Case):
    def test_reports_what_the_meta_file_and_the_records_say(self):
        self.agent("a1", [user(NOW - 100), tool(NOW - 50, "Read", file_path=str(self.login / "cart.py"))])
        agent = self.only()
        self.assertEqual((agent.id, agent.session, agent.kind, agent.description, agent.model),
                         ("a1", SESSION, "implementer", "Build it", "claude-x"))
        self.assertEqual((agent.started, agent.last_active, agent.action), (NOW - 100, NOW - 50, "Read: cart.py"))
        self.assertIs(agent.state, State.FINISHED)
        self.assertEqual((agent.branch, agent.elsewhere), ("feat/login", False))

    def test_starts_at_the_first_user_record_not_at_a_command_queued_hours_before(self):
        queued = {"type": "attachment", "timestamp": stamp(NOW - 20000), "attachment": {"type": "queued_command"}}
        self.agent("a1", [queued, user(NOW - 100), user(NOW - 80)])
        self.assertEqual(self.only().started, NOW - 100)

    def test_takes_the_latest_time_in_the_records_even_when_they_go_back_in_time(self):
        path = self.agent("a1", [user(NOW - 100), tool(NOW - 20, "Read", file_path="/x/new.py"),
                                 tool(NOW - 60, "Read", file_path="/x/old.py")])
        os.utime(path, (NOW, NOW))
        agent = self.only()
        self.assertEqual((agent.last_active, agent.action), (NOW - 20, "Read: new.py"))

    def test_describes_each_kind_of_action_on_one_short_line(self):
        for name, given, expected in [
                ("Bash", {"command": "git status\nrm x"}, "Bash: git status"),
                ("Bash", {"command": "\n\n  make test  "}, "Bash: make test"),
                ("Bash", {"command": "ls", "description": "See files"}, "Bash: See files"),
                ("Edit", {"file_path": "/a/b/cart.py", "new_string": "secret body"}, "Edit: cart.py"),
                ("Write", {"file_path": "C:\\a\\b\\cart.py", "content": "secret body"}, "Write: cart.py"),
                ("NotebookEdit", {"notebook_path": "/a/n.ipynb"}, "NotebookEdit: n.ipynb"),
                ("SubagentHandback", {"message": "secret body"}, "SubagentHandback"),
                ("Bash", {"command": 7}, "Bash")]:
            with self.subTest(name=name, given=given):
                self.agent("a1", [user(NOW - 9), tool(NOW - 5, name, **given)])
                self.assertEqual(self.only(source=self.new_source()).action, expected)
        self.agent("a1", [user(NOW - 9), tool(NOW - 5, "Bash", command="x" * 5000)])
        self.assertLessEqual(len(self.only().action), 80)

    def test_shows_the_first_command_after_those_that_only_prepare(self):
        for command, action in [
                ("cd /work/shop && make test", "make test"),
                ("cd /work/shop; make test", "make test"),
                ("cd /work/shop\nmake test\nmake lint", "make test"),
                ("cd '/work/a && b; c' && make", "make"),
                (r"cd /work/a\;b && make", "make"),
                ("cd $(git root; true) && make", "make"),
                ("ulimit -v 2097152; export A=1 B='x; y'\n\n  cd /work && make", "make"),
                ("cd /work && make && cd /", "make && cd /"),
                ("cd /work\nexport A=1", "cd /work"),
                ("cd /work &&", "cd /work &&"),
                ("cd", "cd"),
                ("cd /work || make", "cd /work || make"),
                ("cd 'unclosed && make", "cd 'unclosed && make"),
                ("S=/tmp/work; make", "make"),
                ("S=/tmp/work\nmake", "make"),
                ("A=1 B='x y' C=\"$(git root)\" make test", "make test"),
                ("A=`git root` ; make", "make"),
                ("set -euo pipefail; shopt -s nullglob\nmake", "make"),
                ("A=1\nB=2", "A=1"),
                ("A=1 || make", "A=1 || make"),
                ("make A=1", "make A=1"),
                ("a-b=1 make", "a-b=1 make"),
                ("cdk deploy; make", "cdk deploy; make"),
                ("export-notes; make", "export-notes; make")]:
            with self.subTest(command):
                self.agent("a1", [user(NOW - 9), tool(NOW - 5, "Bash", command=command)])
                self.assertEqual(self.only().action, f"Bash: {action}")

    def test_finds_the_command_in_a_very_long_one_quickly(self):
        many = 200_000
        for command in ("cd a;" * many, "cd " + "a" * many + " |", "cd " + "'a'" * many + "'", "cd " + "$(" * many,
                        "cd " + "\\" * many + "|", "cd" + " " * many + "|", "cd " + "$(a" * many, "a=1 " * many,
                        "a=" + "b" * many + "|", "a=1" + " " * many + "|", "a=" + "'b'" * many + "'", "a" * many):
            with self.subTest(command[:12]):
                self.agent("a1", [user(NOW - 9), tool(NOW - 5, "Bash", command=command)])
                started = time.process_time()
                self.assertTrue(self.only().action.startswith(f"Bash: {command[:2]}"))
                self.assertLess(time.process_time() - started, 5)

    def test_lets_no_control_character_or_escape_sequence_through(self):
        dirty = "\x1b[31mred\x1b[0m\x1b]0;title\x07\r\nnext\t\u202eback\x9b2J\ud800"
        self.agent("a1", [user(NOW - 9), tool(NOW - 5, dirty, description=dirty)], description=dirty,
                   agentType=dirty, model=dirty)
        agent = self.only()
        for text in (agent.action, agent.description, agent.kind, agent.model):
            self.assertTrue(text.isprintable(), ascii(text))
            text.encode("utf-8")
            self.assertIn("red", text)
            self.assertNotIn("[31m", text)

    def test_keeps_text_in_other_languages(self):
        self.agent("a1", [user(NOW - 9)], description="T1 登入 é")
        self.assertEqual(self.only().description, "T1 登入 é")


class ReadingOnlyWhatIsNew(Case):
    def test_picks_up_added_records_and_a_change_of_state(self):
        self.session()
        path = self.agent("a1", [user(NOW - 100)], finished=False)
        self.assertIs(self.only().state, state_of(State.RUNNING))
        self.append(path, lines([tool(NOW - 1, "Bash", command=f"cd {self.login.as_posix()}", description="make")]))
        self.meta(path)
        agent = self.only()
        self.assertEqual((agent.action, agent.branch, agent.state), ("Bash: make", "feat/login", State.FINISHED))
        self.meta(path, finished=False)  # woken up by a message
        self.assertIs(self.only().state, state_of(State.RUNNING))

    def test_reads_no_byte_twice(self):
        path = self.agent("a1", [user(NOW - 100), tool(NOW - 50, "Bash", command="one")])
        self.read()
        loads = json.loads
        with mock.patch("plyline.dashboard.transcript.json.loads", side_effect=loads) as parsed:
            self.read()
            self.assertEqual(parsed.call_count, 0)
            self.append(path, lines([tool(NOW - 40, "Bash", command="two")]))
            self.assertEqual(self.only().action, "Bash: two")
            self.assertEqual(parsed.call_count, 1)

    def test_leaves_a_half_written_line_for_the_next_read(self):
        path = self.agent("a1", [user(NOW - 100), tool(NOW - 50, "Bash", command="one")])
        added = lines([tool(NOW - 40, "Bash", command="二")]).replace("\\u4e8c", "二").encode("utf-8")
        cut = added.index("二".encode("utf-8")) + 1  # in the middle of a character
        with open(path, "ab") as file:
            file.write(added[:cut])
        self.assertEqual(self.only().action, "Bash: one")
        with open(path, "ab") as file:
            file.write(added[cut:])
        self.assertEqual(self.only().action, "Bash: 二")
        self.assertEqual(self.read().skipped, 0)

    def test_starts_over_when_the_file_was_cut_short_or_replaced(self):
        old = [user(NOW - 100), tool(NOW - 90, "Read", file_path=str(self.search / "a-longer-name-than-the-next.py"))]
        shorter = [user(NOW - 80), tool(NOW - 70, "Read", file_path=str(self.login / "a.py"))]
        longer = shorter + [tool(NOW - 60 + step, "Read", file_path=str(self.login / "a.py")) for step in range(9)]
        for name, new in (("cut", shorter), ("rewritten", longer)):
            with self.subTest(name):
                source = self.new_source()
                self.agent("a1", old)
                self.assertEqual(self.only(source=source).branch, "feat/search")
                self.agent("a1", new)
                agent = self.only(source=source)
                self.assertEqual((agent.started, agent.branch, agent.action), (NOW - 80, "feat/login", "Read: a.py"))

    def test_drops_an_agent_whose_file_is_gone(self):
        path = self.agent("a1", [user(NOW - 100)])
        self.assertEqual(len(self.read().agents), 1)
        path.unlink()
        self.assertEqual(self.read().agents, ())

    def test_writes_nothing(self):
        self.session()
        self.agent("a1", [user(NOW - 100)], finished=False)

        def everything():
            return {str(path): (path.stat().st_mtime_ns, path.is_file() and path.read_bytes())
                    for path in self.root.rglob("*")}
        before = everything()
        self.read()
        self.read()
        self.assertEqual(everything(), before)


class WhetherAnAgentStillRuns(Case):
    def state(self, last=NOW - 3000, **options):
        self.agent("a1", [user(last)], finished=False)
        return self.only(**options).state

    def test_runs_while_its_session_does(self):
        self.session()
        self.assertIs(self.state(), state_of(State.RUNNING))

    def test_is_gone_when_no_session_file_is_left(self):
        self.assertIs(self.state(), State.SESSION_GONE)

    def test_does_not_call_an_agent_gone_that_was_just_active(self):
        self.assertIs(self.state(last=NOW - 5), State.UNKNOWN)

    def test_is_gone_when_the_file_was_left_by_a_process_that_ended(self):
        self.session(pid=2 ** 22 + 1)
        self.assertIs(self.state(), state_of(State.SESSION_GONE))

    def test_is_gone_when_the_pid_now_belongs_to_another_process(self):
        self.session(procStart="1")
        # Only Linux tells when a process started, so elsewhere the other process is taken for the session's
        self.assertIs(self.state(), state_of(State.SESSION_GONE, other=State.RUNNING))
        own = Path("/proc/self/stat")
        self.session(procStart=own.read_text().rsplit(")", 1)[1].split()[19] if own.exists() else "2")
        self.assertIs(self.state(), state_of(State.RUNNING))

    def test_a_live_process_wins_over_a_file_left_by_the_session_before_it_was_resumed(self):
        self.session()
        self.session(pid=2 ** 22 + 1)
        self.assertIs(self.state(), state_of(State.RUNNING))

    def test_is_gone_when_the_session_was_resumed_after_the_agent_last_acted(self):
        self.session(startedAt=int((NOW - 1000) * 1000))
        self.assertIs(self.state(), state_of(State.SESSION_GONE))

    def test_is_unknown_for_a_session_in_another_container_or_on_another_machine(self):
        self.session(pid=2 ** 22 + 1, pidDomain="linux:0123456789abcdef:pid:[1]")
        self.assertIs(self.state(), State.UNKNOWN)

    def test_is_unknown_when_the_session_files_are_missing_or_unreadable(self):
        (self.sessions / "7.json").write_text("{half")
        self.assertIs(self.state(), State.UNKNOWN)
        shutil.rmtree(self.sessions)
        self.assertIs(self.state(), State.UNKNOWN)

    def test_is_unknown_on_windows_as_long_as_a_session_file_is_there(self):
        with platform("win32"), mock.patch("os.kill") as kill:
            for more in ({}, {"pid": 2 ** 22 + 1}, {"procStart": "1"}, {"startedAt": int((NOW - 1000) * 1000)}):
                with self.subTest(more):
                    self.session(**more)
                    self.assertIs(self.state(), State.UNKNOWN)
            for path in self.sessions.iterdir():
                path.unlink()
            self.assertIs(self.state(), State.SESSION_GONE)
        kill.assert_not_called()  # it would end the process

    def test_is_unknown_without_a_meta_file(self):
        self.session()
        self.agent("a1", [user(NOW - 100)], meta=False)
        self.assertIs(self.only().state, State.UNKNOWN)


class WhetherAnAgentWasStopped(Case):
    """Stopping an agent leaves its session running and its meta file as it was; only the transcript tells"""
    def setUp(self):
        super().setUp()
        self.session()

    def stopped(self, *after, how=" for tool use", **more):
        note = {"type": "attachment", "timestamp": stamp(NOW - 50), "attachment": {"type": "reminder"}}
        return self.agent("a1", [user(NOW - 100), interrupted(NOW - 60, how), note, *after],
                          **{"finished": False, **more})

    def test_is_stopped_while_its_session_goes_on(self):
        for how in ("", " for tool use"):
            with self.subTest(how):
                self.stopped(how=how)
                self.assertIs(self.only(source=self.new_source()).state, State.STOPPED)

    def test_is_stopped_whatever_became_of_its_session(self):
        self.stopped()
        (self.sessions / f"{os.getpid()}.json").unlink()
        self.assertIs(self.only(now=NOW + 3000).state, State.STOPPED)
        shutil.rmtree(self.sessions)
        self.assertIs(self.only().state, State.STOPPED)

    def test_runs_again_once_a_message_wakes_it_and_then_finishes(self):
        path = self.stopped()
        self.assertIs(self.only().state, State.STOPPED)
        # Its time can be earlier than that of the interruption
        self.append(path, lines([user(NOW - 70, "Go on")]))
        self.assertIs(self.only().state, state_of(State.RUNNING))
        self.append(path, lines([tool(NOW - 5, "Bash", command="make")]))
        self.assertIs(self.only().state, state_of(State.RUNNING))
        self.meta(path)
        self.assertIs(self.only().state, State.FINISHED)

    def test_the_same_words_anywhere_else_do_not_stop_it(self):
        words = "[Request interrupted by user]"
        text = {"type": "text", "text": words}
        result = {"type": "tool_result", "tool_use_id": "t", "is_error": True, "content": words}
        said = {"type": "assistant", "timestamp": stamp(NOW - 9), "message": {"role": "assistant", "content": [text]}}
        for name, record in [
                ("tool output", user(NOW - 9, [result])),
                ("tool output in blocks", user(NOW - 9, [{**result, "content": [text]}])),
                ("part of a prompt", user(NOW - 9, [{"type": "text", "text": f"Why does it say {words}"}])),
                ("a line of a prompt", user(NOW - 9, f"{words}\nWhat is this?")),
                ("next to more text", user(NOW - 9, [text, {"type": "text", "text": "Go on"}])),
                ("its own answer", said),
                ("text of another shape", user(NOW - 9, [{"type": "text", "text": [words]}])),
                ("a file it read", tool(NOW - 9, "Write", file_path="/a", content=words))]:
            with self.subTest(name):
                self.agent("a1", [user(NOW - 100), record], finished=False)
                self.assertIs(self.only(source=self.new_source()).state, state_of(State.RUNNING))

    def test_notices_an_interruption_that_was_written_in_two_parts(self):
        path = self.agent("a1", [user(NOW - 100)], finished=False)
        added = lines([interrupted(NOW - 60)])
        self.append(path, added[:-20])
        self.assertIs(self.only().state, state_of(State.RUNNING))
        self.append(path, added[-20:])
        self.assertIs(self.only().state, State.STOPPED)

    def test_forgets_the_interruption_when_the_file_was_replaced(self):
        self.stopped()
        self.assertIs(self.only().state, State.STOPPED)
        self.agent("a1", [user(NOW - 40)], finished=False)
        self.assertIs(self.only().state, state_of(State.RUNNING))

    def test_a_copy_that_goes_on_in_another_session_counts_not_the_stopped_one(self):
        self.stopped()
        self.session(session=OTHER_SESSION)
        self.agent("a1", [user(NOW - 100), interrupted(NOW - 60), user(NOW - 20, "Go on")], session=OTHER_SESSION,
                   finished=False)
        agent = self.only()
        self.assertEqual((agent.session, agent.state), (OTHER_SESSION, state_of(State.RUNNING)))

    def test_a_stopped_copy_without_a_meta_file_counts_when_it_is_the_newest(self):
        self.agent("a1", [user(NOW - 100)], finished=False)
        remote = self.config / "projects" / "-work" / SESSION / "remote-control" / SESSION / "subagents"
        remote.mkdir(parents=True)
        self.agent("a1", [user(NOW - 100), interrupted(NOW - 60)], folder=remote, meta=False)
        self.assertIs(self.only().state, State.STOPPED)

    def test_is_not_listed_forever_as_one_that_runs_would_be(self):
        self.stopped()
        self.assertEqual(self.read(now=NOW + 2 * 24 * 3600).agents, ())


class WhichAgentsAreListed(Case):
    def test_leaves_out_agents_that_ended_long_ago_but_not_one_still_running(self):
        self.session(startedAt=int((NOW - 300000) * 1000))
        for name, finished in (("old", True), ("quiet", False)):
            path = self.agent(name, [user(NOW - 200000)], finished=finished)
            os.utime(path, (NOW - 200000, NOW - 200000))
        os.utime(self.agent("late", [user(NOW - 200000)]), (NOW, NOW))  # written again long after its last action
        self.assertEqual(set(self.agents()), {"quiet"})
        self.assertEqual(set(self.agents(source=self.new_source(recent=300000))), {"old", "quiet", "late"})

    def test_counts_copies_of_an_agent_once_and_uses_the_newest(self):
        self.session()
        remote = self.config / "projects" / "-work" / SESSION / "remote-control" / SESSION / "subagents"
        remote.mkdir(parents=True)
        early = [user(NOW - 100)]
        self.agent("a1", early, finished=False)
        self.agent("a1", early, folder=remote, meta=False)
        self.agent("a1", early + [tool(NOW - 10, "Bash", command="late")], session=OTHER_SESSION)
        agent = self.only()
        self.assertEqual((agent.session, agent.action, agent.state), (OTHER_SESSION, "Bash: late", State.FINISHED))

    def test_uses_the_meta_file_of_the_session_for_a_newer_remote_control_copy(self):
        remote = self.config / "projects" / "-work" / SESSION / "remote-control" / SESSION / "subagents"
        remote.mkdir(parents=True)
        self.agent("a1", [user(NOW - 100)])
        self.agent("a1", [user(NOW - 100), user(NOW - 90)], folder=remote, meta=False)
        agent = self.only()
        self.assertEqual((agent.last_active, agent.description, agent.state), (NOW - 90, "Build it", State.FINISHED))

    def test_ignores_other_files_next_to_the_transcripts(self):
        (self.folder() / "model-calls").mkdir()
        (self.folder() / "notes.jsonl").write_text(lines([user(NOW)]))
        self.assertEqual(self.read().agents, ())

    def test_reads_from_the_folder_the_environment_names(self):
        self.agent("a1", [user(NOW - 100)])
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.config)}):
            source = ClaudeSource(self.repo / ".git", self.worktrees)
        self.assertEqual(self.only(source=source).id, "a1")


class WhichBranchAnAgentWorksOn(Case):
    def place(self, *records, source=None, branches=BRANCHES, **more):
        self.agent("a1", [user(NOW - 100), *records], **more)
        agent = self.only(source=source or self.new_source(), branches=branches)
        return agent.branch, agent.elsewhere

    def shell(self, command, cwd=None):
        return tool(NOW - 50, "Bash", cwd or self.root, command=command)

    def test_follows_the_folder_a_command_runs_in(self):
        login = self.login.as_posix()
        for command in (f"cd {login}", f"cd '{login}/src' && make", f'make; cd "{login}"\nls', f"(cd {login}; ls)",
                        f"git -C {login} status", f"git -c a=b -C {login}/src log", f"env --chdir={login} make",
                        f"env A=1 --chdir {login} make", f"env -C {login} make", f"FOO=1 git -C {login} log",
                        f"cd {self.worktrees.as_posix()} && cd feat-login", f"cd -- {login}",
                        f"tree={login}\ncd \"$tree\" && ls", f"cd {login} 2>/dev/null",
                        f"if true; then cd {login}; fi", f"export TREE={login}; cd ${{TREE}}/src",
                        f"cat > notes <<EOF && cd {login}\ntext\nEOF"):
            with self.subTest(command):
                self.assertEqual(self.place(self.shell(command)), ("feat/login", False))

    def test_the_folder_it_was_started_in_says_nothing_about_its_branch(self):
        self.assertEqual(self.place(self.shell("ls", self.login), self.shell("make", self.login)), (None, False))

    def test_copes_with_commands_and_paths_without_end(self):
        deep = self.login.as_posix() + "/d" * 50_000
        here = self.shell(f"cd {self.login.as_posix()}")
        for name, record in {
                "a long folder again and again": self.shell("x=" + "a" * 1000 + "\n" + "cd $x;" * 3000),
                "one folder deeper each time": self.shell("cd a;" * 2000),
                "500 folders deeper each time": self.shell("x=" + "y/" * 500 + "\n" + "cd $x;" * 25),
                "a variable twice as long each time": self.shell("x=ab\n" + "x=$x$x\n" * 60 + "cd $x"),
                "one word of many long variables": self.shell("x=" + "a" * 1000 + "\ncd " + "$x" * 9000),
                "a long folder named outright": self.shell(f"cd {deep[:15_000]}"),
                "a deep file": tool(NOW - 50, "Read", self.root, file_path=deep),
                "a deep notebook": tool(NOW - 50, "NotebookEdit", self.root, notebook_path=deep),
                "a deep folder it runs in": self.shell("cd a; ls", deep)}.items():
            with self.subTest(name):
                source = self.new_source()
                self.assertEqual(self.place(record, here, source=source), ("feat/login", False))
                self.assertLessEqual(len(source.places.seen), 25)
                self.assertLessEqual(max(map(len, source.places.seen)), 1000)
        self.assertEqual(self.place(self.shell("env " * 4000 + f"git -C {self.login.as_posix()} log")),
                         ("feat/login", False))

    def test_a_word_of_many_long_variables_stays_short(self):
        words = []

        def unquote(*args, real=places._unquote):
            words.append(real(*args))
            return words[-1]
        for word in ("$x" * 9000, '"' + "$x" * 9000 + '"'):
            for value in ("a" * 1000, "'" + "\\$" * 500 + "'"):
                with self.subTest(word=word[:3], value=value[:3]), mock.patch.object(places, "_unquote", unquote):
                    self.assertEqual(self.place(self.shell(f"x={value}\ncd {word}")), (None, False))
        self.assertLessEqual(max(map(len, words)), 10_000)

    def test_a_folder_relative_to_an_unknown_one_says_nothing(self):
        with mock.patch("os.getcwd", return_value=str(self.login)):
            self.assertEqual(self.place(tool(NOW - 50, "Bash", command="cd src")), (None, False))

    def test_copes_with_a_heredoc_whose_end_mark_has_no_end(self):
        login = self.login.as_posix()
        self.assertEqual(self.place(self.shell("cat <<" + "a" * 9000 + f"\n; cd {login}\n")), ("feat/login", False))

    def test_ignores_a_path_that_is_only_mentioned(self):
        login = self.login.as_posix()
        for command in (f"echo cd {login}", f"echo 'x; cd {login}'", f"cat <<'EOF' > notes\ncd {login}\nEOF",
                        f"cat <<EOF > notes\nnever closed\ncd {login}",
                        f"ls {login}", f"# cd {login}", f"git commit -m 'x\ncd {login}'", f"tar -C {login} -xf a.tar"):
            with self.subTest(command):
                self.assertEqual(self.place(self.shell(command)), (None, False))
        self.assertEqual(self.place(user(NOW - 40, f"cd {login}")), (None, False))

    def test_follows_the_files_it_opens(self):
        for name, key in (("Read", "file_path"), ("Edit", "file_path"), ("Write", "file_path"),
                          ("NotebookEdit", "notebook_path")):
            with self.subTest(name):
                record = tool(NOW - 50, name, self.root, **{key: str(self.login / "src" / "a.py")})
                self.assertEqual(self.place(record), ("feat/login", False))

    def test_trusts_what_a_command_names_over_the_folder_the_session_started_it_in(self):
        inherited = [self.shell("ls", self.search)]
        named = [self.shell(f"cd {self.login.as_posix()} && ls", self.search)] * 3
        self.assertEqual(self.place(*inherited, *named), ("feat/login", False))

    def test_takes_the_worktree_used_most(self):
        used = [self.shell(f"cd {path.as_posix()}") for path in (self.search, self.login, self.login)]
        self.assertEqual(self.place(*used), ("feat/login", False))

    def test_names_only_branches_the_caller_knows(self):
        record = self.shell(f"cd {self.worktrees.as_posix()}/feat-gone")
        self.assertEqual(self.place(record), (None, False))
        record = self.shell(f"cd {self.worktrees.as_posix()}/feat-a-b")
        self.assertEqual(self.place(record, branches=["feat/a-b"]), ("feat/a-b", False))
        self.assertEqual(self.place(record, branches=["feat/a-b", "feat-a/b"]), (None, False))

    def test_marks_an_agent_that_works_in_another_repo(self):
        other = self.root / "blog"
        (other / ".git").mkdir(parents=True)
        self.assertEqual(self.place(self.shell("make", other / "posts")), (None, True))
        self.assertEqual(self.place(self.shell(f"cd {self.root.as_posix()}/blog-worktrees/feat-login")), (None, True))
        mostly_here = [self.shell(f"cd {self.login.as_posix()}")] * 2 + [self.shell("make", other)]
        self.assertEqual(self.place(*mostly_here), ("feat/login", False))
        mostly_there = [self.shell(f"cd {self.login.as_posix()}")] + [self.shell("make", other)] * 2
        self.assertEqual(self.place(*mostly_there), (None, True))

    def test_the_repo_itself_and_its_linked_worktrees_are_not_another_repo(self):
        linked = self.root / "elsewhere"
        linked.mkdir()
        (linked / ".git").write_text(f"gitdir: {(self.repo / '.git' / 'worktrees' / 'x').as_posix()}\n")
        for path in (self.repo, self.repo / "src", linked):
            with self.subTest(path):
                self.assertEqual(self.place(self.shell("ls", path)), (None, False))

    def test_compares_windows_paths_the_way_windows_does(self):
        source = ClaudeSource("C:/Work/Shop/.git", "C:/Work/Shop-worktrees", config=self.config)
        for record in (tool(NOW - 50, "Bash", "c:\\work\\shop-worktrees\\Feat-Login\\src", command="ls"),
                       tool(NOW - 50, "Read", file_path="C:\\Work\\Shop-worktrees\\feat-login\\a.py"),
                       tool(NOW - 50, "Bash", "C:\\Work", command='cd "C:\\Work\\Shop-worktrees\\feat-login"'),
                       tool(NOW - 50, "Bash", "C:\\Work", command="cd /c/Work/Shop-worktrees/feat-login"),
                       tool(NOW - 50, "Bash", "C:\\Work", command="git -C Shop-worktrees/feat-login log")):
            with self.subTest(record):
                started = tool(NOW - 60, "Bash", "C:\\Work", command="ls")
                self.assertEqual(self.place(started, record, source=source), ("feat/login", False))


class MatchingAReviewByItsNumber(Case):
    def work(self, name, path, description, at=NOW - 100, **more):
        self.agent(name, [user(at), goto(at + 1, path, self.root)], description=description, **more)

    def review(self, description="Review T6", at=NOW - 50, **options):
        self.work("review", self.repo, description, at=at)
        return self.agents(**options)["review"].branch

    def test_uses_the_branch_of_the_one_agent_with_the_same_number(self):
        self.work("a1", self.login, "T6 login page")
        self.work("a2", self.search, "T7 search")
        self.assertEqual(self.review("審查 T6"), "feat/login")

    def test_finds_the_number_on_an_agent_that_ended_long_ago(self):
        self.work("a1", self.login, "T6 login page")
        os.utime(self.folder() / "agent-a1.jsonl", (NOW - 200000, NOW - 200000))
        self.assertEqual(self.review(), "feat/login")

    def test_does_not_guess(self):
        self.assertIsNone(self.review())
        self.work("a1", self.login, "T6 login page")
        self.assertIsNone(self.review("Review the plan"))
        self.assertIsNone(self.review("Review T60"))
        self.assertIsNone(self.review("Review T6b"))
        self.assertIsNone(self.review("Review T6 and T7"))
        self.work("a2", self.search, "T6 again, for the other plan")
        self.assertIsNone(self.review())

    def test_the_folder_an_agent_was_started_in_reaches_no_other_agent(self):
        started = [user(NOW - 100), tool(NOW - 90, "Bash", self.login, command="ls")]
        self.agent("a1", started, description="T6 login page")
        self.assertIsNone(self.review())
        self.assertIsNone(self.agents()["a1"].branch)

    def test_takes_only_agents_that_started_before_it(self):
        self.work("old", self.worktrees / "feat-gone", "T6 of the plan before", at=NOW - 900)
        self.work("review-old", self.repo, "Review T6", at=NOW - 800)
        self.work("new", self.login, "T6 login page", at=NOW - 100)
        self.assertEqual(self.review(), "feat/login")
        self.assertIsNone(self.agents()["review-old"].branch)

    def test_goes_before_another_repo_the_reviewer_compares_with(self):
        self.work("a1", self.login, "T6 login page")
        (self.root / "blog" / ".git").mkdir(parents=True)
        there = [tool(NOW - 80, "Bash", self.root, command=f"cd {self.root.as_posix()}/blog")] * 3
        here = tool(NOW - 80, "Bash", self.root, command=f"git -C {self.repo.as_posix()} diff")
        for used, expected in (([*there, here], ("feat/login", False)), (there, (None, True))):
            with self.subTest(expected):
                self.agent("review", [user(NOW - 90), *used], description="Review T6")
                review = self.agents(source=self.new_source())["review"]
                self.assertEqual((review.branch, review.elsewhere), expected)
        stayed = [tool(NOW - 80, "Bash", self.repo, command="git show")] * 9
        self.agent("review", [user(NOW - 90), *stayed, *there], description="Review T6")
        self.assertEqual(self.agents()["review"].branch, "feat/login")
        self.agent("other", [user(NOW - 100), *there], description="T6 in the blog")
        self.agent("review", [user(NOW - 90), *there, here], description="Review T6")
        self.assertIsNone(self.agents()["review"].branch)

    def test_does_not_look_in_another_session(self):
        self.work("a1", self.login, "T6 login page", session=OTHER_SESSION)
        self.assertIsNone(self.review())

    def test_does_not_take_an_acceptance_criterion_for_a_task(self):
        self.work("a1", self.login, "Build AC1")
        self.assertIsNone(self.review("Check AC1"))


class WhenTheRecordsCantBeRead(Case):
    def test_tells_no_agents_from_nothing_to_read(self):
        self.assertIsNotNone(self.read().problem)
        self.folder()
        snapshot = self.read()
        self.assertEqual((snapshot.agents, snapshot.problem), ((), None))

    def test_reports_a_projects_path_that_is_not_a_folder(self):
        (self.config / "projects").write_text("")
        self.assertIsNotNone(self.read().problem)

    def test_reports_transcripts_of_which_none_makes_sense(self):
        (self.folder() / "agent-a1.jsonl").write_text('{"version": 9}\n[]\nnot json\n')
        snapshot = self.read()
        self.assertEqual((snapshot.agents, snapshot.skipped), ((), 1))
        self.assertIsNotNone(snapshot.problem)
        self.agent("a2", [user(NOW - 10)])
        snapshot = self.read()
        self.assertEqual((len(snapshot.agents), snapshot.skipped, snapshot.problem), (1, 1, None))

    def test_shows_a_new_agent_before_its_first_record(self):
        self.session()
        self.agent("a1", [], finished=False)
        agent = self.only()
        self.assertEqual((agent.state, agent.started, agent.action), (state_of(State.RUNNING), None, ""))

    def test_skips_records_and_fields_of_another_shape(self):
        odd = [None, 3, "x", [], {}, {"type": 5, "timestamp": 6}, {"type": "user", "timestamp": "yesterday"},
               {"type": "user", "timestamp": stamp(NOW - 95), "cwd": ["x"], "message": "text"},
               {"type": "assistant", "timestamp": stamp(NOW - 90), "cwd": 4, "message": {"content": [None, 5, {
                   "type": "tool_use"}, {"type": "tool_use", "name": 5, "input": 6}, {
                   "type": "tool_use", "name": "Bash", "input": {"command": ["cd"], "description": {}}}, {
                   "type": "tool_use", "name": "Read", "input": {"file_path": 1}}]}},
               {"type": "assistant", "timestamp": "0001-01-01T00:00:00+23:00", "message": {"content": {}}},
               tool(NOW - 80, "Bash", "bad\0path", command="cd 'unclosed"), tool(NOW - 70, "Bash", command="cd 'a\0b'")]
        path = self.agent("a1", odd, agentType=1, description=None, model=[])
        self.append(path, "\n\n[[[" + "[" * 100000 + "\n" + '{"a": "\x00"}\n')
        with open(path, "ab") as file:
            file.write(b"\xff\xfe\n")
        self.append(path, lines([goto(NOW - 60, self.login, self.root)]))
        agent = self.only()
        self.assertEqual((agent.started, agent.last_active, agent.branch), (NOW - 95, NOW - 60, "feat/login"))
        self.assertEqual((agent.kind, agent.description, agent.model), ("", "", ""))

    def test_skips_meta_and_session_files_of_another_shape(self):
        path = self.agent("a1", [user(NOW - 100)])
        for text in ("[]", "{", "", "3", '{"finished": "maybe"}', "[" * 100000):
            with self.subTest(text[:20]):
                path.with_name("agent-a1.meta.json").write_text(text)
                (self.sessions / "5.json").write_text(text)
                self.assertIs(self.only(source=self.new_source()).state, State.UNKNOWN)
        for pid in ("x", -1, 0, True, 10 ** 30, None):
            with self.subTest(pid=pid):
                self.meta(path, finished=False)
                (self.sessions / "5.json").write_text(json.dumps({"pid": pid, "sessionId": SESSION, "startedAt": "x"}))
                self.assertIs(self.only(source=self.new_source()).state, State.UNKNOWN)

    def refuse(self, refused):
        """Makes the system refuse to open this file or list this folder"""
        def unless_refused(real):
            def call(path, *args, **more):
                if os.fspath(path) == str(refused):
                    raise PermissionError(errno.EACCES, "Permission denied", str(refused))
                return real(path, *args, **more)
            return call
        return (mock.patch("builtins.open", unless_refused(open)), mock.patch("os.scandir", unless_refused(os.scandir)))

    def test_reports_files_and_folders_it_may_not_read(self):
        path = self.agent("a1", [user(NOW - 100)])
        session = path.parent.parent
        for refused in (path, path.parent, session / "remote-control", session.parent):
            with self.subTest(refused.name):
                (session / "remote-control").mkdir(exist_ok=True)
                source = self.new_source()
                files, folders = self.refuse(refused)
                with files, folders:
                    snapshot = self.read(source)
                self.assertEqual(snapshot.skipped, 1)
                if refused.name != "remote-control":
                    self.assertEqual(snapshot.agents, ())
                    self.assertIsNotNone(snapshot.problem)
                snapshot = self.read(source)
                self.assertEqual((len(snapshot.agents), snapshot.problem, snapshot.skipped), (1, None, 0))
        files, folders = self.refuse(self.config / "projects")
        with files, folders:
            self.assertIn("Permission denied", self.read().problem)

    def test_takes_the_permissions_of_the_real_files_as_they_are(self):
        path = self.agent("a1", [user(NOW - 100)])
        for closed, attempt in ((path, path.read_bytes), (path.parent, lambda: os.listdir(path.parent)),
                                (path.parent.parent.parent, lambda: os.listdir(path.parent.parent.parent))):
            with self.subTest(closed.name):
                mode = closed.stat().st_mode
                closed.chmod(0)
                try:
                    try:
                        attempt()
                        allowed = True  # root reads anything, and Windows only takes away writing
                    except PermissionError:
                        allowed = False
                    snapshot = self.read(self.new_source())
                finally:
                    closed.chmod(mode)
                self.assertEqual((len(snapshot.agents), snapshot.skipped, snapshot.problem is None),
                                 (1, 0, True) if allowed else (0, 1, False))


if __name__ == "__main__":
    unittest.main()
