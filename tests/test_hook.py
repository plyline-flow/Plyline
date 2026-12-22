"""The pre-commit hook init installs, which stops a commit made outside a task's worktree and points to plyline rules"""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from support import BASE, CHECK_COMMAND, PLYLINE_ON_PATH, PlylineTest, Result, _remove_read_only, git, identify, write


class HookVerdictTest(PlylineTest):
    def hook(self, cwd):
        return self.plyline(cwd, "hook")

    def test_passes_silently_in_the_worktree_of_a_task(self):
        worktree = self.start("feat/a")
        result = self.hook(worktree)
        self.assertExit(result, 0)
        self.assertEqual(result.out, "")

    def test_refuses_on_the_integration_branch_and_points_to_the_rules(self):
        git(self.main, "switch", "-q", BASE)
        result = self.hook(self.main)
        self.assertExit(result, 1, "plyline rules")
        self.assertIn(f"{BASE} is the integration branch", result.out)

    def test_refuses_on_the_branch_the_clone_started_with(self):
        result = self.hook(self.main)
        self.assertExit(result, 1, "plyline rules")
        self.assertIn("main is not a task", result.out)

    def test_refuses_on_a_branch_made_without_plyline_start(self):
        git(self.main, "switch", "-q", "-c", "hotfix")
        self.assertExit(self.hook(self.main), 1, "hotfix is not a task")

    def test_refuses_in_a_worktree_made_without_plyline_start(self):
        by_hand = self.tmp / "by-hand"
        git(self.main, "worktree", "add", "-q", "-b", "side", str(by_hand))
        self.assertExit(self.hook(by_hand), 1, "side is not a task")

    def test_refuses_with_no_branch_checked_out(self):
        git(self.main, "switch", "-q", "--detach")
        self.assertExit(self.hook(self.main), 1, "plyline rules")

    def test_passes_silently_while_no_check_is_set(self):
        git(self.main, "config", "--unset-all", "plyline.check")
        result = self.hook(self.main)
        self.assertExit(result, 0)
        self.assertEqual(result.out, "")


class SelfHookVerdictTest(HookVerdictTest):
    SELF = True


