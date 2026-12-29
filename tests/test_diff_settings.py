"""What a task has to have approved doesn't hang on how git is set to show changes, which the task itself can set with
a .gitattributes, nor on the folder a command runs in"""
import os
import re
import subprocess
import sys
import tempfile
import tracemalloc
import unicodedata
from pathlib import Path
from unittest import mock

from support import BASE, SRC, TESTS, PlylineTest, git

sys.path.insert(0, str(SRC))

from plyline import changes, risk, settings  # noqa: E402
from plyline.dashboard.background_git import BackgroundGit  # noqa: E402
from plyline.git import Git, GitError  # noqa: E402

DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")
DROP_TWO_AND_THREE = DROP_THREE.replace("    def test_two(self):\n        self.assertEqual(1, 1)\n\n", "")
# A program git could show changes with, which shows none
SILENT = "true #"
PNG = b"\x89PNG\r\n\x1a\n"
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

    def test_code_the_repo_has_marked_as_binary_before_the_task_merges_and_is_delivered_whatever_its_bytes(self):
        self.seed({".gitattributes": "*.min.js binary\n", "tests/a.min.js": b"var a='caf\xe9',b=1;c()\n"})
        seeded = git(self.main, "rev-parse", "HEAD")
        worktree = self.change({"tests/a.min.js": b"var z='na\xefve';y(z,2)\n"})
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertExit(self.plyline(self.main, "deliver", "--into", "main", "--since", seeded), 0, "Task lost")

    def test_a_file_a_risky_path_leaves_out_needs_no_reason_with_an_accent_in_its_name(self):
        name = "docs/caf\u00e9.md"
        self.seed({name: "a\n", "docs/b.md": "b\n"})
        git(self.main, "config", "plyline.riskPath", "docs")
        git(self.main, "config", "--add", "plyline.riskPath", f":!{name}")
        worktree = self.change({name: "a2\n"})
        self.assertExit(self.plyline(worktree, "wait"), 0)
        self.assertExit(self.plyline(self.change({"docs/b.md": "b2\n"}, "other"), "wait"), 11, "docs/b.md")

    def test_deliver_reads_hidden_code_when_an_alias_names_the_work_tree(self):
        self.seed({".gitattributes": "*.min.js binary\n", "tests/a.min.js": b"var a='caf\xe9'\n"})
        seeded = git(self.main, "rev-parse", "HEAD")
        self.assertExit(self.plyline(self.change({"tests/a.min.js": b"var z='na\xefve'\n"}), "wait"), 0)
        self.assertExit(self.plyline(self.main, "deliver", "--into", "main", "--since", seeded,
                                     env={"GIT_WORK_TREE": str(self.main)}), 0, "Task lost")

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

    def review(self, old, new, folder=".", reader=Git, checks=()):
        there = reader(self.main / folder)
        return risk.review(there, old, new, settings.load(there).risk_paths, checks)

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

    def test_no_attribute_changes_a_review_or_its_digests(self):
        old, new = self.changed({"test_lib.py": TESTS, ".github/ci.yml": "a: 1\nb: 2\n"},
                                {"test_lib.py": DROP_THREE, ".github/ci.yml": "a: 2\nb: 2\n"})
        plain = self.review(old, new)
        info = self.main / ".git" / "info" / "attributes"
        info.parent.mkdir(exist_ok=True)
        for attributes in ("-diff", "binary", "diff", "diff=shown"):
            with self.subTest(attributes):
                info.write_bytes(f"* {attributes}\n".encode())
                self.assertEqual(self.review(old, new), plain)

    def commit_tree(self, files, parent="HEAD"):
        """A commit of files whose names this machine's file system may not take or may not tell apart"""
        contents = {text: text if isinstance(text, bytes) else text.encode() for text in files.values()}
        blobs = {text: subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.main, input=content,
                                      capture_output=True, check=True).stdout.strip() for text, content in contents.items()}
        entries = b"".join(b"100644 " + blobs[text] + b"\t" + name.encode() + b"\0" for name, text in files.items())
        index = {"GIT_INDEX_FILE": str(self.tmp / f"index-{len(list(self.tmp.iterdir()))}")}
        # Git on Windows leaves out names that a file there can't have, which a repo from another system can hold
        subprocess.run(["git", "-c", "core.protectNTFS=false", "update-index", "-z", "--index-info"], cwd=self.main,
                       input=entries, check=True, env={**os.environ, **index})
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
                    found = changes.changed_files(Git(self.main / folder), old, new, paths)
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
        for name, before, after in (("tests/sum.js", f"// \0\n{code}", "// \0\nf()\n"),
                                    ("tests/data.txt", data, "\0\nb\n")):
            with self.subTest(name):
                old, new = self.changed({name: before}, {name: after})
                self.assertEqual(self.review(old, new).record, {name: f"{name} (test lines removed: 1)"})

    def test_a_reason_for_a_binary_file_covers_each_of_its_bytes(self):
        name = ".github/logo.png"
        old, first = self.changed({name: b"\x89PNG\0\n"}, {name: b"\x89PNG\0\na\r\nb\n"})
        second = commit_bytes(self.main, {name: b"\x89PNG\0\na\nb\n"}, "another line end")
        self.assertNotEqual(self.review(old, first).reason_digest, self.review(old, second).reason_digest)

    def test_code_that_is_not_utf_8_is_data_only_where_the_repo_itself_said_so_before(self):
        name, before, after = "tests/a.min.js", b"a('caf\xe9')\n", b"b('caf\xe8')\n"
        info = self.main / ".git" / "info" / "attributes"
        info.parent.mkdir(exist_ok=True)
        elsewhere = self.tmp / "attributes"
        elsewhere.write_bytes(b"*.js -diff\n")
        theirs = self.tmp / "gitconfig"
        theirs.write_bytes(f"[core]\n\tattributesFile = {elsewhere.as_posix()}\n".encode())

        def refused(old, new):
            for reader in (Git, BackgroundGit):
                with self.assertRaisesRegex(GitError, "a.min.js.*UTF-8"):
                    self.review(old, new, reader=reader)
        old, new = self.changed({name: before}, {name: after, ".gitattributes": "*.js -diff\n"})
        with self.subTest("the task says so"):
            refused(old, new)
        old, new = self.changed({".gitattributes": "*.css -diff\n*.js text\n", name: before}, {name: after})
        with self.subTest("this clone says so"):
            info.write_bytes(b"*.js -diff\n")
            refused(old, new)
            info.unlink()
        with self.subTest("whoever runs it says so"):
            with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(theirs)}):
                refused(old, new)
        with self.subTest("the repo said so, and the task takes it back"):
            old, new = self.changed({"tests/.gitattributes": "*.js -diff\n", name: before},
                                    {"tests/.gitattributes": None, name: after})
            for reader in (Git, BackgroundGit):
                self.assertNotIn(name, self.review(old, new, "web", reader).record)

    def test_a_lost_test_counts_in_readable_code_the_repo_told_git_not_to_show(self):
        old, new = self.changed({".gitattributes": "*.py -diff\n", "test_lib.py": TESTS}, {"test_lib.py": DROP_THREE})
        self.assertEqual(self.review(old, new).tests.lost(), [("test_lib.py", "test_three")])

    def test_a_risky_file_is_found_however_its_name_and_the_settings_compose_their_characters(self):
        composed = "caf\u00e9.sh"
        # As git init sets it on macOS
        git(self.main, "config", "core.precomposeUnicode", "true")
        for spelled in ("NFC", "NFD"):
            name = unicodedata.normalize(spelled, composed)
            old = self.commit_tree({name: "a\n"})
            new = self.commit_tree({name: "b\n"}, old)
            for given in ("NFC", "NFD"):
                said = unicodedata.normalize(given, composed)
                for path in (said, f":(glob)**/{said}"):
                    with self.subTest("riskPath", spelled=spelled, given=given, path=path):
                        git(self.main, "-c", "core.precomposeUnicode=false", "config", "plyline.riskPath", path)
                        self.assertEqual(list(self.review(old, new).record), [name])
                git(self.main, "config", "plyline.riskPath", "nothing")
                with self.subTest("check", spelled=spelled, given=given):
                    self.assertEqual(list(self.review(old, new, checks=[f"sh {said}"]).record), [name])

    def test_a_risky_path_leaves_out_the_names_it_says_to_and_no_others(self):
        # Hangul and kana with a mark compose too, not only accented letters
        for word in ("caf\u00e9", "\u30ac\u30a4\u30c9"):
            composed, apart = f"docs/{word}.md", unicodedata.normalize("NFD", f"docs/{word}.md")
            names = [composed, apart, "docs/plain.md"]
            old = self.commit_tree(dict.fromkeys(names, "a\n"))
            new = self.commit_tree(dict.fromkeys(names, "b\n"), old)
            for given, out in ((composed, {composed}), (apart, {composed, apart})):
                left = set(names) - out
                for magic in (":!", ":^", ":/!", ":!/", ":^/:", ":(exclude)", ":(top,exclude)", ":(exclude,glob)",
                              ":(literal,exclude)"):
                    for others in (["docs"], [], ["docs", ":!nothing"]):
                        for folder in (".", "web"):
                            with self.subTest(given=ascii(given), magic=magic, others=others, folder=folder):
                                found = changes.changed_files(Git(self.main / folder), old, new,
                                                              [*others, f"{magic}{given}"])
                                self.assertEqual(set(found), left)
            with self.subTest("a name that only looks as if it left something out", word=ascii(word)):
                self.assertEqual(changes.changed_files(Git(self.main), old, new, [f":(top)!{composed}"]), {})

    def test_a_reason_for_a_binary_file_named_with_combining_characters_covers_its_content(self):
        git(self.main, "config", "core.precomposeUnicode", "true")
        git(self.main, "config", "plyline.riskPath", "*.png")
        name = "cafe\u0301.png"
        old = self.commit_tree({name: "\0a"})
        first, second = self.commit_tree({name: "\0b"}, old), self.commit_tree({name: "\0c"}, old)
        self.assertNotEqual(self.review(old, first).reason_digest, self.review(old, second).reason_digest)

    def test_an_emptied_test_counts_in_a_file_named_with_combining_characters(self):
        git(self.main, "config", "core.precomposeUnicode", "true")
        name = "test_cafe\u0301.py"
        old = self.commit_tree({name: TESTS})
        new = self.commit_tree({name: TESTS.replace("self.assertEqual(1, 1)", "pass", 1)}, old)
        self.assertEqual(self.review(old, new).tests.hollow, [(name, "test_one (empty)")])

    def test_only_a_nul_in_the_first_8000_bytes_makes_a_file_binary(self):
        # 2 bytes each, so the NUL is past the first 8000 bytes but within the first 8000 characters
        for text, lost in (("\u00e9" * 4500, 1), ("a" * 4500, 0)):
            with self.subTest(text[:1]):
                old, new = self.changed({"tests/data.txt": f"{text}\0\nb\n", ".gitattributes": "*.txt -diff\n"},
                                        {"tests/data.txt": f"{text}\0\n"})
                self.assertEqual(len(self.review(old, new).record), lost)

    def test_data_among_the_tests_is_never_read_whole(self):
        size = 8_000_000
        names = ["tests/there.bin", "tests/video.ts", ".github/a.bin"]
        old, new = self.changed({name: b"\0\xff" + os.urandom(size) for name in names},
                                {**{name: b"\0\xff" + os.urandom(size) for name in [*names, "tests/new.bin"]},
                                 "tests/new.txt": "text\n" * (size // 5)})
        tracemalloc.start()
        try:
            found = self.review(old, new)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(list(found.record), [".github/a.bin"])
        self.assertLess(peak, size // 4)

    def test_a_test_file_too_large_to_compare_needs_a_person_unless_it_is_data(self):
        padding = "# more\n" * 200
        with mock.patch.object(changes, "TOO_LARGE", 1000):
            for name, before, after in (("test_lib.py", TESTS, DROP_THREE + padding),
                                        ("test_lib.py", TESTS + padding, DROP_THREE + padding),
                                        ("test_lib.py", TESTS + padding, None),
                                        ("test_new.py", None, TESTS + padding),
                                        ("test_nul.py", TESTS, f"# \0\n{padding}")):
                with self.subTest(name, before=len(before or ""), after=len(after or "")):
                    old, new = self.changed({name: before or "", "n": f"{name}{before}"}, {name: after})
                    if before is None:
                        old = commit_bytes(self.main, {name: None}, "without it")
                        new = commit_bytes(self.main, {name: after}, "with it")
                    found = self.review(old, new)
                    self.assertTrue(found.approval_digest)
                    self.assertEqual([path for path, _ in found.tests.markers], [name])
                    self.assertRegex(risk.test_diff(Git(self.main), old, new), f"Binary files .*{name}.* differ")
                    other = commit_bytes(self.main, {name: f"{after or ''}{padding}"}, "more")
                    self.assertNotEqual(self.review(old, other).approval_digest, found.approval_digest)
            video = b"G\0\xff" + os.urandom(2000)
            for name, before, after, lost in (("tests/a.ts", video, b"\0\xff" + video, 0),
                                              ("tests/a.txt", "a\nb\n", padding, 1), ("tests/b.txt", padding, "a\n", 0),
                                              ("tests/c.txt", padding, f"{padding}a\n", 0)):
                with self.subTest(name):
                    old, new = self.changed({name: before}, {name: after})
                    found = self.review(old, new)
                    self.assertEqual((len(found.record), found.approval_digest), (lost, None))

    def test_data_loses_no_lines_when_it_becomes_text(self):
        pointer = "version https://git-lfs.github.com/spec/v1\noid sha256:0\nsize 9\n"
        image = b"\x89PNG\r\n\0\n\xff\n"
        old, new = self.changed({"tests/a.png": image, "tests/b.png": image, "tests/c": image, "tests/d.txt": "a\nb\n"},
                                {"tests/a.png": pointer, "tests/b.png": "", "tests/c": None, "tests/c/d": "a folder\n",
                                 "tests/d.txt": "\0\n"})
        self.assertEqual(list(self.review(old, new).record), ["tests/d.txt"])

    def test_tests_are_found_whatever_characters_and_however_many_files_hold_them(self):
        names = ["tests/a b.py", "tests/\u7e3d\u548c.py", "tests/quote\".py", "tests/back\\slash.py",
                 "tests/b[*\\?.py", "tests/tab\t.py", "tests/cr\r.py", "tests/lf\n.py", "tests/[a].py",
                 "tests/*.py", "tests/x.py/y.py"]
        # These sort between z.py and z.py/y.py and take more than one command, so the two aren't looked at together
        names += [f"tests/z.py-{'long' * 30}{number}.py" for number in range(300)]
        test = "def test_one():\n    assert f()\n"
        old = self.commit_tree({**dict.fromkeys(names, test), "tests/z.py": test})
        new = self.commit_tree({"tests/x.py": test, "tests/z.py/y.py": test}, old)
        found = self.review(old, new).tests
        self.assertEqual(sorted(found.removed), sorted((name, "test_one") for name in [*names, "tests/z.py"]))
        self.assertEqual(risk.hits(Git(self.main), old, new, []), dict.fromkeys([*names, "tests/z.py"], 2))
        self.assertEqual(found.added, [("tests/x.py", "test_one"), ("tests/z.py/y.py", "test_one")])

    def test_a_review_writes_nothing_to_the_repo_whatever_git_variables_it_inherits(self):
        name = "tests/a.min.js"
        old, new = self.changed({".gitattributes": "*.js -diff\n", name: b"a('caf\xe9')\n", "test_lib.py": TESTS},
                                {name: b"b('caf\xe8')\n", "test_lib.py": DROP_THREE})
        plain = self.review(old, new)
        self.assertEqual(sorted(plain.record), ["test_lib.py"])
        shown = self.changed({".gitattributes": "*.js text\n", name: b"a('caf\xe9')\n"}, {name: b"b('caf\xe8')\n"})
        folder = self.main / ".git"
        (folder / "info").mkdir(exist_ok=True)
        (folder / "info" / "attributes").write_bytes(b"*.js -diff\n")
        # A folder of the repo's own that git writes to when it starts a repo or an index there
        kept = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
        elsewhere = self.tmp / "attributes"
        elsewhere.write_bytes(b"* -diff\n")
        variables = {
            "GIT_DIR": folder, "GIT_COMMON_DIR": folder, "GIT_WORK_TREE": self.main, "GIT_INDEX_FILE": folder / "index",
            "GIT_OBJECT_DIRECTORY": folder / "objects", "GIT_ALTERNATE_OBJECT_DIRECTORIES": folder / "objects",
            "GIT_CONFIG": folder / "config", "GIT_CONFIG_PARAMETERS": f"'core.attributesfile={elsewhere.as_posix()}'",
            "GIT_IMPLICIT_WORK_TREE": "1", "GIT_GRAFT_FILE": folder / "grafts", "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_REPLACE_REF_BASE": "refs/replace/", "GIT_PREFIX": "web/", "GIT_SHALLOW_FILE": folder / "shallow"}
        counted = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "core.attributesFile",
                   "GIT_CONFIG_VALUE_0": elsewhere.as_posix(), "GIT_CONFIG_KEY_1": "core.splitIndex",
                   "GIT_CONFIG_VALUE_1": "true"}
        listed = set(git(self.main, "rev-parse", "--local-env-vars").split())
        # An older git lists one that it only sets for a git it starts itself, and that most commands refuse
        self.assertLessEqual(listed - {"GIT_INTERNAL_SUPER_PREFIX"}, set(variables) | set(counted))
        cases = {name: {name: str(value)} for name, value in variables.items()}
        cases["GIT_CONFIG_COUNT"] = counted
        cases["GIT_ATTR_SOURCE"] = {"GIT_ATTR_SOURCE": old}
        cases["all of them"] = {**counted, **{name: str(value) for name, value in variables.items()}}
        for case, env in cases.items():
            for reader in (Git, BackgroundGit):
                with self.subTest(case, reader=reader.__name__):
                    with mock.patch.dict(os.environ, env):
                        found = self.review(old, new, reader=reader)
                        with self.assertRaisesRegex(GitError, "a.min.js.*UTF-8"):
                            self.review(*shown, reader=reader)
                    self.assertEqual({path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}, kept)
                    self.assertEqual(found, plain)

    def test_a_review_from_a_subfolder_finds_a_repo_that_variables_name_from_there(self):
        old, new = self.changed({"test_lib.py": TESTS, "n": "n"}, {"test_lib.py": DROP_THREE})
        plain = self.review(old, new)
        # Relative names count from the folder a process runs in, which is the reader's
        with mock.patch.dict(os.environ, {"GIT_DIR": "../.git", "GIT_WORK_TREE": ".."}):
            for reader in (Git, BackgroundGit):
                with self.subTest(reader=reader.__name__):
                    self.assertEqual(self.review(old, new, "web", reader), plain)

    def test_a_review_takes_no_more_git_commands_for_more_files(self):
        kinds = {
            "image": ("tests/{}.png", b"\x89PNG\0{}\n", b"\x89PNG\0{}\n\n"),
            "risky image": (".github/{}.png", b"\x89PNG\0{}\n", b"\x89PNG\0{}\n\n"),
            "risky image that goes": (".github/{}.png", b"\x89PNG\0{}\n", None),
            "video named as code": ("tests/{}.ts", b"G\0\xff{}\n", b"G\0\xff{}\n\n"),
            "hidden code": ("tests/{}.min.js", b"a('caf\xe9{}')\n", b"b('caf\xe8{}')\n"),
            "text": ("tests/{}.txt", b"a\nb{}\n", b"a\n"),
            "hidden text": ("tests/{}.snap", b"a\nb{}\n", b"a\n"),
            "risky text": (".github/{}.yml", b"a\nb{}\n", b"a\n")}
        hide = {".gitattributes": "*.min.js -diff\n*.snap -diff\n"}
        for kind, (name, before, after) in kinds.items():
            counts = []
            for many in (3, 12):
                def files(content, many=many, name=name):
                    return {name.format(i): content and content.replace(b"{}", b"%d" % i) for i in range(many)}
                old, new = self.changed({**hide, "n": f"{kind}{many}", **files(before)}, files(after))
                with mock.patch.object(subprocess, "Popen", wraps=subprocess.Popen) as started:
                    self.review(old, new)
                counts.append(started.call_count)
            with self.subTest(kind):
                self.assertEqual(counts[0], counts[1])

    def test_a_file_git_compares_is_not_too_large_for_another_with_the_same_content(self):
        before, after = TESTS + "# more\n" * 200, DROP_THREE + "# more\n" * 200
        old, new = self.changed({".gitattributes": "test_a.py diff\n", "test_a.py": before, "test_b.py": before},
                                {"test_a.py": after, "test_b.py": after})
        with mock.patch.object(changes, "TOO_LARGE", 1000):
            self.assertEqual([path for path, _ in self.review(old, new).tests.markers], ["test_b.py"])

    def test_a_digest_covers_a_file_that_becomes_a_folder_or_a_link(self):
        # Paths under which the files in such a folder don't count for themselves
        git(self.main, "config", "plyline.riskPath", "*.cfg")
        for name, before in (("a.cfg", "a\n"), ("b.cfg", "\0a"), ("test_a.txt", "a\n")):
            old = self.commit_tree({name: before})
            digests = {self.review(old, self.commit_tree(files, old)).reason_digest
                       for files in ({}, {f"{name}/x": "1\n"}, {f"{name}/x": "2\n"}, {name: "2\n"})}
            with self.subTest(name):
                self.assertEqual(len(digests), 4)

    def test_code_the_repo_hides_is_found_as_git_finds_it(self):
        name = "tests/a.min.js"
        old, new = self.changed({".gitattributes": "*.MIN.JS -diff\n", name: b"a('caf\xe9')\n"},
                                {name: b"b('caf\xe8')\n"})
        git(self.main, "config", "core.ignoreCase", "true")
        self.assertEqual(self.review(old, new).record, {})
        git(self.main, "config", "core.ignoreCase", "false")
        with self.assertRaisesRegex(GitError, "a.min.js.*UTF-8"):
            self.review(old, new)
        git(self.main, "config", "core.ignoreCase", "true")
        objects = self.main / ".git" / "objects"
        elsewhere = objects.rename(self.tmp / "objects")
        objects.mkdir()
        with mock.patch.dict(os.environ, {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(elsewhere)}):
            self.assertEqual(self.review(old, new).record, {})

    def test_lines_that_look_like_a_diff_hide_nothing_after_them(self):
        lines = "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-- a/x\n++ b/x\n"
        names = ("before.txt", "test_lib.py", "tests/z.txt")
        # Removed and added, ahead of what counts in the same hunk and in a later one
        old, new = self.changed(
            {**dict.fromkeys(names, "same\n"), "test_lib.py": f'"""\n{lines}"""\n{TESTS}'},
            {"test_lib.py": f'"""\n+{lines}{lines}"""\n' + DROP_THREE.replace(
                "    def test_two", "    @unittest.skip('later')\n    def test_two")})
        found = self.review(old, new)
        self.assertEqual(found.tests.lost(), [("test_lib.py", "test_three")])
        self.assertEqual(found.tests.markers, [("test_lib.py", "@unittest.skip('later')")])
        old, new = self.changed({"test_lib.py": f"{lines}{TESTS}", "tests/z.txt": f"{lines}a\n"},
                                {"test_lib.py": f"{lines}{lines}", "tests/z.txt": "b\n"})
        found = self.review(old, new)
        self.assertEqual([name for _, name in found.tests.lost()], ["test_one", "test_two", "test_three"])
        self.assertEqual(found.record["tests/z.txt"], "tests/z.txt (test lines removed: 7)")
        self.assertEqual(sorted(found.record), ["test_lib.py", "tests/z.txt"])
        other = commit_bytes(self.main, {"test_lib.py": f"{lines}{lines}# more\n"}, "more after them")
        self.assertNotEqual(self.review(old, other).approval_digest, found.approval_digest)

    def test_a_digest_covers_the_folder_that_replaces_a_file_whatever_its_name_holds(self):
        for name in ("test_a\\b.txt", "test_a\\[b]*?.txt", "test_a b.txt"):
            old = self.commit_tree({name: "a\n", "test_axb.txt": "a\n"})
            digests = {self.review(old, self.commit_tree({f"{name}/x/y": text, "test_axb.txt": "a\n"}, old)).reason_digest
                       for text in ("1\n", "2\n")}
            with self.subTest(name):
                self.assertEqual(len(digests), 2)
                self.assertNotIn(None, digests)

    def test_code_the_repo_hides_is_found_in_a_clone_that_leaves_objects_out(self):
        name = "tests/deep/a.min.js"
        old, new = self.changed(
            {".gitattributes": "*.min.js binary\n", "tests/.gitattributes": "*.txt text\n", name: b"a('caf\xe9')\n"},
            {".gitattributes": "*.min.js binary\n*.png binary\n", "tests/.gitattributes": None, name: b"b('caf\xe8')\n"})
        plain = self.review(old, new)
        self.assertNotIn(name, plain.record)
        git(self.main, "config", "uploadpack.allowFilter", "true")
        git(self.main, "config", "uploadpack.allowAnySHA1InWant", "true")
        for left_out in ("blob:none", "tree:0"):
            for reader in (Git, BackgroundGit):
                with self.subTest(left_out, reader=reader.__name__):
                    clone = self.tmp / f"{left_out[:4]}-{reader.__name__}"
                    git(self.tmp, "clone", "-q", f"--filter={left_out}", self.main.as_uri(), str(clone))
                    there = reader(clone)
                    self.assertEqual(risk.review(there, old, new, settings.load(there).risk_paths, ()), plain)

    def test_a_review_needs_no_temporary_file_unless_it_reads_attributes(self):
        image, script = "tests/a.png", "tests/a.min.js"
        old, new = self.changed({image: b"\0a", ".github/a.png": b"\0a"}, {image: b"\0b", ".github/a.png": b"\0b"})
        plain = self.review(old, new)
        hidden = self.changed({".gitattributes": "*.js -diff\n", script: b"a('caf\xe9')\n"},
                              {script: b"b('caf\xe8')\n"})
        with mock.patch.object(tempfile, "tempdir", str(self.tmp / "no such folder")):
            self.assertEqual(self.review(old, new), plain)
            with self.assertRaisesRegex(GitError, "temporary folder"):
                self.review(*hidden)

    def test_what_a_person_reads_has_one_line_for_each_picture(self):
        for name, start in (("a.png", PNG), ("A.PNG", PNG), ("a.jpg", b"\xff\xd8\xff\xe0"),
                            ("a.Jpeg", b"\xff\xd8\xff\xe1"), ("a.gif", b"GIF87a"), ("b.gif", b"GIF89a"), ("a.webp", b"RIFF\n\0\0\0WEBP")):
            name = f"tests/{name}"
            before, after = start + b"\0before\n" * 9, start + b"\0after\n" * 9
            kept = self.changed({name: before, "n": name}, {name: after})
            ids = [f"{len(text)} bytes ({git(self.main, 'rev-parse', f'{commit}:{name}')[:7]})"
                   for text, commit in zip((before, after), kept)]
            removed = commit_bytes(self.main, {name: None}, "remove it")
            for (old, new), sides in ((kept, ids), ((kept[1], removed), [ids[1], "no file"]),
                                      ((removed, kept[0]), ["no file", ids[0]])):
                for reader in (Git, BackgroundGit):
                    with self.subTest(name, sides=sides, reader=reader.__name__):
                        self.assertEqual(risk.test_diff(reader(self.main / "web"), old, new),
                                         f"Binary file {name}: {sides[0]} before, {sides[1]} after\n")

    def commit_modes(self, files, parent="HEAD"):
        """A commit of files given as (mode, content), or a submodule's commit as its content"""
        git(self.main, "read-tree", "--empty")
        for name, (mode, content) in files.items():
            if mode != "160000":
                content = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.main, input=content,
                                         capture_output=True, check=True).stdout.decode().strip()
            git(self.main, "update-index", "--add", "--cacheinfo", f"{mode},{content},{name}")
        return git(self.main, "commit-tree", git(self.main, "write-tree"), "-m", "files", "-p", parent)

    def test_what_a_person_reads_shows_whole_all_that_is_not_a_picture_before_and_after(self):
        name, script = "tests/a.png", b"#!/bin/sh\n# \0\nexit 0\n"
        picture, other = PNG + b"\0before\n", PNG + b"\0after\n"
        for case, before, after, lines in (
                ("a new shell script", None, {"tests/run.sh": ("100644", script)}, ["+# \0", "+exit 0"]),
                ("new code that is not UTF-8", None, {"tests/setup.js": ("100644", b"// \0\xff\nprocess.exit(0)\n")},
                 ["+process.exit(0)"]),
                ("code in UTF-16", {"tests/a.cs": ("100644", "x\n[Test]\ny\n".encode("utf-16"))},
                 {"tests/a.cs": ("100644", "x\ny\n".encode("utf-16"))}, ["-\0" + "\0".join("[Test]") + "\0"]),
                ("a picture's start in code", None, {"tests/a.js": ("100644", b"GIF89a=1;//\0\nprocess.exit(0)\n")},
                 ["+process.exit(0)"]),
                ("a script that says it is a picture", None, {name: ("100644", script)}, ["+exit 0"]),
                ("another kind of picture", None, {name: ("100644", b"GIF89a\0\nexit 0\n")}, ["+exit 0"]),
                ("a picture that becomes a script", {name: ("100644", picture)}, {name: ("100644", script)}, ["+exit 0"]),
                ("a script that becomes a picture", {name: ("100644", script)}, {name: ("100644", picture)}, ["-exit 0"]),
                ("a picture that can run", {name: ("100644", picture)}, {name: ("100755", other)},
                 ["old mode 100644", "new mode 100755", "+\0after"]),
                ("a new picture that can run", None, {name: ("100755", picture)}, ["new file mode 100755", "+\0before"]),
                ("a picture that could run", {name: ("100755", picture)}, {name: ("100644", other)},
                 ["old mode 100755", "-\0before"]),
                ("a sound that says it is a picture", None, {"tests/a.webp": ("100644", b"RIFF\1\1\1\1WAVE\0\na\n")}, ["+a"]),
                ("only the mode", {name: ("100644", picture)}, {name: ("100755", picture)}, ["new mode 100755"]),
                ("a link", {name: ("100644", picture)}, {name: ("120000", b"../lib.py")},
                 ["new file mode 120000", "+../lib.py"]),
                ("a submodule", {name: ("100644", picture)}, {name: ("160000", "1" * 40)},
                 ["new file mode 160000", f"+Subproject commit {'1' * 40}"]),
                ("a font", {"tests/a.woff": ("100644", b"wOFF\0\na\n")}, {"tests/a.woff": ("100644", b"wOFF\0\nb\n")},
                 ["-a", "+b"]),
                ("a video named as code", {"tests/a.ts": ("100644", b"G\0\xff\na\n")},
                 {"tests/a.ts": ("100644", b"G\0\xff\nb\n")}, ["-a", "+b"])):
            old = self.commit_modes(before or {})
            new = self.commit_modes(after, old)
            shown = risk.test_diff(Git(self.main), old, new)
            with self.subTest(case):
                for line in lines:
                    self.assertIn(f"\n{line}\n", shown)
                self.assertNotIn("Binary file", shown)

    def test_a_hidden_test_file_that_becomes_a_link_with_the_same_content_needs_a_reason(self):
        for name in ("tests/a.txt", "test_a.py"):
            hide = {".gitattributes": ("100644", f"{name} -diff\n".encode())}
            (self.main / ".gitattributes").write_bytes(hide[".gitattributes"][1])
            old = self.commit_modes({**hide, name: ("100644", b"other.py")})
            new = self.commit_modes({**hide, name: ("120000", b"other.py")}, old)
            with self.subTest(name):
                self.assertEqual(self.review(old, new).record, {name: f"{name} (test lines removed: 1)"})

    def test_what_a_person_reads_is_what_git_shows_of_files_that_are_not_data(self):
        names = ["test_a\\b.py", "test_axb.py", "tests/a b.txt", "tests/caf\u00e9.txt", "tests/cafe\u0301.txt", "tests/lf\n.txt",
                 "tests/x.py"]
        old = self.commit_tree({**dict.fromkeys(names, "a\r\nb\rdiff --git a/x b/x\n"), "tests/n": "\0"})
        new = self.commit_tree({**dict.fromkeys(names[:-1], "a\r\nc\n"), "tests/x.py/y": "c", "tests/n": "\0"}, old)
        there = Git(self.main)
        self.assertEqual(risk.test_diff(there, old, new), changes.show_diff(there, old, new, risk.TEST_FILES, "--text"))
        with mock.patch.object(changes, "MOST_NAMES", 1):
            self.assertEqual(risk.test_diff(there, old, new),
                             changes.show_diff(there, old, new, risk.TEST_FILES, "--text"))

    def test_a_picture_adds_only_its_own_line_whatever_its_name(self):
        for name, shown_as in (("tests/a\n+x\u202e.png", ascii("tests/a\n+x\u202e.png")), ("+ok/tests/a.png",) * 2,
                               ("tests/caf\u00e9.png",) * 2):
            old = self.commit_tree({name: PNG + b"\0a"})
            new = self.commit_tree({name: PNG + b"\0b"}, old)
            with self.subTest(ascii(name)):
                shown = risk.test_diff(Git(self.main), old, new)
                self.assertEqual(shown.count("\n"), 1)
                self.assertTrue(shown.startswith(f"Binary file {shown_as}: "), shown)
