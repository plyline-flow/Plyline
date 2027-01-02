"""start, status, list and init: registering tasks so agents see who is doing what"""
import re
import subprocess
import time
from pathlib import Path

from support import BASE, LockHolder, PlylineTest, git, identify, write


class TasksTest(PlylineTest):
    def test_start_branches_from_beta_registers_the_task_and_opens_a_worktree(self):
        result = self.plyline(self.main, "start", "feat/search", "Redo search", "search box and results")
        self.assertExit(result, 0, "Worktree: ")
        worktree = Path(result.out.split("Worktree: ")[1].splitlines()[0])
        self.assertTrue(worktree.is_dir())
        self.assertEqual(worktree.name, "feat-search")
        self.assertEqual(git(worktree, "rev-parse", "--abbrev-ref", "HEAD"), "feat/search")
        self.assertEqual(self.sha("refs/heads/feat/search"), self.sha(f"refs/heads/{BASE}"))
        record = self.sha("refs/plyline/work/feat/search")
        message = git(self.store, "log", "-1", "--format=%B", record)
        self.assertIn("Redo search", message)
        self.assertIn("scope: search box and results", message)
        self.assertIn(f"base: {BASE}", message)

    def test_start_refuses_a_name_another_task_took(self):
        self.start("feat/search")
        other = self.main if self.SELF else self.clone("other")
        result = self.plyline(other, "start", "feat/search", "Same name", "anything")
        self.assertExit(result, 1, "feat/search is taken: another task has that name")

    def test_start_names_a_leftover_local_branch_and_how_to_delete_it(self):
        git(self.main, "branch", "leftover", self.beta)
        result = self.plyline(self.main, "start", "leftover", "Again", "anything")
        self.assertExit(result, 1, "a local branch with that name exists")
        self.assertIn("git branch -D leftover", result.out)

    def test_start_says_when_the_name_is_a_branch_on_the_remote(self):
        git(self.store, "branch", "elsewhere", BASE)
        result = self.plyline(self.main, "start", "elsewhere", "Again", "anything")
        if self.SELF:
            # The person's own repo is the remote, so the branch is a local one
            self.assertExit(result, 1, "a local branch with that name exists")
        else:
            self.assertExit(result, 1, "a branch with that name exists on origin")
            self.assertNotIn("git branch -D", result.out)

    def test_start_refuses_a_branch_that_already_exists(self):
        git(self.main, "branch", "old", self.beta)
        if not self.SELF:
            git(self.main, "push", "-q", "origin", "old")
        result = self.plyline(self.main, "start", "old", "Reuse", "anything")
        self.assertExit(result, 1, "old is taken")
        self.assertNotIn("refs/plyline/work/old", self.refs())

    def test_start_uses_the_base_given_on_the_command_line(self):
        git(self.main, "branch", "feat/big", self.beta)
        if not self.SELF:
            git(self.main, "push", "-q", "origin", "feat/big")
        self.assertExit(self.plyline(self.main, "start", "part-a", "A", "a", "--base", "feat/big"), 0)
        self.assertExit(self.plyline(self.main, "list"), 0, "part-a -> feat/big")

    def test_start_without_a_base_set_merges_into_plyline_beta(self):
        self.assertEqual(git(self.main, "config", "plyline.base", check=False), "")
        result = self.plyline(self.main, "start", "feat/search", "Redo search", "search")
        self.assertExit(result, 0)
        message = git(self.store, "log", "-1", "--format=%B", "refs/plyline/work/feat/search")
        self.assertIn("base: plyline/beta", message)

    def test_an_empty_list_names_the_integration_branch_that_is_set(self):
        self.assertExit(self.plyline(self.main, "list"), 0, f"nothing in progress; tasks merge into {BASE}\n")
        git(self.main, "config", "plyline.base", "dev")
        self.assertExit(self.plyline(self.main, "list"), 0, "nothing in progress; tasks merge into dev\n")

    def test_start_refuses_branch_names_under_plyline(self):
        result = self.plyline(self.main, "start", "plyline/lock/x", "X", "x")
        self.assertExit(result, 1, "names under plyline/ are kept for plyline")
        self.assertEqual(self.refs("refs/plyline/work/"), {})

    def test_start_refuses_a_name_git_cant_keep_beside_the_base(self):
        git(self.main, "branch", "feat/big", self.beta)
        if not self.SELF:
            git(self.main, "push", "-q", "origin", "feat/big")
        for name in ("feat/big/part", "feat"):
            result = self.plyline(self.main, "start", name, "Part", "part", "--base", "feat/big")
            self.assertExit(result, 1, f"git can't keep {name} beside the integration branch feat/big")
        self.assertEqual(self.refs("refs/plyline/work/"), {})

    def test_start_explains_a_missing_base(self):
        git(self.main, "config", "plyline.base", "nope")
        self.assertExit(self.plyline(self.main, "start", "x", "X", "x"), 1, "nope doesn't exist")

    def test_status_updates_the_record_and_list_shows_it(self):
        worktree = self.start("feat/search")
        self.assertExit(self.plyline(worktree, "status", "writing tests"), 0)
        listed = self.plyline(self.main, "list")
        self.assertExit(listed, 0)
        line = next(l for l in listed.out.splitlines() if "feat/search" in l)
        self.assertIn("Task feat/search", line)
        self.assertIn("scope of feat/search", line)
        self.assertIn("writing tests", line)
        self.assertIn(f"-> {BASE}", line)
        self.assertNotIn("stalled", line)

    def test_list_marks_tasks_idle_past_stale_and_a_push_counts_as_activity(self):
        self.started_hours_ago("quiet", 1.5)
        busy = self.started_hours_ago("busy", 1.5)
        git(self.main, "config", "plyline.stale", "1h")
        write(busy, {"feature_busy.py": "def main(): return 1\n"}, "more work")
        self.push(busy)
        listed = self.plyline(self.main, "list").out.splitlines()
        self.assertIn("[stalled", next(l for l in listed if " quiet " in f" {l} "))
        self.assertNotIn("[stalled", next(l for l in listed if " busy " in f" {l} "))

    def started_hours_ago(self, branch, hours):
        """A task whose record and last commit are both as old as the given hours"""
        date = f"@{int(time.time() - hours * 3600)} +0000"
        aged = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
        result = self.plyline(self.main, "start", branch, f"Task {branch}", f"scope of {branch}", env=aged)
        self.assertExit(result, 0)
        worktree = Path(result.out.split("Worktree: ")[1].splitlines()[0])
        identify(worktree, branch)
        (worktree / f"feature_{branch}.py").write_text("def main(): pass\n")
        git(worktree, "add", "-A")
        git(worktree, "commit", "-q", "-m", f"work of {branch}", env=aged)
        self.push(worktree)
        return worktree

    def test_list_without_a_stale_setting_marks_tasks_idle_over_two_hours(self):
        self.started_hours_ago("older", 2.5)
        self.started_hours_ago("newer", 1.5)
        listed = self.plyline(self.main, "list").out.splitlines()
        self.assertIn("[stalled 2h]", next(l for l in listed if " older " in f" {l} "))
        self.assertNotIn("[stalled", next(l for l in listed if " newer " in f" {l} "))

    def test_drop_removes_the_task_so_its_name_is_free_again(self):
        worktree = self.start("given-up", {"feature_x.py": "def main(): pass\n"})
        self.assertExit(self.plyline(worktree, "drop"), 0, "git worktree remove")
        self.assertNotIn("refs/heads/given-up", self.refs())
        self.assertNotIn("refs/plyline/work/given-up", self.refs())
        self.assertExit(self.plyline(self.main, "list"), 0, f"nothing in progress; tasks merge into {BASE}")
        git(self.main, "worktree", "remove", "--force", str(worktree))
        git(self.main, "branch", "-D", "given-up", check=False)
        self.start("given-up")

    def test_drop_tells_how_to_delete_the_local_branch_the_worktree_keeps(self):
        worktree = self.start("given-up")
        out = self.plyline(worktree, "drop").out
        if self.SELF:
            # Dropping in the person's own repo deletes the branch itself
            self.assertNotIn("git branch -D", out)
        else:
            self.assertIn("git branch -D given-up", out)

    def test_a_dropped_task_name_can_be_started_again_after_following_what_drop_printed(self):
        worktree = self.start("feat/x", {"feature_x.py": "def main(): pass\n"})
        out = self.plyline(worktree, "drop").out
        steps = [line.strip() for line in out.splitlines() if line.strip().startswith("git ")]
        self.assertTrue(steps, out)
        for step in steps:
            git(self.main, *step.split()[1:])
        self.assertEqual(git(self.main, "branch", "--list", "feat/x"), "")
        self.start("feat/x")

    def start_with_section(self, branch):
        """A task whose worktree got the section from start, because the main checkout has it and the base doesn't"""
        self.assertExit(self.plyline(self.main, "init", "--rules"), 0, "AGENTS.md")
        result = self.plyline(self.main, "start", branch, "Title", "Scope")
        self.assertExit(result, 0, "commit it with this task")
        worktree = Path(result.out.split("Worktree: ")[1].splitlines()[0])
        identify(worktree, branch)
        return worktree

    def follow(self, out):
        """Runs the git commands drop printed, as its agent does, and returns what failed"""
        steps = [line.strip() for line in out.splitlines() if line.strip().startswith("git ")]
        self.assertTrue(steps, out)
        failed = []
        for step in steps:
            done = subprocess.run(step.split(), cwd=self.main, capture_output=True, text=True)
            if done.returncode:
                failed.append(f"{step}: {done.stderr}")
        return failed

    def test_user_drops_a_task_before_committing_and_what_drop_printed_removes_the_worktree(self):
        worktree = self.start_with_section("given-up")
        self.assertEqual(git(worktree, "status", "--porcelain"), "?? AGENTS.md")
        result = self.plyline(worktree, "drop")
        self.assertExit(result, 0, "AGENTS.md")
        self.assertEqual(self.follow(result.out), [])
        self.assertFalse(worktree.exists())

    def test_drop_takes_the_section_back_out_of_a_file_the_base_already_had(self):
        seed = self.start("seed", {"AGENTS.md": "# Agents\n\nBe kind.\n"})
        self.assertExit(self.plyline(seed, "wait"), 0)
        worktree = self.start_with_section("given-up")
        self.assertEqual(git(worktree, "status", "--porcelain"), "M AGENTS.md")
        result = self.plyline(worktree, "drop")
        self.assertExit(result, 0)
        self.assertEqual((worktree / "AGENTS.md").read_text(), "# Agents\n\nBe kind.\n")
        self.assertEqual(self.follow(result.out), [])
        self.assertFalse(worktree.exists())

    def test_drop_leaves_a_section_file_the_agent_changed_and_git_keeps_the_worktree(self):
        worktree = self.start_with_section("given-up")
        with open(worktree / "AGENTS.md", "a") as file:
            file.write("\nNotes of my own.\n")
        result = self.plyline(worktree, "drop")
        self.assertExit(result, 0)
        self.assertIn("contains modified or untracked files", "".join(self.follow(result.out)))
        self.assertIn("Notes of my own.", (worktree / "AGENTS.md").read_text())

    def test_drop_leaves_other_uncommitted_work_and_git_keeps_the_worktree(self):
        worktree = self.start_with_section("given-up")
        (worktree / "draft.py").write_text("x = 1\n")
        result = self.plyline(worktree, "drop")
        self.assertExit(result, 0)
        self.assertIn("contains modified or untracked files", "".join(self.follow(result.out)))
        self.assertEqual((worktree / "draft.py").read_text(), "x = 1\n")

    def test_drop_leaves_a_section_the_task_committed(self):
        worktree = self.start_with_section("given-up")
        write(worktree, {}, "Add the plyline section")
        self.push(worktree)
        result = self.plyline(worktree, "drop")
        self.assertExit(result, 0)
        self.assertNotIn("AGENTS.md", result.out)
        self.assertIn("plyline rules", (worktree / "AGENTS.md").read_text())

    def test_a_drop_that_fails_leaves_the_section_start_wrote(self):
        worktree = self.start_with_section("given-up")
        git(worktree, "config", "plyline.remote", str(self.tmp / "nowhere"))
        self.assertNotEqual(self.plyline(worktree, "drop").code, 0)
        self.assertIn("plyline rules", (worktree / "AGENTS.md").read_text())

    def test_a_task_that_leaves_the_section_untracked_merges_and_what_wait_printed_removes_the_worktree(self):
        worktree = self.start_with_section("scoped")
        (worktree / "feature_scoped.py").write_text("def main(): pass\n")
        git(worktree, "add", "feature_scoped.py")
        git(worktree, "commit", "-q", "-m", "Add a feature, leave the section out")
        self.push(worktree)
        result = self.plyline(worktree, "wait")
        self.assertExit(result, 0, "AGENTS.md")
        self.assertEqual(self.follow(result.out), [])
        self.assertFalse(worktree.exists())

    def test_drop_on_a_branch_that_isnt_a_task_ends_with_1_and_leaves_it(self):
        git(self.main, "switch", "-q", "-c", "develop", self.beta)
        write(self.main, {"feature_develop.py": "def main(): pass\n"}, "work on develop")
        if not self.SELF:
            git(self.main, "push", "-q", "origin", "develop")
        before = self.refs()
        self.assertExit(self.plyline(self.main, "drop"), 1, "no task is registered for develop")
        self.assertEqual(self.refs(), before)

    def test_start_refuses_line_breaks_in_the_title_or_scope(self):
        for title, scope in (("Search\nbase: main", "search"), ("Search", "search\rbase: main")):
            result = self.plyline(self.main, "start", "feat/search", title, scope)
            self.assertExit(result, 1, "line break")
        self.assertEqual(self.refs("refs/plyline/work/"), {})
        self.assertNotIn("refs/heads/feat/search", self.refs())

    def test_status_refuses_line_breaks_and_leaves_the_record_alone(self):
        worktree = self.start("feat/search")
        record = self.sha("refs/plyline/work/feat/search")
        for args in (("writing\nbase: main",), ("--risk", "1a2b3c4d why\nbase: main")):
            self.assertExit(self.plyline(worktree, "status", *args), 1, "line break")
        self.assertEqual(self.sha("refs/plyline/work/feat/search"), record)
        self.assertExit(self.plyline(self.main, "list"), 0, f"feat/search -> {BASE}")

    def test_list_says_when_nothing_is_in_progress(self):
        self.assertExit(self.plyline(self.main, "list"), 0, f"nothing in progress; tasks merge into {BASE}")

    def test_list_shows_who_is_merging_into_which_base_after_the_tasks(self):
        self.start("feat/search")
        with LockHolder(self.store, renew=False):
            listed = self.plyline(self.main, "list")
        self.assertExit(listed, 0)
        self.assertEqual(listed.out.splitlines(), [
            f"[in progress] feat/search -> {BASE} | Task feat/search | scope of feat/search | started | idle 0m",
            f"[merging] someone-else into {BASE}"])

    def test_list_with_a_branch_shows_each_update_of_its_record_oldest_first(self):
        worktree = self.start("feat/search")
        self.assertExit(self.plyline(worktree, "status", "writing tests"), 0)
        self.assertExit(self.plyline(worktree, "status", "--risk", "1a2b3c4d tests renamed"), 0)
        self.assertExit(self.plyline(worktree, "status", "waiting: approval"), 0)
        # Another machine sees the same history, which is what the history is for
        other = self.main if self.SELF else self.clone("other")
        result = self.plyline(other, "list", "feat/search")
        self.assertExit(result, 0, "Task feat/search")
        entries = [line for line in result.out.splitlines() if re.match(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} ", line)]
        self.assertEqual(len(entries), 4, result.out)
        self.assertIn("scope: scope of feat/search", entries[0])
        self.assertIn(f"base: {BASE}", entries[0])
        self.assertIn("status: started", entries[0])
        self.assertTrue(entries[1].endswith("status: writing tests"), entries[1])
        self.assertTrue(entries[2].endswith("risk: 1a2b3c4d tests renamed"), entries[2])
        self.assertTrue(entries[3].endswith("status: waiting: approval"), entries[3])

    def test_list_with_a_branch_that_isnt_a_task_ends_with_1(self):
        self.start("feat/search")
        self.assertExit(self.plyline(self.main, "list", "feat/nope"), 1, "no task is registered for feat/nope")

    def test_init_writes_the_settings_and_rules_prints_the_rules(self):
        fresh = self.tmp / "fresh"
        git(self.tmp, "init", "-q", str(fresh))
        self.assertExit(self.plyline(fresh, "init", "--base", "dev", "--check", "make lint", "--check", "make test"), 0)
        self.assertEqual(git(fresh, "config", "plyline.base"), "dev")
        self.assertEqual(git(fresh, "config", "--get-all", "plyline.check").splitlines(), ["make lint", "make test"])
        rules = self.plyline(fresh, "rules")
        self.assertExit(rules, 0, "plyline wait")


class TasksInOneRepoTest(TasksTest):
    SELF = True
