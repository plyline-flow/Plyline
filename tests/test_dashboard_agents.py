"""Claude Code's subagent transcripts, read from made-up records laid out the way Claude Code writes them"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from support import ROOT

sys.path.insert(0, str(ROOT / "src"))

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
        self.agent("a1", [user(NOW - 100), tool(NOW - 50, "Bash", self.login, command="ls", description="List files")])
        agent = self.only()
        self.assertEqual((agent.id, agent.session, agent.kind, agent.description, agent.model),
                         ("a1", SESSION, "implementer", "Build it", "claude-x"))
        self.assertEqual((agent.started, agent.last_active, agent.action), (NOW - 100, NOW - 50, "Bash: List files"))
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
        self.assertIs(self.only().state, State.RUNNING)
        self.append(path, lines([tool(NOW - 1, "Bash", self.login, command="make")]))
        self.meta(path)
        agent = self.only()
        self.assertEqual((agent.action, agent.branch, agent.state), ("Bash: make", "feat/login", State.FINISHED))
        self.meta(path, finished=False)  # woken up by a message
        self.assertIs(self.only().state, State.RUNNING)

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
        old = [user(NOW - 100), tool(NOW - 90, "Bash", self.search, command="a longer command than the next")]
        shorter = [user(NOW - 80), tool(NOW - 70, "Bash", self.login, command="short")]
        longer = shorter + [tool(NOW - 60 + step, "Bash", self.login, command="short") for step in range(9)]
        for name, new in (("cut", shorter), ("rewritten", longer)):
            with self.subTest(name):
                source = self.new_source()
                self.agent("a1", old)
                self.assertEqual(self.only(source=source).branch, "feat/search")
                self.agent("a1", new)
                agent = self.only(source=source)
                self.assertEqual((agent.started, agent.branch, agent.action), (NOW - 80, "feat/login", "Bash: short"))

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
        self.assertIs(self.state(), State.RUNNING)

    def test_is_gone_when_no_session_file_is_left(self):
        self.assertIs(self.state(), State.SESSION_GONE)

    def test_does_not_call_an_agent_gone_that_was_just_active(self):
        self.assertIs(self.state(last=NOW - 5), State.UNKNOWN)

    @unittest.skipIf(sys.platform == "win32", "Windows can't tell whether a process is alive this way")
    def test_is_gone_when_the_file_was_left_by_a_process_that_ended(self):
        self.session(pid=2 ** 22 + 1)
        self.assertIs(self.state(), State.SESSION_GONE)

    @unittest.skipUnless(sys.platform == "linux", "only Linux tells when a process started")
    def test_is_gone_when_the_pid_now_belongs_to_another_process(self):
        self.session(procStart="1")
        self.assertIs(self.state(), State.SESSION_GONE)
        started = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
        self.session(procStart=started)
        self.assertIs(self.state(), State.RUNNING)

    def test_a_live_process_wins_over_a_file_left_by_the_session_before_it_was_resumed(self):
        self.session()
        self.session(pid=2 ** 22 + 1)
        self.assertIs(self.state(), State.RUNNING)

    def test_is_gone_when_the_session_was_resumed_after_the_agent_last_acted(self):
        self.session(startedAt=int((NOW - 1000) * 1000))
        self.assertIs(self.state(), State.SESSION_GONE)

    def test_is_unknown_for_a_session_in_another_container_or_on_another_machine(self):
        self.session(pid=2 ** 22 + 1, pidDomain="linux:0123456789abcdef:pid:[1]")
        self.assertIs(self.state(), State.UNKNOWN)

    def test_is_unknown_when_the_session_files_are_missing_or_unreadable(self):
        (self.sessions / "7.json").write_text("{half")
        self.assertIs(self.state(), State.UNKNOWN)
        shutil.rmtree(self.sessions)
        self.assertIs(self.state(), State.UNKNOWN)

    def test_never_signals_a_process_on_windows(self):
        self.session()
        with mock.patch("plyline.dashboard.sessions.sys.platform", "win32"), mock.patch("os.kill") as kill:
            self.assertIs(self.state(), State.UNKNOWN)
        kill.assert_not_called()

    def test_is_unknown_without_a_meta_file(self):
        self.session()
        self.agent("a1", [user(NOW - 100)], meta=False)
        self.assertIs(self.only().state, State.UNKNOWN)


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

    def test_copes_with_commands_that_repeat_themselves(self):
        with mock.patch("plyline.dashboard.places._join", side_effect=lambda folder, path, windows: path) as join:
            self.place(self.shell("x=ab\n" + "x=$x$x\n" * 14 + "cd $x"))
        self.assertLessEqual(len(join.call_args[0][1]), 1000)
        self.assertEqual(self.place(self.shell("env " * 4000 + "ls", self.login)), ("feat/login", False))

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
                self.assertEqual(self.place(record, source=source), ("feat/login", False))


class MatchingAReviewByItsNumber(Case):
    def work(self, name, path, description, **more):
        self.agent(name, [user(NOW - 100), tool(NOW - 90, "Bash", path, command="ls")], description=description, **more)

    def review(self, description="Review T6", **options):
        self.work("review", self.root, description)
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

    def test_goes_before_the_folder_the_reviewer_happened_to_be_started_in(self):
        self.agent("a1", [user(NOW - 100), tool(NOW - 90, "Bash", self.root, command=f"cd {self.login.as_posix()}")],
                   description="T6 login page")
        self.work("review", self.search, "Review T6")
        self.assertEqual(self.agents()["review"].branch, "feat/login")

    def test_goes_before_another_repo_the_reviewer_compares_with(self):
        self.work("a1", self.login, "T6 login page")
        (self.root / "blog" / ".git").mkdir(parents=True)
        there = [tool(NOW - 80, "Bash", self.root, command=f"cd {self.root.as_posix()}/blog")] * 3
        here = tool(NOW - 80, "Bash", self.root, command=f"git -C {self.repo.as_posix()} diff")
        for used, expected in (([*there, here], ("feat/login", False)), (there, (None, True))):
            with self.subTest(expected):
                self.agent("review", [user(NOW - 100), *used], description="Review T6")
                review = self.agents(source=self.new_source())["review"]
                self.assertEqual((review.branch, review.elsewhere), expected)
        stayed = [tool(NOW - 80, "Bash", self.repo, command="git show")] * 9
        self.agent("review", [user(NOW - 100), *stayed, *there], description="Review T6")
        self.assertEqual(self.agents()["review"].branch, "feat/login")
        self.agent("other", [user(NOW - 100), *there], description="T6 in the blog")
        self.agent("review", [user(NOW - 100), *there, here], description="Review T6")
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
        self.assertEqual((agent.state, agent.started, agent.action), (State.RUNNING, None, ""))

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
        self.append(path, lines([tool(NOW - 60, "Bash", self.login, command="ls")]))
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

    @unittest.skipIf(sys.platform == "win32" or getattr(os, "geteuid", lambda: 1)() == 0, "needs file permissions")
    def test_reports_files_it_may_not_read(self):
        path = self.agent("a1", [user(NOW - 100)])
        path.chmod(0)
        snapshot = self.read()
        self.assertEqual((snapshot.agents, snapshot.skipped), ((), 1))
        self.assertIsNotNone(snapshot.problem)
        path.chmod(0o600)
        self.assertIsNone(self.read().problem)
        projects = self.config / "projects"
        projects.chmod(0)
        self.addCleanup(projects.chmod, 0o700)
        self.assertIsNotNone(self.read().problem)


if __name__ == "__main__":
    unittest.main()
