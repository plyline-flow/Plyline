"""wait: one branch at a time is merged with the latest beta, checked, and only then moves beta"""
import subprocess
from pathlib import Path

from support import BASE, CHECK_COMMAND, CORE, PYTHON, LockHolder, PlylineTest, git, identify, plyline_command, write

# A renames f to g; D calls f; C changes the line A changes; B touches nothing the others do
A = {"lib.py": "def g(): return 1\n", "feature_core.py": CORE.replace("lib.f()", "lib.g()")}
B = {"feature_b.py": "def main(): pass\n"}
C = {"lib.py": "def f(): return 1  # tuned by C\n"}
D = {"feature_d.py": "import lib\ndef main():\n    assert lib.f() == 1\n"}


def hook(hooks, name, body):
    """A hook as git runs it on every system: Git for Windows runs shell scripts with its own sh"""
    path = Path(hooks) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}")
    path.chmod(0o755)


class WaitTest(PlylineTest):
    def test_merges_a_green_branch_as_one_merge_commit_and_cleans_up(self):
        seeded = self.sha(f"refs/heads/{BASE}")
        worktree = self.start("feat/b", B)
        head = git(worktree, "rev-parse", "HEAD")
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 0, f"merged into {BASE}")
        merge = self.sha(f"refs/heads/{BASE}")
        self.assertEqual(git(self.store, "rev-list", "--parents", "-n1", merge).split()[1:], [seeded, head])
        message = git(self.store, "log", "-1", "--format=%B", merge)
        self.assertIn("Task feat/b", message)
        self.assertIn("scope: scope of feat/b", message)
        self.assertIn("check: ", message)
        self.assertNotIn("refs/heads/feat/b", self.refs())
        self.assertEqual(self.refs("refs/plyline/"), {})
        self.assertBaseSound(seeded, 1)

    def test_a_failing_check_ends_with_2_shows_its_output_and_leaves_beta_alone(self):
        seeded = self.sha(f"refs/heads/{BASE}")
        worktree = self.start("broken", {"FAIL": "x"})
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 2, "FAIL is there")
        log = Path(result.out.split("Output: ")[1].splitlines()[0])
        self.assertIn("FAIL is there", log.read_text())
        self.assertEqual(self.sha(f"refs/heads/{BASE}"), seeded)
        self.assertIn("refs/plyline/work/broken", self.refs())
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_an_agent_reading_one_pipe_sees_each_step_before_the_failure_it_led_to(self):
        worktree = self.start("broken", {"FAIL": "x"})
        command, environ = plyline_command("wait")
        out = subprocess.run(command, cwd=worktree, env=environ, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, timeout=300).stdout
        self.assertLess(out.index("Checking broken"), out.index("check failed"), out)

    def test_a_branch_that_breaks_with_one_merged_before_it_is_red(self):
        seeded = self.sha(f"refs/heads/{BASE}")
        d = self.start("d", D)
        a = self.start("a", A)
        self.assertExit(self.plyline(d, "wait"), 0)
        self.assertExit(self.plyline(a, "wait"), 2, "lib")
        self.assertBaseSound(seeded, 1)

    def test_a_branch_that_conflicts_with_one_merged_before_it_ends_with_5(self):
        seeded = self.sha(f"refs/heads/{BASE}")
        c = self.start("c", C)
        a = self.start("a", A)
        self.assertExit(self.plyline(c, "wait"), 0)
        self.assertExit(self.plyline(a, "wait"), 5, "resolve the conflicts, test, commit, push and run plyline wait again")
        self.assertBaseSound(seeded, 1)
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_a_red_branch_merges_once_its_agent_merges_beta_and_fixes_it(self):
        seeded = self.sha(f"refs/heads/{BASE}")
        d = self.start("d", D)
        a = self.start("a", A)
        self.plyline(d, "wait")
        self.assertExit(self.plyline(a, "wait"), 2)
        if not self.SELF:
            git(a, "pull", "-q", "--no-rebase", "--no-edit", "origin", BASE)
        else:
            git(a, "merge", "-q", "--no-edit", BASE)
        write(a, {"feature_d.py": "import lib\ndef main():\n    assert lib.g() == 1\n"}, "use g")
        self.push(a)
        self.assertExit(self.plyline(a, "wait"), 0)
        self.assertBaseSound(seeded, 2)

    def test_several_agents_at_once_never_let_two_conflicting_or_breaking_branches_in(self):
        seeded = self.sha(f"refs/heads/{BASE}")
        trees = {name: self.start(name, files) for name, files in (("a", A), ("b", B), ("c", C), ("d", D))}
        codes = self.concurrently({n: (lambda t=t: self.plyline(t, "wait").code) for n, t in trees.items()})
        self.assertEqual(codes["b"], 0, codes)
        self.assertFalse(codes["a"] == 0 and codes["d"] == 0, codes)
        self.assertFalse(codes["a"] == 0 and codes["c"] == 0, codes)
        self.assertTrue(set(codes.values()) <= {0, 2, 5}, codes)
        self.assertBaseSound(seeded, list(codes.values()).count(0))
        left = {ref.rsplit("/", 1)[1] for ref in self.refs("refs/plyline/work/")}
        self.assertEqual(left, {n for n, c in codes.items() if c != 0})

    def test_the_check_runs_on_the_merge_result_with_the_task_in_its_environment(self):
        seen = self.tmp / "seen.txt"
        probe = self.tmp / "probe_env.py"
        probe.write_text("import os, sys\nkeys = ['PLYLINE_BASE', 'PLYLINE_BRANCH', 'PLYLINE_BASE_SHA', "
                         "'PLYLINE_HEAD_SHA', 'PLYLINE_ROOT']\n"
                         f"open({str(seen)!r}, 'w').write('\\n'.join(k + '=' + os.environ.get(k, '') for k in keys)"
                         " + '\\nfiles=' + ','.join(sorted(os.listdir('.'))))\n")
        git(self.main, "config", "--add", "plyline.check", f'"{PYTHON}" "{probe}"')
        seeded = self.sha(f"refs/heads/{BASE}")
        worktree = self.start("feat/env", B)
        head = git(worktree, "rev-parse", "HEAD")
        self.assertExit(self.plyline(worktree, "wait"), 0)
        values = dict(line.split("=", 1) for line in seen.read_text().splitlines())
        self.assertEqual(values["PLYLINE_BASE"], BASE)
        self.assertEqual(values["PLYLINE_BRANCH"], "feat/env")
        self.assertEqual(values["PLYLINE_BASE_SHA"], seeded)
        self.assertEqual(values["PLYLINE_HEAD_SHA"], head)
        self.assertEqual(Path(values["PLYLINE_ROOT"]).resolve(), worktree.resolve())
        self.assertIn("feature_b.py", values["files"].split(","))

    def test_files_git_ignores_stay_in_the_gate_between_merges(self):
        marker = self.tmp / "venv_seen.txt"
        probe = self.tmp / "probe_venv.py"
        probe.write_text("import os\nfirst = not os.path.exists('.venv/ready')\nos.makedirs('.venv', exist_ok=True)\n"
                         "open('.venv/ready', 'w').write('x')\n"
                         f"open({str(marker)!r}, 'a').write('fresh\\n' if first else 'kept\\n')\n")
        git(self.main, "config", "--add", "plyline.check", f'"{PYTHON}" "{probe}"')
        for name in ("one", "two"):
            self.assertExit(self.plyline(self.start(name, {f"feature_{name}.py": "def main(): pass\n"}), "wait"), 0)
        self.assertEqual(marker.read_text().splitlines(), ["fresh", "kept"])

    def test_without_a_check_it_says_how_to_set_one(self):
        git(self.main, "config", "--unset-all", "plyline.check")
        worktree = self.start("x", B)
        self.assertExit(self.plyline(worktree, "wait"), 8, "git config --add plyline.check")
        self.assertIn("plyline init --no-check", self.plyline(worktree, "wait").out)

    def test_with_check_none_it_merges_without_running_anything_and_records_it(self):
        git(self.main, "config", "--replace-all", "plyline.check", "none")
        seeded = self.sha(f"refs/heads/{BASE}")
        worktree = self.start("unchecked", {"FAIL": "x"})
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 0, f"merged into {BASE}")
        self.assertIn("no check", result.out.lower())
        self.assertNotIn("Checking unchecked", result.out)
        self.assertEqual(len(self.merges(seeded)), 1)
        message = git(self.store, "log", "-1", "--format=%B", BASE)
        self.assertIn("check: none", message)

    def test_with_check_none_a_conflict_still_ends_with_5(self):
        git(self.main, "config", "--replace-all", "plyline.check", "none")
        c = self.start("c", C)
        a = self.start("a", A)
        self.assertExit(self.plyline(c, "wait"), 0)
        self.assertExit(self.plyline(a, "wait"), 5, "conflict")

    def test_with_check_none_risky_changes_still_need_a_reason(self):
        git(self.main, "config", "--replace-all", "plyline.check", "none")
        worktree = self.start("ci", {".github/workflows/ci.yml": "on: push\n"})
        self.assertExit(self.plyline(worktree, "wait"), 11, ".github/workflows/ci.yml")

    def test_none_beside_a_real_check_ends_with_8_and_moves_nothing(self):
        git(self.main, "config", "--add", "plyline.check", "none")
        seeded = self.sha(f"refs/heads/{BASE}")
        worktree = self.start("mixed", B)
        self.assertExit(self.plyline(worktree, "wait"), 8, "none")
        self.assertEqual(self.sha(f"refs/heads/{BASE}"), seeded)

    def test_a_malformed_check_ends_with_8_before_the_push_and_sends_the_agent_to_the_person(self):
        worktree = self.start("task", B)
        write(worktree, {"feature_more.py": "def main(): pass\n"}, "committed, not pushed")
        refs = self.refs()
        for check, why in (("true && true", "'&&' is shell syntax"), ('python "unclosed', "No closing quotation"),
                           ("", "empty check command")):
            with self.subTest(check=check):
                git(self.main, "config", "--replace-all", "plyline.check", CHECK_COMMAND)
                git(self.main, "config", "--add", "plyline.check", check)
                result = self.plyline(worktree, "wait")
                self.assertExit(result, 8, why)
                self.assertIn(repr(check), result.out)
                self.assertNotIn(repr(CHECK_COMMAND), result.out)
                self.assertIn("plyline init --check", result.out)
                self.assertIn("tell the person who gave you the task", result.out.splitlines()[-1])
                self.assertIn("Don't change", result.out.splitlines()[-1])
                self.assertNotIn("yours to fix", result.out)
                self.assertNotIn("once more", result.out)
                self.assertEqual(self.refs(), refs)

    def test_a_malformed_check_doesnt_wait_for_a_lock_someone_else_holds(self):
        worktree = self.start("task", B)
        git(self.main, "config", "plyline.check", "true && true")
        git(self.main, "config", "plyline.timeout", "3")
        with LockHolder(self.store):
            self.assertExit(self.plyline(worktree, "wait"), 8, "'&&' is shell syntax")

    def test_a_push_during_the_check_is_merged_too_never_lost(self):
        # The check pushes another commit to the branch the first time it runs, as an agent still at work would
        worktree = self.start("late", B)
        pusher = self.tmp / "push_once.py"
        done = self.tmp / "pushed"
        pusher.write_text(
            "import os, subprocess, sys\n"
            f"done = {str(done)!r}\n"
            "if not os.path.exists(done):\n"
            "    open(done, 'w').write('x')\n"
            f"    wt = {str(worktree)!r}\n"
            "    open(os.path.join(wt, 'feature_late.py'), 'w').write('def main(): pass\\n')\n"
            "    subprocess.run(['git', 'add', '-A'], cwd=wt, check=True)\n"
            "    subprocess.run(['git', 'commit', '-qm', 'late commit'], cwd=wt, check=True)\n"
            + ("" if self.SELF else "    subprocess.run(['git', 'push', '-q', 'origin', 'HEAD'], cwd=wt, check=True)\n"))
        git(self.main, "config", "--add", "plyline.check", f'"{PYTHON}" "{pusher}"')
        seeded = self.sha(f"refs/heads/{BASE}")
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertIn("feature_late.py", git(self.store, "ls-tree", "--name-only", BASE).split())
        self.assertBaseSound(seeded, 1)

    def test_two_waits_for_one_branch_merge_it_once(self):
        seeded = self.sha(f"refs/heads/{BASE}")
        worktree = self.start("twice", B)
        codes = self.concurrently({n: (lambda: self.plyline(worktree, "wait").code) for n in "xy"})
        self.assertEqual(codes, {"x": 0, "y": 0})
        self.assertBaseSound(seeded, 1)

    def test_a_failure_while_holding_the_lock_releases_it_and_ends_with_8(self):
        worktree = self.start("blocked", B)
        # The gate's worktree can't be made where a plain file is in the way
        gate = Path(git(self.main, "rev-parse", "--path-format=absolute", "--git-common-dir")).parent
        blocker = gate.with_name(f"{gate.name}-worktrees") / "_gate"
        blocker.parent.mkdir(parents=True, exist_ok=True)
        blocker.write_text("in the way")
        self.assertExit(self.plyline(worktree, "wait"), 8)
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_hooks_that_reject_the_merge_commit_neither_run_nor_stop_the_merge(self):
        seeded = self.sha(f"refs/heads/{BASE}")
        worktree = self.start("hooked", B)
        ran = self.tmp / "hook-ran"
        for name in ("commit-msg", "pre-merge-commit", "prepare-commit-msg", "post-merge"):
            hook(self.main / ".git" / "hooks", name,
                 f'echo {name} >> "{ran.as_posix()}"\necho "subject must be lower case" >&2\nexit 1\n')
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertFalse(ran.exists(), ran.read_text() if ran.exists() else "")
        self.assertBaseSound(seeded, 1)

    def test_a_merge_that_fails_without_a_conflict_ends_with_8_and_shows_why(self):
        seeded = self.sha(f"refs/heads/{BASE}")
        worktree = self.start("unmergeable", B)
        # A setting that refuses unsigned merges stands in for any failure that isn't a conflict
        git(self.main, "config", "merge.verifySignatures", "true")
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 8, "does not have a GPG signature")
        self.assertNotIn("conflicts with", result.out)
        self.assertEqual(self.sha(f"refs/heads/{BASE}"), seeded)
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_wait_on_a_branch_that_isnt_a_task_ends_with_8_and_moves_nothing(self):
        git(self.main, "switch", "-q", "-c", "develop", self.beta)
        for branch in ("develop", "main"):
            git(self.main, "switch", "-q", branch)
            write(self.main, {f"feature_{branch}.py": "def main(): pass\n"}, f"work on {branch}")
            if not self.SELF:
                git(self.main, "push", "-q", "origin", branch)
            before = self.refs()
            result = self.plyline(self.main, "wait")
            self.assertExit(result, 8, f"{branch} isn't a task registered with plyline start")
            self.assertIn("worktree", result.out)
            self.assertEqual(self.refs(), before)

    def test_uncommitted_changes_to_tracked_files_end_with_8_before_anything_moves(self):
        worktree = self.start("dirty", B)
        write(worktree, {"feature_more.py": "def main(): pass\n"}, "committed, not pushed")
        (worktree / "lib.py").write_text("def f(): return 2\n")
        before = self.refs()
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 8, "lib.py")
        self.assertIn("commit", result.out)
        self.assertEqual(self.refs(), before)

    def test_untracked_files_are_listed_and_the_wait_goes_on(self):
        worktree = self.start("loose", B)
        (worktree / "notes.txt").write_text("scratch\n")
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 0, "notes.txt")
        self.assertNotIn("notes.txt", git(self.store, "ls-tree", "--name-only", BASE).split())


