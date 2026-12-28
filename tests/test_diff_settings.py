"""What a task has to have approved doesn't hang on how git is set to show changes, which the task itself can set with
a .gitattributes, nor on the folder a command runs in"""
import os
import re
import subprocess
import sys
from pathlib import Path
from unittest import mock

from support import BASE, SRC, TESTS, PlylineTest, git

sys.path.insert(0, str(SRC))

from plyline import risk, settings  # noqa: E402
from plyline.dashboard.background_git import BackgroundGit  # noqa: E402
from plyline.git import Git  # noqa: E402

DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")
DROP_TWO_AND_THREE = DROP_THREE.replace("    def test_two(self):\n        self.assertEqual(1, 1)\n\n", "")
# A program git could show changes with, which shows none
SILENT = "true #"
# Not a line end to git, but one to Python
HIDDEN_SKIP = "    x = 1\r    @unittest.skip('flaky')\n    def test_"


def commit_bytes(path, files, message):
    """Like support.write, which writes other line ends on Windows; None deletes a file"""
    for name, content in files.items():
        target = Path(path) / name
        if content is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content if isinstance(content, bytes) else content.encode())
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", message)
    return git(path, "rev-parse", "HEAD")


class DiffSettingsTest(PlylineTest):
    def seed(self, files):
        """Files the integration branch holds before any task starts"""
        git(self.main, "switch", "-q", "-c", "seed", self.beta)
        commit_bytes(self.main, files, "seed more")
        if self.SELF:
            git(self.main, "branch", "-f", BASE, "HEAD")
        else:
            git(self.main, "push", "-q", "origin", f"HEAD:{BASE}")

    def change(self, files, branch="lost"):
        worktree = self.start(branch)
        commit_bytes(worktree, files, "change the tests")
        self.push(worktree)
        return worktree

    def give_reason(self, cwd, env=None):
        asked = self.plyline(cwd, "wait", env=env)
        self.assertExit(asked, 11)
        digest = re.search(r'--risk "([0-9a-f]{8}) <reason>"', asked.out)[1]
        self.assertExit(self.plyline(cwd, "status", "--risk", f"{digest} it is for the test"), 0)

    def assertPersonNeeded(self, worktree, listed, then, folder=".", env=None):
        """The task waits for a reason and an approval, and for both again once the files in then have changed it"""
        before = self.sha(f"refs/heads/{BASE}")
        cwd = worktree / folder
        self.give_reason(cwd, env)
        asked = self.plyline(cwd, "wait", env=env)
        self.assertExit(asked, 10, listed)
        digest = re.search(r"--digest ([0-9a-f]{8})", asked.out)[1]
        self.assertExit(self.plyline(cwd, "approve", "lost", "--digest", digest, env=env), 0, listed)
        commit_bytes(worktree, then, "change the tests again")
        self.push(worktree)
        self.give_reason(cwd, env)
        asked = self.plyline(cwd, "wait", env=env)
        self.assertExit(asked, 10, listed)
        self.assertEqual(self.sha(f"refs/heads/{BASE}"), before)
        digest = re.search(r"--digest ([0-9a-f]{8})", asked.out)[1]
        self.assertExit(self.plyline(cwd, "approve", "lost", "--digest", digest, env=env), 0)
        self.assertExit(self.plyline(cwd, "wait", env=env), 0)

    def assertLostTestNeedsPerson(self, attributes=None, **options):
        files = {"test_lib.py": DROP_THREE}
        if attributes:
            files[".gitattributes"] = f"{attributes}\n"
        self.assertPersonNeeded(self.change(files), "test_lib.py: test_three", {"test_lib.py": DROP_TWO_AND_THREE},
                                **options)

    def test_a_task_that_tells_git_not_to_show_a_test_file_still_needs_a_person(self):
        self.assertLostTestNeedsPerson("test_lib.py -diff")

    def test_a_task_that_calls_its_test_files_binary_still_needs_a_person(self):
        self.assertLostTestNeedsPerson("*.py binary")

    def test_a_task_that_has_git_convert_a_test_file_first_still_needs_a_person(self):
        git(self.main, "config", "diff.shown.textconv", SILENT)
        self.assertLostTestNeedsPerson("test_lib.py diff=shown")

    def test_a_task_that_has_a_program_show_a_test_file_still_needs_a_person(self):
        git(self.main, "config", "diff.shown.command", SILENT)
        self.assertLostTestNeedsPerson("test_lib.py diff=shown")

    def test_a_lost_test_needs_a_person_from_a_subfolder_too(self):
        self.assertLostTestNeedsPerson(folder="web")

    def test_a_lost_test_needs_a_person_from_a_subfolder_git_is_set_to_keep_to(self):
        git(self.main, "config", "diff.relative", "true")
        self.assertLostTestNeedsPerson(folder="web")

    def test_an_approval_covers_only_what_was_approved_when_git_shows_names_without_a_prefix(self):
        git(self.main, "config", "diff.noprefix", "true")
        self.assertLostTestNeedsPerson()

    def test_an_approval_covers_only_what_was_approved_when_git_shows_other_prefixes(self):
        git(self.main, "config", "diff.mnemonicPrefix", "true")
        self.assertLostTestNeedsPerson()

    def test_a_lost_test_needs_a_person_when_a_program_shows_every_change(self):
        git(self.main, "config", "diff.external", SILENT)
        self.assertLostTestNeedsPerson()

    def test_a_lost_test_needs_a_person_when_pathspecs_are_taken_literally(self):
        self.assertLostTestNeedsPerson(env={"GIT_LITERAL_PATHSPECS": "1"})

    def test_a_skip_marker_behind_a_carriage_return_needs_a_person(self):
        worktree = self.change({"test_lib.py": TESTS.replace("    def test_one", f"{HIDDEN_SKIP}one")})
        self.assertPersonNeeded(worktree, "test_lib.py: @unittest.skip('flaky')",
                                {"test_lib.py": TESTS.replace("    def test_", HIDDEN_SKIP)})

    def test_a_lost_test_needs_a_person_in_a_file_that_gains_a_nul(self):
        tests = "".join(f'it("{name}", () => {{\n  expect(f()).toBe("{name}")\n}})\n\n' for name in ("a", "b", "c"))
        self.seed({"zero.test.js": tests})
        one, two, _ = tests.split("\n\n", 2)
        self.assertPersonNeeded(self.change({"zero.test.js": f"// \0\n{one}\n\n{two}\n"}), "zero.test.js: c",
                                {"zero.test.js": f"// \0\n{one}\n"})

    def test_a_risky_path_needs_a_reason_from_a_subfolder_too(self):
        git(self.main, "config", "plyline.riskPath", "lib.py")
        worktree = self.change({"lib.py": "def f(): return 1  # same\n"})
        self.assertExit(self.plyline(worktree / "web", "wait"), 11, "lib.py")
        self.give_reason(worktree / "web")
        self.assertExit(self.plyline(worktree / "web", "wait"), 0)


