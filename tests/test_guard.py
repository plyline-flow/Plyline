"""Tests for guard.py running check commands directly without a shell"""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from plyline import guard  # noqa: E402

GUARD = ROOT / "src" / "plyline" / "guard.py"


class GuardParseTest(unittest.TestCase):
    def test_posix_splits_quoted_arguments(self):
        self.assertEqual(
            guard._parse('"/usr/bin/python3" -m pytest -k "a b"', windows=False),
            ["/usr/bin/python3", "-m", "pytest", "-k", "a b"],
        )

    def test_windows_preserves_backslashes_and_unquotes(self):
        with mock.patch.object(guard.shutil, "which", return_value=None):
            self.assertEqual(
                guard._parse(r'"C:\Program Files\Python\python.exe" "scripts\check.py" --flag', windows=True),
                [r"C:\Program Files\Python\python.exe", r"scripts\check.py", "--flag"],
            )

    def test_windows_handles_embedded_quotes_and_apostrophes(self):
        with mock.patch.object(guard.shutil, "which", return_value=None):
            self.assertEqual(
                guard._parse(r'''C:\Users\O'Brien\python.exe --arg="foo bar" -c "print(\"ok\")" ""''', windows=True),
                [r"C:\Users\O'Brien\python.exe", "--arg=foo bar", "-c", 'print("ok")', ""],
            )

    def test_windows_resolves_executable_via_which(self):
        with mock.patch.object(guard.shutil, "which", return_value=r"C:\nodejs\npm.cmd") as which:
            self.assertEqual(
                guard._parse("npm test", windows=True),
                [r"C:\nodejs\npm.cmd", "test"],
            )
            which.assert_called_once_with("npm")

    def test_empty_command_raises(self):
        for windows in (False, True):
            for command in ("", "   "):
                with self.subTest(windows=windows, command=command):
                    with self.assertRaises(ValueError):
                        guard._parse(command, windows=windows)

    def test_unmatched_quote_raises(self):
        for windows in (False, True):
            with self.subTest(windows=windows):
                with self.assertRaises(ValueError):
                    guard._parse('python "unclosed', windows=windows)


class GuardRunTest(unittest.TestCase):
    def run_guard(self, command):
        process = subprocess.Popen(
            [sys.executable, "-I", str(GUARD), command],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            stdout = process.stdout.read()
            stderr = process.stderr.read()
            process.wait(timeout=10)
        finally:
            process.stdin.close()
            process.stdout.close()
            process.stderr.close()
        return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)

    def test_runs_command_and_propagates_exit_code(self):
        result = self.run_guard(f'"{sys.executable}" -c "import sys; print(sys.argv[1]); sys.exit(3)" "hello world"')
        self.assertEqual(result.returncode, 3)
        self.assertEqual(result.stdout.strip(), "hello world")

    def test_does_not_interpret_shell_metacharacters(self):
        result = self.run_guard(
            f'"{sys.executable}" -c "import sys; print(sys.argv[1:])" a && echo injected'
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "['a', '&&', 'echo', 'injected']")

    def test_invalid_quoting_exits_with_error(self):
        result = self.run_guard('python "unclosed')
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid check command", result.stderr)

    def test_missing_executable_exits_127(self):
        result = self.run_guard("plyline-nonexistent-command-xyz")
        self.assertEqual(result.returncode, 127)
        self.assertIn("check command not found", result.stderr)


if __name__ == "__main__":
    unittest.main()