class HookInstallTest(PlylineTest):
    def setUp(self):
        # A person's own repo that has never seen plyline, so init runs for the first time
        self.tmp = Path(tempfile.mkdtemp(prefix="plyline-hook-"))
        self.addCleanup(shutil.rmtree, self.tmp, onerror=_remove_read_only)
        self.repo = self.tmp / "repo"
        git(self.tmp, "init", "-q", "-b", "main", str(self.repo))
        identify(self.repo, "person")
        write(self.repo, {"lib.py": "def f(): return 1\n", "check.py": "print('all good')\n"}, "seed")
        git(self.repo, "branch", BASE)
        self.hook_file = self.repo / ".git" / "hooks" / "pre-commit"

    def init(self, *args):
        return self.plyline(self.repo, "init", "--remote", ".", "--check", CHECK_COMMAND, *args)

    def commit(self, cwd, name, with_plyline=True, *options, first_on_path=None):
        """git commit with the plyline under test on PATH, as support puts it, or with no plyline on PATH at all; a
        folder in first_on_path comes before both"""
        (Path(cwd) / name).write_text("new\n")
        git(cwd, "add", "-A")
        environ = dict(os.environ)
        if first_on_path:
            environ["PATH"] = f"{first_on_path}{os.pathsep}{environ['PATH']}"
        if not with_plyline:
            folders = environ["PATH"].split(os.pathsep)
            environ["PATH"] = os.pathsep.join(f for f in folders
                                              if f != str(PLYLINE_ON_PATH) and not shutil.which("plyline", path=f))
        result = subprocess.run(["git", "commit", "-q", "-m", f"add {name}", *options], cwd=cwd, capture_output=True,
                                text=True, env=environ)
        return Result(result.returncode, result.stdout + result.stderr)

    def commits(self, cwd):
        return int(git(cwd, "rev-list", "--count", "HEAD"))

    def test_first_init_installs_the_hook_and_says_how_to_commit_past_it(self):
        result = self.init()
        self.assertExit(result, 0, "pre-commit")
        self.assertIn("--no-verify", result.out)
        self.assertIn("plyline hook", self.hook_file.read_text())

    def test_user_commits_outside_a_task_are_stopped_and_inside_one_go_through(self):
        self.assertExit(self.init(), 0)
        stopped = self.commit(self.repo, "outside.py")
        self.assertExit(stopped, 1, "plyline rules")
        self.assertEqual(self.commits(self.repo), 1)

        started = self.plyline(self.repo, "start", "feat/a", "Task a", "scope of a")
        self.assertExit(started, 0)
        worktree = Path(started.out.split("Worktree: ")[1].splitlines()[0])
        identify(worktree, "agent")
        inside = self.commit(worktree, "inside.py")
        self.assertExit(inside, 0)
        self.assertEqual(inside.out, "")
        self.assertEqual(self.commits(worktree), 2)

    def test_the_first_commit_of_a_new_repo_goes_through(self):
        # init tells a person with an empty repo to commit first, and only then can the integration branch exist
        empty = self.tmp / "empty"
        git(self.tmp, "init", "-q", "-b", "main", str(empty))
        identify(empty, "person")
        self.assertExit(self.plyline(empty, "init", "--remote", ".", "--check", CHECK_COMMAND), 0, "pre-commit")
        self.assertExit(self.commit(empty, "README.md"), 0)
        self.assertEqual(self.commits(empty), 1)

    def test_the_person_commits_outside_a_task_with_no_verify(self):
        self.assertExit(self.init(), 0)
        self.assertExit(self.commit(self.repo, "outside.py", True, "--no-verify"), 0)
        self.assertEqual(self.commits(self.repo), 2)

    def test_commit_goes_through_with_a_note_when_plyline_is_not_on_path(self):
        self.assertExit(self.init(), 0)
        result = self.commit(self.repo, "outside.py", with_plyline=False)
        self.assertExit(result, 0, "plyline: command not found")
        self.assertEqual(self.commits(self.repo), 2)

    def test_a_plyline_without_the_hook_command_lets_commits_through_with_a_note(self):
        self.assertExit(self.init(), 0)
        old = self.tmp / "old"
        old.mkdir()
        # A release from before the hook, as argparse turns down a command it doesn't know
        with open(old / "plyline", "w", newline="\n") as stub:
            stub.write("#!/bin/sh\necho \"plyline: argument command: invalid choice: 'hook'\" >&2\nexit 8\n")
        os.chmod(old / "plyline", 0o755)
        result = self.commit(self.repo, "outside.py", True, first_on_path=old)
        self.assertExit(result, 0, "plyline hook ended with 8")
        self.assertEqual(self.commits(self.repo), 2)

    def test_init_brings_an_older_plyline_hook_up_to_date(self):
        self.hook_file.parent.mkdir(exist_ok=True)
        self.hook_file.write_text("#!/bin/sh\n# plyline pre-commit hook: an older version\nexec plyline hook\n")
        result = self.init()
        self.assertExit(result, 0, "pre-commit")
        text = self.hook_file.read_text()
        self.assertNotIn("an older version", text)
        self.assertIn("plyline hook", text)

    def test_init_leaves_a_hook_the_repo_already_has_and_prints_the_line_to_add(self):
        self.hook_file.parent.mkdir(exist_ok=True)
        self.hook_file.write_text("#!/bin/sh\nmake lint\n")
        result = self.init()
        self.assertExit(result, 0, "plyline hook")
        self.assertEqual(self.hook_file.read_text(), "#!/bin/sh\nmake lint\n")

    def test_init_writes_nothing_where_the_repo_keeps_its_own_hooks_folder(self):
        own = self.repo / ".husky"
        own.mkdir()
        git(self.repo, "config", "core.hooksPath", ".husky")
        result = self.init()
        self.assertExit(result, 0, "plyline hook")
        self.assertEqual(list(own.iterdir()), [])
        self.assertFalse(self.hook_file.exists())

    def test_a_deleted_hook_stays_deleted_until_init_runs_with_rules(self):
        self.assertExit(self.init(), 0)
        self.hook_file.unlink()
        again = self.init()
        self.assertExit(again, 0)
        self.assertNotIn("pre-commit", again.out)
        self.assertFalse(self.hook_file.exists())
        self.assertExit(self.init("--rules"), 0, "pre-commit")
        self.assertTrue(self.hook_file.exists())