class WaitWithRemoteTest(PlylineTest):
    """What only happens with a remote in between"""

    def test_unpushed_commits_are_pushed_before_the_merge(self):
        worktree = self.start("unpushed")
        write(worktree, B, "not pushed yet")
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertIn("feature_b.py", git(self.store, "ls-tree", "--name-only", BASE).split())

    def test_a_base_the_remote_protects_ends_with_8_and_says_so(self):
        hook = self.remote / "hooks" / "pre-receive"
        hook.write_text(f'#!/bin/sh\nwhile read old new ref; do\n  [ "$ref" = "refs/heads/{BASE}" ] && exit 1\n'
                        "done\nexit 0\n")
        hook.chmod(0o755)
        worktree = self.start("protected", B)
        git(self.main, "config", "plyline.timeout", "30")
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 8, f"refused to move {BASE}")
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_a_base_the_remote_protects_shows_what_the_remote_said(self):
        hook(self.remote / "hooks", "pre-receive",
             f'while read old new ref; do\n  if [ "$ref" = "refs/heads/{BASE}" ]; then\n'
             '    echo "rule 7 keeps pushes off the integration branch"\n    exit 1\n  fi\ndone\nexit 0\n')
        worktree = self.start("protected", B)
        git(self.main, "config", "plyline.timeout", "30")
        self.assertExit(self.plyline(worktree, "wait"), 8, "rule 7 keeps pushes off the integration branch")

    def test_a_refused_push_of_local_commits_ends_with_8_and_shows_the_remotes_reason(self):
        worktree = self.start("guarded")
        hook(self.remote / "hooks", "pre-receive",
             'while read old new ref; do\n  if [ "$ref" = "refs/heads/guarded" ]; then\n'
             '    echo "token lacks the workflow scope"\n    exit 1\n  fi\ndone\nexit 0\n')
        write(worktree, B, "not pushed yet")
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 8, "token lacks the workflow scope")
        self.assertNotIn("commits this worktree lacks", result.out)
        self.assertEqual(self.refs("refs/plyline/lock/"), {})

    def test_commits_on_the_remote_branch_the_worktree_lacks_are_explained(self):
        worktree = self.start("ahead")
        other = self.clone("other")
        git(other, "switch", "-q", "ahead")
        identify(other, "other")
        write(other, {"feature_other.py": "def main(): pass\n"}, "pushed from elsewhere")
        git(other, "push", "-q", "origin", "HEAD")
        write(worktree, B, "not pushed yet")
        self.assertExit(self.plyline(worktree, "wait"), 8, "has commits this worktree lacks")

    def test_wait_again_after_the_merge_says_it_is_already_merged(self):
        worktree = self.start("done", B)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertExit(self.plyline(worktree, "wait"), 0, f"done is already merged into {BASE}")

    def test_wait_from_another_clone_merges_into_the_base_the_record_names(self):
        git(self.main, "push", "-q", "origin", f"origin/{BASE}:refs/heads/feat/big")
        beta = self.sha(f"refs/heads/{BASE}")
        result = self.plyline(self.main, "start", "part-b", "Part B", "b", "--base", "feat/big")
        self.assertExit(result, 0)
        other = self.clone("other")
        worktree = self.tmp / "other-part-b"
        git(other, "worktree", "add", "-q", str(worktree), "part-b")
        write(worktree, B, "work of part-b")
        self.assertExit(self.plyline(worktree, "wait"), 0, "merged into feat/big")
        self.assertIn("feature_b.py", git(self.store, "ls-tree", "--name-only", "feat/big").split())
        self.assertEqual(self.sha(f"refs/heads/{BASE}"), beta)


class WaitInOneRepoTest(WaitTest):
    SELF = True

    def test_beta_checked_out_somewhere_is_explained(self):
        worktree = self.start("x", B)
        git(self.main, "switch", "-q", BASE)
        self.assertExit(self.plyline(worktree, "wait"), 8, f"{BASE} is checked out")

    def test_the_merged_branch_is_gone_and_its_name_can_be_used_again(self):
        worktree = self.start("again", B)
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertEqual(git(worktree, "rev-parse", "--abbrev-ref", "HEAD"), "HEAD")
        self.assertNotIn("refs/heads/again", self.refs())
        git(self.main, "worktree", "remove", str(worktree))
        self.start("again", {"feature_again.py": "def main(): pass\n"})
