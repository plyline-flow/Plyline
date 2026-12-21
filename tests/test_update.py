"""The notice list and start print when PyPI has a newer plyline, from a local server and a cache of the test's own"""
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from support import PlylineTest, git, plyline_command

FILE = [{"filename": "plyline.whl", "yanked": False}]


def releases(*versions, files=FILE):
    return json.dumps({"info": {"version": versions[-1]}, "releases": {v: files for v in versions}}).encode()


class PyPI(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests += 1
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(self.server.body)

    def log_message(self, *_):
        pass


class UpdateNoticeTest(PlylineTest):
    def setUp(self):
        super().setUp()
        self.version = self.plyline(self.main, "--version").out.split()[-1]
        self.newer = f"{int(self.version.split('.')[0]) + 1}.0.0"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), PyPI)
        self.server.requests, self.server.body = 0, releases(self.version, self.newer)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/pypi/plyline/json"
        self.cache = Path(tempfile.mkdtemp(prefix="plyline-cache-", dir=self.tmp))

    def run_plyline(self, *args, url=None):
        """Runs plyline against the local server and this test's cache, with stdout and stderr apart"""
        command, environ = plyline_command(*args)
        env = {**environ, "PLYLINE_UPDATE_URL": url or self.url, "XDG_CACHE_HOME": str(self.cache),
               "LOCALAPPDATA": str(self.cache)}
        return subprocess.run(command, cwd=self.main, capture_output=True, text=True, env=env, timeout=300)

    def notice(self, newer=None):
        return f"Plyline: {self.version} -> {newer or self.newer} available"

    def age_cache(self):
        """Makes what the cache holds a day and an hour old"""
        day_ago = time.time() - 25 * 3600
        for path in self.cache.rglob("*"):
            os.utime(path, (day_ago, day_ago))

    def empty_cache(self):
        for path in self.cache.rglob("*"):
            if path.is_file():
                path.unlink()

    def assertNoNotice(self, result):
        self.assertEqual(result.returncode, 0, result)
        self.assertNotIn("available", result.stdout + result.stderr, result)

    def test_list_tells_an_older_version_how_to_upgrade_without_touching_its_output(self):
        result = self.run_plyline("list")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout, "nothing in progress\n")
        self.assertIn(self.notice(), result.stderr)
        self.assertIn("uv tool upgrade plyline", result.stderr)
        self.assertIn("pipx upgrade plyline", result.stderr)
        self.assertIn("tell the person once", result.stderr)
        self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)

    def test_start_tells_an_older_version_how_to_upgrade(self):
        result = self.run_plyline("start", "feat/x", "Title", "Scope")
        self.assertEqual(result.returncode, 0, result)
        self.assertIn("Worktree: ", result.stdout)
        self.assertNotIn("available", result.stdout)
        self.assertIn(self.notice(), result.stderr)
        self.assertIn("uv tool upgrade plyline", result.stderr)

    def test_the_newest_release_counts_by_number_not_by_text(self):
        bigger = f"{self.version}.10"
        self.server.body = releases(f"{self.version}.9", bigger, f"{self.version}.2")
        self.assertIn(self.notice(bigger), self.run_plyline("list").stderr)

    def test_the_same_or_an_older_release_prints_nothing(self):
        for body in (releases(self.version), releases("0.0.1"), releases("0.0.1", f"{self.version}.0")):
            with self.subTest(body=body):
                self.empty_cache()
                self.server.body = body
                self.assertNoNotice(self.run_plyline("list"))
        self.assertEqual(self.server.requests, 3)

    def test_a_newer_pre_release_or_yanked_release_prints_nothing(self):
        bodies = [releases(self.version, f"{self.newer}rc1", f"{self.newer}.dev1", f"{self.newer}b2"),
                  json.dumps({"releases": {self.version: FILE, self.newer: [{"filename": "x", "yanked": True}]}}).encode()]
        for body in bodies:
            with self.subTest(body=body):
                self.empty_cache()
                self.server.body = body
                self.assertNoNotice(self.run_plyline("list"))
        self.assertEqual(self.server.requests, 2)

    def test_a_garbled_answer_prints_nothing(self):
        for body in (b"<html>busy</html>", b'{"releases": "none"}', b'{"info": {}}', b"[]"):
            with self.subTest(body=body):
                self.empty_cache()
                self.server.body = body
                self.assertNoNotice(self.run_plyline("list"))
        self.assertEqual(self.server.requests, 4)

    def test_an_unreachable_pypi_prints_nothing_and_is_asked_once_a_day(self):
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))
            port = closed.getsockname()[1]
        url = f"http://127.0.0.1:{port}/pypi/plyline/json"
        self.assertNoNotice(self.run_plyline("list", url=url))
        # The failure was kept: the working server is not asked until the day is over
        self.assertNoNotice(self.run_plyline("list"))
        self.assertEqual(self.server.requests, 0)
        self.age_cache()
        self.assertIn(self.notice(), self.run_plyline("list").stderr)
        self.assertEqual(self.server.requests, 1)

    def test_a_pypi_that_never_answers_holds_the_command_up_for_seconds_only(self):
        silent = socket.socket()
        self.addCleanup(silent.close)
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        began = time.monotonic()
        self.assertNoNotice(self.run_plyline("list", url=f"http://127.0.0.1:{silent.getsockname()[1]}/"))
        self.assertLess(time.monotonic() - began, 15)
        silent.settimeout(1)
        silent.accept()[0].close()  # plyline did ask

    def test_pypi_is_asked_at_most_once_a_day(self):
        self.assertIn(self.notice(), self.run_plyline("list").stderr)
        self.assertIn(self.notice(), self.run_plyline("start", "feat/x", "Title", "Scope").stderr)
        self.assertEqual(self.server.requests, 1)
        self.age_cache()
        self.assertIn(self.notice(), self.run_plyline("list").stderr)
        self.assertEqual(self.server.requests, 2)

    def test_update_check_false_asks_nobody_and_prints_nothing(self):
        git(self.main, "config", "plyline.updateCheck", "false")
        self.assertNoNotice(self.run_plyline("list"))
        self.assertNoNotice(self.run_plyline("start", "feat/x", "Title", "Scope"))
        self.assertEqual(self.server.requests, 0)
        git(self.main, "config", "plyline.updateCheck", "true")
        self.assertIn(self.notice(), self.run_plyline("list").stderr)

    def test_update_check_that_is_no_boolean_says_how_to_fix_it(self):
        git(self.main, "config", "plyline.updateCheck", "sometimes")
        result = self.run_plyline("list")
        self.assertEqual(result.returncode, 8, result)
        self.assertIn("plyline.updateCheck is neither true nor false", result.stderr)
        self.assertEqual(self.server.requests, 0)
