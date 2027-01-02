"""init's section in AGENTS.md and CLAUDE.md, which tells agents in the repo to follow plyline rules"""
import shutil
import tempfile
import unittest
from pathlib import Path

from support import BASE, PlylineTest, _remove_read_only, git, identify, write

START = "<!-- plyline:start -->"
END = "<!-- plyline:end -->"


class InitSectionTest(PlylineTest):
    def setUp(self):
        # A fresh repo that has never seen plyline; the remote and clones of PlylineTest would only get in the way
        self.repo = Path(tempfile.mkdtemp(prefix="plyline-init-"))
        self.addCleanup(shutil.rmtree, self.repo, onerror=_remove_read_only)
        git(self.repo, "init", "-q")

    def init(self, *args):
        return self.plyline(self.repo, "init", "--check", "make test", *args)

    def read(self, name):
        return (self.repo / name).read_text(encoding="utf-8")

    def assertOneSection(self, name):
        text = self.read(name)
        self.assertEqual(text.count(START), 1, text)
        self.assertEqual(text.count(END), 1, text)
        self.assertIn("plyline rules", text)
        self.assertIn("git config plyline.check", text)

    def test_first_init_creates_agents_md_when_the_repo_has_neither_file(self):
        result = self.init()
        self.assertExit(result, 0, "AGENTS.md")
        self.assertOneSection("AGENTS.md")
        self.assertFalse((self.repo / "CLAUDE.md").exists())

    def test_first_init_adds_the_section_after_what_agents_md_holds(self):
        (self.repo / "AGENTS.md").write_text("# Our rules\n\nUse tabs.", encoding="utf-8")
        self.assertExit(self.init(), 0)
        text = self.read("AGENTS.md")
        self.assertTrue(text.startswith("# Our rules\n\nUse tabs.\n"), text)
        self.assertLess(text.index("Use tabs."), text.index(START))
        self.assertOneSection("AGENTS.md")

    def test_first_init_writes_both_files_when_both_exist(self):
        (self.repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
        (self.repo / "CLAUDE.md").write_text("# Claude\n", encoding="utf-8")
        result = self.init()
        self.assertExit(result, 0, "CLAUDE.md")
        self.assertOneSection("AGENTS.md")
        self.assertOneSection("CLAUDE.md")

    def test_first_init_leaves_a_claude_md_that_imports_agents_md_alone(self):
        (self.repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
        (self.repo / "CLAUDE.md").write_text("@AGENTS.md\n\n## Claude Code\n", encoding="utf-8")
        self.assertExit(self.init(), 0)
        self.assertOneSection("AGENTS.md")
        self.assertEqual(self.read("CLAUDE.md"), "@AGENTS.md\n\n## Claude Code\n")

    def test_first_init_writes_claude_md_when_it_is_the_only_file(self):
        (self.repo / "CLAUDE.md").write_text("# Claude\n", encoding="utf-8")
        self.assertExit(self.init(), 0)
        self.assertOneSection("CLAUDE.md")
        self.assertFalse((self.repo / "AGENTS.md").exists())

    def test_first_init_keeps_windows_line_endings(self):
        (self.repo / "AGENTS.md").write_bytes(b"# Agents\r\nUse tabs.\r\n")
        self.assertExit(self.init(), 0)
        data = (self.repo / "AGENTS.md").read_bytes()
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
        self.assertIn(START.encode(), data)

    def test_first_init_from_a_subfolder_writes_at_the_root_of_the_repo(self):
        (self.repo / "src").mkdir()
        self.assertExit(self.plyline(self.repo / "src", "init", "--check", "make test"), 0)
        self.assertOneSection("AGENTS.md")
        self.assertFalse((self.repo / "src" / "AGENTS.md").exists())

    def test_init_again_replaces_the_section_instead_of_adding_another(self):
        self.assertExit(self.init(), 0)
        text = self.read("AGENTS.md")
        stale = text.replace("plyline rules", "plyline rulez")
        (self.repo / "AGENTS.md").write_text(stale + "\n# Kept after\n", encoding="utf-8")
        self.assertExit(self.init(), 0)
        self.assertOneSection("AGENTS.md")
        self.assertNotIn("plyline rulez", self.read("AGENTS.md"))
        self.assertIn("# Kept after", self.read("AGENTS.md"))

    def test_init_again_does_not_bring_back_a_section_someone_deleted(self):
        self.assertExit(self.init(), 0)
        (self.repo / "AGENTS.md").unlink()
        result = self.init()
        self.assertExit(result, 0)
        self.assertFalse((self.repo / "AGENTS.md").exists())
        self.assertNotIn("AGENTS.md", result.out)

    def test_a_section_deleted_after_an_init_without_options_stays_deleted(self):
        self.assertExit(self.plyline(self.repo, "init"), 0)
        (self.repo / "AGENTS.md").unlink()
        self.assertExit(self.init(), 0)
        self.assertFalse((self.repo / "AGENTS.md").exists())

    def test_init_with_rules_adds_the_section_back(self):
        self.assertExit(self.init(), 0)
        (self.repo / "AGENTS.md").write_text("# Agents\n", encoding="utf-8")
        result = self.init("--rules")
        self.assertExit(result, 0, "AGENTS.md")
        self.assertOneSection("AGENTS.md")

    def test_first_init_with_no_option_writes_the_section(self):
        result = self.plyline(self.repo, "init")
        self.assertExit(result, 0, "AGENTS.md")
        self.assertOneSection("AGENTS.md")

    def test_init_with_only_rules_writes_the_section_in_a_repo_with_no_settings(self):
        result = self.plyline(self.repo, "init", "--rules")
        self.assertExit(result, 0, "AGENTS.md")
        self.assertOneSection("AGENTS.md")

    def test_first_init_says_how_to_keep_or_drop_the_section(self):
        result = self.init()
        self.assertExit(result, 0, "commit")
        self.assertIn("--rules", result.out)

    def test_init_commits_nothing(self):
        self.assertExit(self.init(), 0)
        self.assertEqual(git(self.repo, "rev-list", "--all"), "")
        self.assertIn("?? AGENTS.md", git(self.repo, "status", "--porcelain"))


class FirstTimeMessagesTest(PlylineTest):
    """What a person meets in a new folder, each case ending in what to do next"""

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix="plyline-first-"))
        self.addCleanup(shutil.rmtree, self.repo, onerror=_remove_read_only)

    def test_commands_outside_a_git_repo_say_to_run_git_init_and_write_nothing(self):
        for args in (("init",), ("init", "--check", "true"), ("list",), ("start", "task", "Title", "Scope")):
            with self.subTest(args=args):
                result = self.plyline(self.repo, *args)
                self.assertExit(result, 8, "not a git repository; run git init first")
                self.assertNotIn("failed", result.out)
        self.assertEqual(list(self.repo.iterdir()), [])

    def test_init_without_a_check_says_none_is_set_and_shows_how_to_set_one(self):
        git(self.repo, "init", "-q")
        result = self.plyline(self.repo, "init")
        self.assertExit(result, 0, 'plyline init --check "<command>"')
        self.assertIn("no check is set", result.out.lower())
        self.assertTrue((self.repo / "AGENTS.md").exists())

    def test_init_without_a_base_writes_the_default_one(self):
        git(self.repo, "init", "-q")
        self.assertExit(self.plyline(self.repo, "init", "--check", "true"), 0, f"plyline.base {BASE}")
        self.assertEqual(git(self.repo, "config", "--local", "plyline.base"), BASE)

    def test_init_without_a_base_keeps_the_one_that_is_set(self):
        git(self.repo, "init", "-q")
        self.plyline(self.repo, "init", "--base", "dev", "--check", "true")
        self.assertExit(self.plyline(self.repo, "init", "--check", "make test"), 0, "plyline.base dev")
        self.assertEqual(git(self.repo, "config", "--get-all", "plyline.base"), "dev")

    def test_init_without_options_adds_the_base_to_a_clone_set_up_before_init_wrote_it(self):
        git(self.repo, "init", "-q")
        git(self.repo, "config", "plyline.check", "make lint")
        git(self.repo, "config", "--add", "plyline.check", "make test")
        self.assertExit(self.plyline(self.repo, "init"), 0)
        self.assertEqual(git(self.repo, "config", "plyline.base"), BASE)
        self.assertEqual(git(self.repo, "config", "--get-all", "plyline.check").splitlines(), ["make lint", "make test"])

    def test_init_with_a_check_does_not_say_none_is_set(self):
        git(self.repo, "init", "-q")
        self.assertNotIn("no check", self.plyline(self.repo, "init", "--check", "true").out.lower())

    def test_init_again_without_options_stays_quiet_about_a_check_set_before(self):
        git(self.repo, "init", "-q")
        self.plyline(self.repo, "init", "--check", "true")
        self.assertNotIn("no check", self.plyline(self.repo, "init").out.lower())

    def test_init_with_no_check_sets_check_to_none_and_says_merges_go_unchecked(self):
        git(self.repo, "init", "-q")
        self.plyline(self.repo, "init", "--check", "true")
        result = self.plyline(self.repo, "init", "--no-check")
        self.assertExit(result, 0, "plyline.check none")
        self.assertIn("[no check]", result.out)
        self.assertEqual(git(self.repo, "config", "--get-all", "plyline.check"), "none")
        self.assertTrue((self.repo / "AGENTS.md").exists())

    def test_init_with_a_check_after_no_check_replaces_none(self):
        git(self.repo, "init", "-q")
        self.assertExit(self.plyline(self.repo, "init", "--no-check"), 0)
        self.assertExit(self.plyline(self.repo, "init", "--check", "true"), 0)
        self.assertEqual(git(self.repo, "config", "--get-all", "plyline.check"), "true")

    def test_init_with_both_check_and_no_check_ends_with_8_and_sets_nothing(self):
        git(self.repo, "init", "-q")
        result = self.plyline(self.repo, "init", "--check", "true", "--no-check")
        self.assertExit(result, 8, "not allowed with")
        self.assertEqual(git(self.repo, "config", "--get-all", "plyline.check", check=False), "")

    def test_a_malformed_check_in_a_first_init_ends_with_1_says_why_and_writes_nothing(self):
        git(self.repo, "init", "-q")
        config = (self.repo / ".git/config").read_text()
        hooks = sorted((self.repo / ".git/hooks").glob("*"))
        for check, why in (("npm ci && npm test", "'&&' is shell syntax"), ('python "unclosed', "No closing quotation"),
                           ("", "empty check command")):
            with self.subTest(check=check):
                result = self.plyline(self.repo, "init", "--base", "dev", "--remote", ".", "--self-approve", "--rules",
                                      "--check", check)
                self.assertExit(result, 1, why)
                self.assertIn(repr(check), result.out)
                self.assertEqual((self.repo / ".git/config").read_text(), config)
                self.assertFalse((self.repo / "AGENTS.md").exists())
                self.assertEqual(sorted((self.repo / ".git/hooks").glob("*")), hooks)

    def test_one_malformed_check_among_several_keeps_every_setting_as_it_was(self):
        git(self.repo, "init", "-q")
        self.plyline(self.repo, "init", "--base", "dev", "--remote", ".", "--check", "make test", "--self-approve")
        config = (self.repo / ".git/config").read_text()
        result = self.plyline(self.repo, "init", "--base", "other", "--remote", "origin", "--no-self-approve",
                              "--check", "make lint", "--check", "make a; make b", "--check", "make c | tee log")
        self.assertExit(result, 1, "'make a; make b'")
        self.assertIn("'make c | tee log'", result.out)
        self.assertNotIn("'make lint'", result.out)
        self.assertEqual((self.repo / ".git/config").read_text(), config)

    def test_init_takes_a_check_whose_command_isnt_there_yet(self):
        git(self.repo, "init", "-q")
        self.assertExit(self.plyline(self.repo, "init", "--check", "plyline-no-such-check-command --all"), 0)
        self.assertEqual(git(self.repo, "config", "--get-all", "plyline.check"), "plyline-no-such-check-command --all")

    def test_init_with_self_approve_turns_it_on_and_says_what_that_means(self):
        git(self.repo, "init", "-q")
        result = self.plyline(self.repo, "init", "--check", "true", "--self-approve")
        self.assertExit(result, 0, "[self-approved]")
        self.assertEqual(git(self.repo, "config", "--get", "plyline.selfApprove"), "true")
        self.assertIn("[self-approved]", self.plyline(self.repo, "init").out)

    def test_init_with_no_self_approve_turns_it_off_again(self):
        git(self.repo, "init", "-q")
        self.plyline(self.repo, "init", "--check", "true", "--self-approve")
        result = self.plyline(self.repo, "init", "--no-self-approve")
        self.assertExit(result, 0)
        self.assertNotIn("self", result.out.lower())
        self.assertEqual(git(self.repo, "config", "--get", "plyline.selfApprove", check=False), "")

    def test_init_with_both_self_approve_and_no_self_approve_ends_with_8_and_sets_nothing(self):
        git(self.repo, "init", "-q")
        result = self.plyline(self.repo, "init", "--self-approve", "--no-self-approve")
        self.assertExit(result, 8, "not allowed with")
        self.assertEqual(git(self.repo, "config", "--get", "plyline.selfApprove", check=False), "")

    def test_init_in_a_repo_with_ci_asks_agents_to_look_at_what_triggers_it(self):
        for name in (".github/workflows/test.yml", ".github/workflows/test.yaml", ".gitlab-ci.yml"):
            with self.subTest(name=name):
                repo = self.repo / name.replace("/", "-")
                (repo / name).parent.mkdir(parents=True)
                (repo / name).write_text("on: push\n", encoding="utf-8")
                (repo / "src").mkdir()
                git(repo, "init", "-q")
                for args in (("--check", "make test"), ()):
                    result = self.plyline(repo / "src", "init", *args)
                    self.assertExit(result, 0, "docs/ci.md")
                    self.assertIn("tell the person", result.out)
                self.assertEqual((repo / name).read_text(encoding="utf-8"), "on: push\n")

    def test_init_says_nothing_of_ci_where_plyline_starts_none(self):
        git(self.repo, "init", "-q")
        (self.repo / ".github/workflows").mkdir(parents=True)
        (self.repo / ".github/workflows/README.md").write_text("None yet\n", encoding="utf-8")
        self.assertNotIn("docs/ci.md", self.plyline(self.repo, "init", "--check", "make test").out)
        (self.repo / ".gitlab-ci.yml").write_text("test: {script: make test}\n", encoding="utf-8")
        without_remote = self.plyline(self.repo, "init", "--remote", ".")
        self.assertExit(without_remote, 0)
        self.assertNotIn("docs/ci.md", without_remote.out)

    def test_a_missing_remote_says_how_to_add_it_or_to_do_without(self):
        git(self.repo, "init", "-q")
        for args in (("list",), ("start", "task", "Title", "Scope")):
            with self.subTest(args=args):
                result = self.plyline(self.repo, *args)
                self.assertExit(result, 8, "git remote add origin")
                self.assertIn("plyline init --remote .", result.out)

    def test_an_unreachable_remote_that_exists_gets_no_hint_about_adding_it(self):
        git(self.repo, "init", "-q")
        git(self.repo, "remote", "add", "origin", str(self.repo / "nowhere.git"))
        result = self.plyline(self.repo, "list")
        self.assertExit(result, 8, "can't read origin")
        self.assertNotIn("git remote add", result.out)

    def test_a_first_repo_goes_from_git_init_to_a_started_task(self):
        git(self.repo, "init", "-q", "-b", "main")
        identify(self.repo)
        hint = self.plyline(self.repo, "init")
        self.assertExit(hint, 0, "--check")
        result = self.plyline(self.repo, "init", "--remote", ".", "--check", "true")
        self.assertExit(result, 0, "plyline.remote .")
        write(self.repo, {"README.md": "hello\n"}, "first commit")
        early = self.plyline(self.repo, "start", "task", "Title", "Scope")
        self.assertExit(early, 1, f"git branch {BASE}")
        git(self.repo, "branch", BASE)
        self.assertExit(self.plyline(self.repo, "start", "task", "Title", "Scope"), 0, "Started task")


if __name__ == "__main__":
    unittest.main()
