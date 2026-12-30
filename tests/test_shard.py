"""shard.py: CI runs the tests in shares, and each test has to run in exactly one of them"""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SHARD = Path(__file__).resolve().parent / "shard.py"
SUITES = {
    "test_alpha.py": "import unittest\n\n\nclass AlphaTest(unittest.TestCase):\n"
                     "    def test_one(self):\n        pass\n\n"
                     "    def test_two(self):\n        pass\n\n"
                     "    def test_three(self):\n        pass\n",
    "test_beta.py": "import unittest\n\n\nclass BetaTest(unittest.TestCase):\n"
                    "    def test_four(self):\n        pass\n\n"
                    "    def test_five(self):\n        pass\n",
}
ALL = {"test_alpha.AlphaTest.test_one", "test_alpha.AlphaTest.test_two", "test_alpha.AlphaTest.test_three",
       "test_beta.BetaTest.test_four", "test_beta.BetaTest.test_five"}

# The way tests/ runs a class once more in one repo: SELF, and the tests inherited
ONE_REPO = """import unittest


class Case(unittest.TestCase):
    SELF = False

    def test_shared(self):
        pass


class AgainInOneRepoTest(Case):
    SELF = True

    def test_own(self):
        pass


class Unused:
    def test_only_here(self):
        pass


class OnlyInOneRepoTest(Unused, unittest.TestCase):
    SELF = True


class WaitInOneRepoTest(Case):
    SELF = True
"""


class ShardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        for name, text in SUITES.items():
            (self.directory / name).write_text(text)

    def shard(self, *args):
        return subprocess.run([sys.executable, str(SHARD), *args, str(self.directory)],
                              capture_output=True, text=True)

    def ran(self, number, count, *options):
        result = self.shard(*options, str(number), str(count))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        listed = re.findall(r"^  ([\w.]+)$", result.stdout, re.MULTILINE)
        self.assertIn(f"Ran {len(listed)} test", result.stderr)
        return set(listed)

    def test_the_shares_together_run_every_test_exactly_once(self):
        for count in (1, 2, 3, 5, 7):
            shares = [self.ran(number, count) for number in range(1, count + 1)]
            self.assertEqual(set().union(*shares), ALL, f"{count} shares")
            self.assertEqual(sum(len(share) for share in shares), len(ALL), f"{count} shares")

    def test_a_share_says_how_many_of_the_tests_it_runs(self):
        result = self.shard("1", "2")
        self.assertIn("share 1 of 2: 3 of 5 tests", result.stdout)

    def test_no_repeats_leaves_out_only_what_also_runs_with_a_remote(self):
        (self.directory / "test_modes.py").write_text(ONE_REPO)
        repeated = {"test_modes.AgainInOneRepoTest.test_shared"}
        kept = {"test_modes.Case.test_shared", "test_modes.AgainInOneRepoTest.test_own",
                "test_modes.OnlyInOneRepoTest.test_only_here", "test_modes.WaitInOneRepoTest.test_shared"}
        self.assertEqual(self.ran(1, 1), ALL | kept | repeated)
        shares = [self.ran(number, 2, "--no-repeats") for number in (1, 2)]
        self.assertEqual(set().union(*shares), ALL | kept)
        self.assertEqual(sum(len(share) for share in shares), len(ALL | kept))

    def test_a_failing_test_fails_its_share(self):
        (self.directory / "test_gamma.py").write_text(
            "import unittest\n\n\nclass GammaTest(unittest.TestCase):\n"
            "    def test_six(self):\n        self.fail('broken')\n")
        failed = [number for number in (1, 2) if self.shard(str(number), "2").returncode != 0]
        self.assertEqual(len(failed), 1)

    def test_a_share_that_doesnt_exist_is_refused(self):
        for args in (("0", "2"), ("3", "2"), ("x", "2"), ("1",)):
            result = self.shard(*args)
            self.assertNotEqual(result.returncode, 0, args)
            self.assertNotIn("Ran ", result.stderr, args)


if __name__ == "__main__":
    unittest.main()
