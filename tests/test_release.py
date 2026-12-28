"""The decisions release/candidate.py and release/smoke.py make, without building, installing or the network"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from support import PYTHON, ROOT

# The release scripts live outside the package and outside tests/, so they aren't on the path on their own
sys.path.insert(0, str(ROOT / "release"))
sys.path.insert(0, str(ROOT))
import checks
import setup

TAGS = ["v0.1.0", "v0.4.0", "v0.5.0"]
RULES = "## Plyline\n\nOne merge at a time.\n"


class VersionTest(unittest.TestCase):
    def test_version_is_read_from_the_package_init(self):
        self.assertEqual(checks.version_in('"""Plyline"""\nVERSION = "0.6.0"\n'), "0.6.0")

    def test_init_without_a_version_line_is_an_error(self):
        with self.assertRaises(ValueError):
            checks.version_in("NAME = 'plyline'\n")

    def test_newest_tag_compares_numbers_and_ignores_tags_that_are_no_release(self):
        self.assertEqual(checks.newest(["v0.9.0", "v0.10.0", "v0.2.0", "v1.0.0-rc1", "vnext", "0.11.0"]), "0.10.0")

    def test_newest_tag_puts_a_release_after_its_release_candidates(self):
        self.assertEqual(checks.newest(["v0.5.0", "v0.6.0rc2", "v0.6.0", "v0.6.0rc10"]), "0.6.0")
        self.assertEqual(checks.newest(["v0.5.0", "v0.6.0rc2", "v0.6.0rc10"]), "0.6.0rc10")

    def test_no_release_tag_means_no_newest(self):
        self.assertIsNone(checks.newest(["vnext"]))


class VersionProblemTest(unittest.TestCase):
    def test_a_higher_version_not_on_pypi_can_be_released(self):
        self.assertIsNone(checks.version_problem("0.6.0", TAGS, published=False))

    def test_a_higher_number_counts_as_a_number_not_as_text(self):
        self.assertIsNone(checks.version_problem("0.10.0", ["v0.9.0"], published=False))

    def test_the_first_release_needs_no_tag_before_it(self):
        self.assertIsNone(checks.version_problem("0.1.0", [], published=False))

    def test_a_dev_version_is_refused(self):
        self.assertIn("isn't X.Y.Z", checks.version_problem("0.6.0.dev1", TAGS, published=False))

    def test_a_version_of_another_form_is_refused(self):
        for version in ("0.6", "0.6.0-rc1", "0.6.0a1", "0.6.0rc", "v0.6.0", "0.6.0 "):
            with self.subTest(version=version):
                self.assertIn("isn't X.Y.Z", checks.version_problem(version, TAGS, published=False))

    def test_the_newest_tags_version_is_refused(self):
        self.assertIn("isn't above v0.5.0", checks.version_problem("0.5.0", TAGS, published=False))

    def test_a_version_below_the_newest_tag_is_refused(self):
        self.assertIn("isn't above v0.5.0", checks.version_problem("0.4.9", TAGS, published=False))

    def test_a_version_already_on_pypi_is_refused(self):
        self.assertIn("already on PyPI", checks.version_problem("0.6.0", TAGS, published=True))

    def test_a_release_candidate_above_the_newest_tag_can_be_released(self):
        self.assertIsNone(checks.version_problem("0.6.0rc1", TAGS, published=False))

    def test_a_release_candidate_counts_below_its_release(self):
        self.assertIn("isn't above v0.6.0", checks.version_problem("0.6.0rc2", TAGS + ["v0.6.0"], published=False))

    def test_a_release_follows_its_release_candidates(self):
        self.assertIsNone(checks.version_problem("0.6.0", TAGS + ["v0.6.0rc1", "v0.6.0rc2"], published=False))

    def test_the_next_release_candidate_counts_its_number(self):
        self.assertIsNone(checks.version_problem("0.6.0rc10", TAGS + ["v0.6.0rc9"], published=False))
        self.assertIn("isn't above v0.6.0rc2", checks.version_problem("0.6.0rc2", TAGS + ["v0.6.0rc2"], published=False))


class GitHubReleaseProblemTest(unittest.TestCase):
    def test_a_release_candidate_is_a_prerelease_and_a_release_is_not(self):
        self.assertIsNone(checks.github_release_problem("0.6.0rc1", prerelease=True))
        self.assertIsNone(checks.github_release_problem("0.6.0", prerelease=False))

    def test_a_release_candidate_shown_as_a_release_is_a_problem(self):
        self.assertIn("pre-release", checks.github_release_problem("0.6.0rc1", prerelease=False))

    def test_a_release_shown_as_a_prerelease_is_a_problem(self):
        self.assertIn("pre-release", checks.github_release_problem("0.6.0", prerelease=True))


class InstalledProblemsTest(unittest.TestCase):
    def test_the_right_version_and_the_rules_as_print_writes_them_pass(self):
        self.assertEqual(checks.installed_problems("0.6.0", RULES, "plyline 0.6.0\n", RULES + "\n"), [])

    def test_another_version_is_a_problem(self):
        problems = checks.installed_problems("0.6.0", RULES, "plyline 0.5.0\n", RULES + "\n")
        self.assertEqual(len(problems), 1)
        self.assertIn("plyline 0.5.0", problems[0])

    def test_rules_that_differ_from_rules_md_are_a_problem(self):
        problems = checks.installed_problems("0.6.0", RULES, "plyline 0.6.0\n", "## Plyline\n")
        self.assertEqual(len(problems), 1)
        self.assertIn("rules.md", problems[0])


class DashboardProblemsTest(unittest.TestCase):
    HINT = 'plyline dashboard needs Textual. Install it with: uv tool install "plyline[dashboard]"\n'

    def test_ending_with_8_and_how_to_install_it_passes(self):
        self.assertEqual(checks.dashboard_problems(8, self.HINT), [])

    def test_another_exit_code_is_a_problem(self):
        problems = checks.dashboard_problems(1, self.HINT)
        self.assertEqual(len(problems), 1)
        self.assertIn("exited with 1", problems[0])

    def test_8_for_another_reason_is_a_problem(self):
        # A wheel that depended on Textual would end with 8 too, for want of a terminal
        problems = checks.dashboard_problems(8, "plyline dashboard needs a terminal\n")
        self.assertEqual(len(problems), 1)
        self.assertIn("needs a terminal", problems[0])


class FailuresTest(unittest.TestCase):
    def test_failed_and_errored_tests_are_listed_from_unittest_output(self):
        output = ("..F.E\n======\nFAIL: test_a (test_wait.WaitTest.test_a)\n------\nTraceback\n"
                  "ERROR: test_b (test_risk.RiskTest.test_b)\n------\nRan 5 tests\n\nFAILED (failures=1, errors=1)\n")
        self.assertEqual(checks.failures(output),
                         ["FAIL: test_a (test_wait.WaitTest.test_a)", "ERROR: test_b (test_risk.RiskTest.test_b)"])


REPO = "https://github.com/plyline-flow/Plyline"
RAW = "https://raw.githubusercontent.com/plyline-flow/Plyline"


class PypiReadmeTest(unittest.TestCase):
    def test_an_image_points_at_the_file_as_the_release_tag_has_it(self):
        self.assertEqual(setup.pypi_readme('<img src="docs/logo-light.svg" width="300">', "0.6.0"),
                         f'<img src="{RAW}/v0.6.0/docs/logo-light.svg" width="300">')

    def test_a_srcset_is_rewritten_like_a_src(self):
        self.assertEqual(setup.pypi_readme('<source srcset="docs/logo-dark.svg">', "0.6.0"),
                         f'<source srcset="{RAW}/v0.6.0/docs/logo-dark.svg">')

    def test_a_link_to_a_doc_points_at_its_page_on_github_and_keeps_its_anchor(self):
        self.assertEqual(setup.pypi_readme("See [How it works](docs/how-it-works.md#limits).", "0.6.0"),
                         f"See [How it works]({REPO}/blob/v0.6.0/docs/how-it-works.md#limits).")

    def test_a_link_to_a_folder_points_at_the_folder_on_github(self):
        self.assertEqual(setup.pypi_readme("Use [`playground/`](playground/).", "0.6.0"),
                         f"Use [`playground/`]({REPO}/tree/v0.6.0/playground/).")

    def test_an_anchor_in_the_readme_points_at_the_readme_on_github(self):
        # PyPI gives headings no ids, so an anchor alone leads nowhere there
        self.assertEqual(setup.pypi_readme("See [Limits](#limits).", "0.6.0"),
                         f"See [Limits]({REPO}/blob/v0.6.0/README.md#limits).")

    def test_absolute_links_and_code_stay_as_they_are(self):
        text = ("[uv](https://docs.astral.sh/uv/) [mail](mailto:a@example.com)\n"
                "`uv tool install git+https://github.com/plyline-flow/Plyline@beta`\n")
        self.assertEqual(setup.pypi_readme(text, "0.6.0"), text)


class ReadmeProblemsTest(unittest.TestCase):
    FILES = {"README.md", "docs", "docs/logo-light.svg", "docs/commands.md", "playground"}

    def problems(self, text):
        return checks.readme_problems(text, "0.6.0", self.FILES)

    def test_links_pinned_to_the_release_tag_at_files_it_has_pass(self):
        text = (f'<img src="{RAW}/v0.6.0/docs/logo-light.svg"> [c]({REPO}/blob/v0.6.0/docs/commands.md#deliver)'
                f" [p]({REPO}/tree/v0.6.0/playground/) [r]({REPO}/blob/v0.6.0/README.md#limits)"
                f" [home]({REPO}) [uv](https://docs.astral.sh/uv/)")
        self.assertEqual(self.problems(text), [])

    def test_a_relative_link_is_a_problem(self):
        for text in ('<img src="docs/logo-light.svg">', "[c](docs/commands.md)", "[l](#limits)"):
            with self.subTest(text=text):
                problems = self.problems(text)
                self.assertEqual(len(problems), 1)
                self.assertIn("relative", problems[0])

    def test_a_link_to_a_file_the_release_lacks_is_a_problem(self):
        problems = self.problems(f"[c]({REPO}/blob/v0.6.0/docs/gone.md)")
        self.assertEqual(len(problems), 1)
        self.assertIn("docs/gone.md", problems[0])

    def test_a_link_to_another_ref_than_the_release_tag_is_a_problem(self):
        problems = self.problems(f'<img src="{RAW}/main/docs/logo-light.svg">')
        self.assertEqual(len(problems), 1)
        self.assertIn("v0.6.0", problems[0])


@unittest.skipIf(sys.platform == "win32", "the release job runs its script on Ubuntu; the bash a test reaches on Windows"
                                          " doesn't run it the same way")
class ReleaseNotesTest(unittest.TestCase):
    """What the release job passes to `gh release create`, by running its script with a stand-in for `gh`"""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="plyline-notes-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        (self.folder / "src" / "plyline").mkdir(parents=True)
        (self.folder / "src" / "plyline" / "__init__.py").write_text('VERSION = "0.6.0"\n')

    def release(self):
        workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        script = re.search(r"^ +run: \|\n((?: {10}.*\n|\n)+)", workflow.partition("Publish VERSION")[2], re.M)[1]
        # Functions come before programs on PATH, so the script needs no gh and no python3 command of its own
        prelude = ('gh() { if [ "$1 $2" = "release view" ]; then return 1; fi; echo "$*" > calls; }\n'
                   'python3() { "$PYTHON" "$@"; }\n')
        env = dict(os.environ, PYTHON=PYTHON, GITHUB_REF_TYPE="branch", GITHUB_REF_NAME="main", GITHUB_SHA="abc123")
        subprocess.run(["bash", "-c", prelude + textwrap.dedent(script)], cwd=self.folder, env=env, check=True)
        return (self.folder / "calls").read_text()

    def test_a_release_without_a_notes_file_gets_generated_notes(self):
        calls = self.release()
        self.assertIn("release create v0.6.0", calls)
        self.assertIn("--generate-notes", calls)
        self.assertNotIn("--notes-file", calls)

    def test_a_release_uses_the_notes_file_written_for_its_tag(self):
        (self.folder / "release" / "notes").mkdir(parents=True)
        (self.folder / "release" / "notes" / "v0.6.0.md").write_text("Moved to `plyline`.\n")
        (self.folder / "release" / "notes" / "v0.7.0.md").write_text("Not this one.\n")
        calls = self.release()
        self.assertIn("--notes-file release/notes/v0.6.0.md", calls)
        self.assertNotIn("--generate-notes", calls)

    def test_the_notes_of_0_6_0_in_the_repo_reach_the_release(self):
        shutil.copytree(ROOT / "release" / "notes", self.folder / "release" / "notes")
        self.assertIn("--notes-file release/notes/v0.6.0.md", self.release())


if __name__ == "__main__":
    unittest.main()