class DiffSettingsInOneRepoTest(DiffSettingsTest):
    SELF = True


class SameReviewTest(PlylineTest):
    """The review of a change under one setting after another, as the commands and the dashboard read it"""
    SELF = True

    def review(self, old, new, folder=".", reader=Git):
        there = reader(self.main / folder)
        return risk.review(there, old, new, settings.load(there).risk_paths, [])

    def changed(self, before, after):
        return commit_bytes(self.main, before, "before"), commit_bytes(self.main, after, "after")

    def test_no_setting_changes_a_review_or_its_digests(self):
        def blocks(order):
            return "".join(f"def test_{name}():\n    assert f() == {body}\n\n" for name, body in order.split())
        # Repeated blocks, which each algorithm and the indent heuristic match in ways of their own
        old, new = self.changed(
            {"test_lib.py": TESTS, "tests/spread.txt": "a\nb\nc\nd\ne\n", ".github/ci.yml": "a: 1\nb: 2\nc: 3\n",
             "tests/patience.txt": blocks("b1 b1 a0 b1 a1 a1"), "tests/indent.txt": blocks("a1 a0 c0 b1 c0 c1"),
             "test_gone.py": TESTS},
            {"test_lib.py": DROP_THREE, "tests/spread.txt": "a\nc\ne\n", ".github/ci.yml": "a: 2\nb: 2\nc: 4\n",
             "tests/patience.txt": blocks("b1 a1 a0"), "tests/indent.txt": blocks("c1 a0 c0 b1 c1"),
             "test_gone.py": None})
        plain = self.review(old, new)
        self.assertEqual(sorted(plain.record), [".github/ci.yml", "test_gone.py", "test_lib.py", "tests/indent.txt",
                                                "tests/patience.txt", "tests/spread.txt"])
        for key, value in (("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("diff.srcPrefix", "x/y/"),
                           ("diff.external", SILENT), ("diff.context", "9"), ("diff.interHunkContext", "9"),
                           ("diff.algorithm", "patience"), ("diff.indentHeuristic", "false"),
                           ("diff.renames", "copies"), ("diff.orderFile", "no such file"), ("color.ui", "always"),
                           ("color.diff", "always"), ("core.quotePath", "true"), ("core.bigFileThreshold", "1")):
            for reader in (Git, BackgroundGit):
                with self.subTest(f"{key}={value}", reader=reader.__name__):
                    git(self.main, "config", key, value)
                    try:
                        self.assertEqual(self.review(old, new, reader=reader), plain)
                    finally:
                        git(self.main, "config", "--unset", key)

    def commit_tree(self, files, parent="HEAD"):
        """A commit of files whose names this machine's file system may not take or may not tell apart"""
        entries = b""
        for name, text in files.items():
            blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.main, input=text.encode(),
                                  capture_output=True, check=True).stdout.strip()
            entries += b"100644 " + blob + b"\t" + name.encode() + b"\0"
        index = {"GIT_INDEX_FILE": str(self.tmp / f"index-{len(list(self.tmp.iterdir()))}")}
        subprocess.run(["git", "update-index", "-z", "--index-info"], cwd=self.main, input=entries, check=True,
                       env={**os.environ, **index})
        return git(self.main, "commit-tree", git(self.main, "write-tree", env=index), "-m", "files", "-p", parent)

    def test_no_environment_variable_changes_a_review_or_its_digests(self):
        git(self.main, "config", "plyline.riskPath", "*.cfg")
        old = self.commit_tree({"test_lib.py": TESTS, "TEST_LIB.py": TESTS, "web/a.cfg": "a\n"})
        new = self.commit_tree({"test_lib.py": DROP_THREE.replace("(1, 1)", "(2, 2)", 1), "TEST_LIB.py": f"{TESTS}#\n",
                                "web/a.cfg": "b\n"}, old)
        plain = self.review(old, new)
        self.assertEqual(sorted(plain.record), ["test_lib.py", "web/a.cfg"])
        for name, value in (("GIT_DIFF_OPTS", "--unified=9"), ("GIT_EXTERNAL_DIFF", SILENT),
                            ("GIT_LITERAL_PATHSPECS", "1"), ("GIT_NOGLOB_PATHSPECS", "1"),
                            ("GIT_GLOB_PATHSPECS", "1"), ("GIT_ICASE_PATHSPECS", "1")):
            for reader in (Git, BackgroundGit):
                with self.subTest(name, reader=reader.__name__), mock.patch.dict(os.environ, {name: value}):
                    self.assertEqual(self.review(old, new, reader=reader), plain)

    def test_a_risky_path_set_in_any_form_counts_from_the_root(self):
        old, new = self.changed({"src/a.py": "a\n", "src/b.py": "b\n", "web/src/a.py": "a\n"},
                                {"src/a.py": "a2\n", "src/b.py": "b2\n", "web/src/a.py": "a2\n"})
        for paths in (["src/a.py"], ["./src/a.py"], [":(literal)src/a.py"], [":(top)src/a.py"], [":/src/a.py"],
                      ["src", ":!src/b.py"], ["src", ":(exclude)src/b.py"], ["src", ":^/src/b.py"]):
            for folder in (".", "web"):
                with self.subTest(paths=paths, folder=folder):
                    found = risk.changed_files(Git(self.main / folder), old, new, paths)
                    self.assertEqual(list(found), ["src/a.py"])

    def test_lines_a_test_file_loses_count_when_its_name_is_spelled_with_combining_characters(self):
        name = "test_cafe\u0301.py"
        old = self.commit_tree({name: TESTS})
        new = self.commit_tree({name: TESTS.replace("self.assertEqual(1, 1)", "print()", 1)}, old)
        # As git init sets it on macOS, where git then spells the names it is given in another way
        git(self.main, "config", "core.precomposeUnicode", "true")
        self.assertEqual(self.review(old, new).record, {name: f"{name} (test lines removed: 1)"})

    def test_a_submodule_among_the_tests_counts_whatever_the_repo_says_to_show_of_it(self):
        def commit(sha):
            git(self.main, "update-index", "--add", "--cacheinfo", f"160000,{sha * 40},tests/vendored")
            git(self.main, "commit", "-q", "-m", "move the submodule")
            return git(self.main, "rev-parse", "HEAD")
        old, new = commit("1"), commit("2")
        plain = self.review(old, new)
        self.assertEqual(plain.record, {"tests/vendored": "tests/vendored (test lines removed: 1)"})
        (self.main / ".gitmodules").write_text('[submodule "vendored"]\n\tpath = tests/vendored\n\turl = ../vendored\n'
                                               "\tignore = all\n")
        self.assertEqual(self.review(old, new), plain)
        git(self.main, "config", "diff.submodule", "log")
        self.assertEqual(self.review(old, new), plain)

    def test_a_carriage_return_hides_no_lost_test_or_assertion(self):
        hidden = TESTS.replace("    def test_three", "    x = 1\r    def test_three")
        old, new = self.changed({"test_lib.py": hidden}, {"test_lib.py": DROP_THREE})
        self.assertEqual(self.review(old, new).tests.lost(), [("test_lib.py", "test_three")])
        old, new = self.changed({"test_lib.py": "# same\rassert f() == 1\n"}, {"test_lib.py": "# same\rpass\n"})
        self.assertEqual(self.review(old, new).record, {"test_lib.py": "test_lib.py (test lines removed: 1)"})

    def test_a_skip_marker_behind_a_carriage_return_counts_in_every_language(self):
        for name, line in (("sum.test.js", "f()\rit.skip('adds', () => {})\n"), ("sum_test.go", "x()\r\tt.Skip()\n"),
                           ("SumTest.java", "int x;\r@Disabled\n"), ("sum_spec.rb", "x = 1\rskip 'later'\n"),
                           ("test_sum.rs", "\r#[ignore]\n")):
            with self.subTest(name):
                old, new = self.changed({name: "\n"}, {name: f"\n{line}"})
                self.assertEqual(self.review(old, new).tests.markers, [(name, line.split("\r")[1].strip())])

    def test_a_carriage_return_makes_no_test_out_of_a_comment(self):
        # Go reads on past a carriage return in a comment
        test = "func TestSum(t *testing.T) {\n\tcheck(t)\n}\n"
        old, new = self.changed({"sum_test.go": test}, {"sum_test.go": "// \rfunc TestAdd(t *testing.T) {\n"})
        self.assertEqual(self.review(old, new).tests.added, [])

    def test_an_approval_does_not_cover_line_ends_turned_into_carriage_returns(self):
        old, listed = self.changed({"test_lib.py": "assert f()\nassert g()\n"}, {"test_lib.py": "x\n+y\n"})
        joined = commit_bytes(self.main, {"test_lib.py": "x\r++y\n"}, "join them")
        self.assertNotEqual(self.review(old, listed).reason_digest, self.review(old, joined).reason_digest)

    def test_data_that_is_binary_by_its_content_loses_no_lines_among_the_tests(self):
        image, video = b"\x89PNG\0\n\xff\n\xfe\n", b"G\0\xff\n\xfe\ndef\n"
        old, new = self.changed({"tests/image.png": image, "tests/video.ts": video, "tests/gone.db": b"db\0\na\n"},
                                {"tests/image.png": image[:6], "tests/video.ts": video[:4], "tests/gone.db": None})
        self.assertEqual(self.review(old, new).record, {})

    def test_a_nul_hides_no_line_that_a_test_file_loses(self):
        code, data = "f()\nassert(g())\n", "a\nb\n"
        for name, before, after in (("tests/sum.js", f"// \0\n{code}", "// \0\nf()\n"), ("tests/data.txt", data, "\0\nb\n")):
            with self.subTest(name):
                old, new = self.changed({name: before}, {name: after})
                self.assertEqual(self.review(old, new).record, {name: f"{name} (test lines removed: 1)"})

    def test_a_reason_for_a_binary_file_covers_each_of_its_bytes(self):
        name = ".github/logo.png"
        old, first = self.changed({name: b"\x89PNG\0\n"}, {name: b"\x89PNG\0\na\r\nb\n"})
        second = commit_bytes(self.main, {name: b"\x89PNG\0\na\nb\n"}, "another line end")
        self.assertNotEqual(self.review(old, first).reason_digest, self.review(old, second).reason_digest)
