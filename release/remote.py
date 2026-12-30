"""remote.py github|gitlab [--plyline <executable>]: runs plyline against a real remote, the way agents would.

tests/ cover the flow against a bare repo on disk. This shows what only a real forge does: accept and list the refs
under refs/plyline/, renew a lock under real latency, and refuse a push to a protected base.

Each run makes its own base and deliver target, named after the time it started, and touches no other branch. At the
end it deletes every branch and ref it made, and unprotects what it protected, also when a scenario fails.
GitHub: plyline-flow/Plyline-e2e, or the repo PLYLINE_E2E_GITHUB_REPO names; gh must be logged in with admin rights on
it. GitLab: the GitLab release/gitlab_env.py up started. Ends with 0 only when every scenario passes.
"""
import argparse
import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import gitlab_env

PY = sys.executable
CHECK = '''import glob, importlib, os, sys, time
sys.path.insert(0, os.getcwd())
if os.path.exists("SLOW"):
    time.sleep(float(open("SLOW").read()))
if os.path.exists("FAIL"):
    print("FAIL is there")
    sys.exit(1)
for path in sorted(glob.glob("feature_*.py")):
    importlib.import_module(path[:-3]).main()
print("all good")
'''
TESTS = ("import unittest\n\n\nclass LibTest(unittest.TestCase):\n"
         + "".join(f"    def test_{n}(self):\n        self.assertEqual(1, 1)\n\n" for n in ("one", "two", "three")))
DROP_THREE = TESTS.replace("    def test_three(self):\n        self.assertEqual(1, 1)\n\n", "")
DROP_TWO_AND_THREE = DROP_THREE.replace("    def test_two(self):\n        self.assertEqual(1, 1)\n\n", "")
SEED = {"lib.py": "def f(): return 1\n", "check.py": CHECK, "test_lib.py": TESTS, ".gitignore": "__pycache__/\n"}
# Longer than plyline.turn, so the lock lives only if its holder renews it
SLOW_CHECK_S = 45
SETTINGS = {"plyline.check": f'"{PY}" check.py', "plyline.every": "2", "plyline.turn": "20", "plyline.timeout": "15m"}


class GitHub:
    def __init__(self):
        self.repo = os.environ.get("PLYLINE_E2E_GITHUB_REPO") or "plyline-flow/Plyline-e2e"
        self.url = f"https://github.com/{self.repo}.git"
        # git reaches GitHub through the credential helper gh sets up
        self.env = {}

    def gh(self, *args, stdin=None):
        return subprocess.run(["gh", "api", *args], input=stdin, check=True, text=True,
                              stdout=subprocess.PIPE).stdout.strip()

    def protect(self, branch):
        ruleset = ('{"name": "e2e-%s", "target": "branch", "enforcement": "active", "rules": [{"type": "update"}],'
                   ' "conditions": {"ref_name": {"include": ["refs/heads/%s"], "exclude": []}}}' % (branch, branch))
        self.gh("-X", "POST", f"repos/{self.repo}/rulesets", "--input", "-", stdin=ruleset)

    def unprotect(self, branch):
        ids = self.gh(f"repos/{self.repo}/rulesets", "--jq", f'.[] | select(.name == "e2e-{branch}") | .id')
        for ruleset in ids.split():
            self.gh("-X", "DELETE", f"repos/{self.repo}/rulesets/{ruleset}")


class GitLab:
    def __init__(self):
        self.url = f"{gitlab_env.HOST}/{gitlab_env.PROJECT}.git"
        # The token goes in a header for this host only, so it shows in no URL, remote or error message
        auth = base64.b64encode(f"root:{gitlab_env.token()}".encode()).decode()
        self.env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.{gitlab_env.HOST}/.extraHeader",
                    "GIT_CONFIG_VALUE_0": f"Authorization: Basic {auth}"}

    def protect(self, branch):
        gitlab_env.api("POST", f"{gitlab_env.project_path()}/protected_branches",
                       {"name": branch, "push_access_level": "0", "merge_access_level": "0"})

    def unprotect(self, branch):
        gitlab_env.api("DELETE", f"{gitlab_env.project_path()}/protected_branches/{branch.replace('/', '%2F')}")


FORGES = {"github": GitHub, "gitlab": GitLab}


class Run:
    """One run on one remote: its names, its clones and the helpers its scenarios share"""

    def __init__(self, forge, plyline, work):
        self.forge, self.plyline, self.work = forge, plyline, work
        self.url = forge.url
        self.env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "PYTHONDONTWRITEBYTECODE": "1", **forge.env}
        # Every name this run makes holds the mark, so cleaning up finds them all and nothing of another run. Only the
        # refs of shared histories have names plyline draws, which histories() looks up
        self.mark = f"e2e-{time.strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(2)}"
        self.base = f"plyline/{self.mark}"
        self.into = f"{self.mark}-main"
        self.protected_base = f"plyline/{self.mark}-protected"
        self.seed = work / "seed"
        self.a = self.b = None

    def task(self, name):
        return f"{self.mark}-{name}"

    def run(self, cmd, cwd, check=True):
        result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, env=self.env)
        if check and result.returncode:
            raise AssertionError(f"{' '.join(cmd)} in {cwd} -> {result.returncode}\n{result.stdout}{result.stderr}")
        return result

    def git(self, cwd, *args, check=True):
        return self.run(["git", *args], cwd, check).stdout.strip()

    def ply(self, cwd, *args):
        started = time.monotonic()
        result = self.run([self.plyline, *args], cwd, check=False)
        print(f"    plyline {' '.join(args)} @ {Path(cwd).name} -> {result.returncode}"
              f" ({time.monotonic() - started:.1f}s)", flush=True)
        return result.returncode, result.stdout + result.stderr

    def write(self, path, files, message, push=True):
        """Writes or, for None, deletes the files, commits them and pushes the branch"""
        for name, text in files.items():
            target = Path(path) / name
            if text is None:
                target.unlink()
            else:
                target.write_text(text)
        self.git(path, "add", "-A")
        self.git(path, "commit", "-q", "-m", message)
        if push:
            self.git(path, "push", "-q", "origin", "HEAD")

    def remote_refs(self, *patterns):
        out = self.git(self.work, "ls-remote", self.url, *patterns)
        return {line.split()[1]: line.split()[0] for line in out.splitlines()}

    def remote_sha(self, ref):
        return self.remote_refs(ref).get(ref)

    def lock(self, base=None):
        """The lock of this run's base only: another run on the same repo holds locks of its own"""
        return self.remote_sha(f"refs/plyline/lock/{base or self.base}")

    def clone(self, name, base):
        path = self.work / name
        self.git(self.work, "clone", "-q", self.url, str(path))
        self.identify(path, f"e2e-{name}")
        for key, value in {**SETTINGS, "plyline.base": base}.items():
            self.git(path, "config", key, value)
        return path

    def identify(self, path, name):
        self.git(path, "config", "user.name", name)
        self.git(path, "config", "user.email", f"{name}@example.invalid")

    def start(self, where, branch, files=None):
        out = expect(self.ply(where, "start", branch, f"Task {branch}", f"scope of {branch}"), 0, "Worktree: ")
        worktree = Path(out.split("Worktree: ")[1].splitlines()[0])
        if files:
            self.write(worktree, files, f"work of {branch}")
        return worktree

    def base_log(self, since, format="%s"):
        self.git(self.a, "fetch", "-q", "origin", self.base)
        return self.git(self.a, "log", "--first-parent", f"--format={format}", f"{since}..FETCH_HEAD").splitlines()

    def merge_message(self):
        self.git(self.a, "fetch", "-q", "origin", self.base)
        return self.git(self.a, "log", "-1", "--format=%B", "FETCH_HEAD")

    def set_up(self):
        self.git(self.work, "init", "-q", "-b", "seed", str(self.seed))
        self.identify(self.seed, "e2e-seed")
        self.write(self.seed, SEED, "e2e seed", push=False)
        self.git(self.seed, "push", "-q", self.url, f"HEAD:refs/heads/{self.into}", f"HEAD:refs/heads/{self.base}",
                 f"HEAD:refs/heads/{self.protected_base}")
        self.a, self.b = self.clone("A", self.base), self.clone("B", self.base)

    def histories(self):
        """{clone: the ref it shares its history of waits on}, for the clones of this run that did"""
        return {path.parents[2].name: f"refs/plyline/history/{json.loads(path.read_text())['id']}"
                for path in self.work.glob("*/.git/plyline/history.shared")}

    def left(self):
        histories = self.histories().values()
        return [ref for ref in self.remote_refs() if self.mark in ref or ref in histories]

    def clean_up(self):
        """Deletes every branch and ref this run made; returns those still on the remote"""
        made = self.left()
        if made and self.seed.exists():
            self.git(self.seed, "push", "-q", self.url, *[f":{ref}" for ref in made], check=False)
        return self.left()


def expect(got, code, text=None):
    exit_code, out = got
    assert exit_code == code, f"expected exit {code}, got {exit_code}\n{out}"
    if text is not None:
        assert re.search(text, out), f"expected /{text}/ in\n{out}"
    return out


def concurrently(jobs):
    out = {}
    threads = [threading.Thread(target=lambda n=n, f=f: out.__setitem__(n, f())) for n, f in jobs.items()]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return out


def start_and_list(r: Run):
    """start registers a task both clones see, a taken name is refused, status shows in list, drop frees the name"""
    branch = r.task("list")
    w = r.start(r.a, branch)
    expect(r.ply(r.b, "start", branch, "dup", "dup"), 1, "taken")
    expect(r.ply(w, "status", "writing code"), 0)
    expect(r.ply(r.b, "list"), 0, rf"\[in progress\] {branch} -> {re.escape(r.base)} \| Task {branch}"
                                   rf" \| scope of {branch} \| writing code")
    expect(r.ply(w, "drop"), 0, f"Dropped {branch}")
    r.git(r.a, "worktree", "remove", str(w))
    r.git(r.a, "branch", "-D", branch)
    assert not r.remote_refs(f"refs/heads/{branch}", f"refs/plyline/work/{branch}"), "drop left the task on the remote"
    w = r.start(r.b, branch)
    expect(r.ply(w, "drop"), 0)
    r.git(r.b, "worktree", "remove", str(w))
    r.git(r.b, "branch", "-D", branch)


def concurrent_conflict(r: Run):
    """Two clones wait at once on conflicting tasks: one ends with 0, the other with 5, and with 0 once resolved"""
    before = r.remote_sha(f"refs/heads/{r.base}")
    left, right = r.task("left"), r.task("right")
    worktrees = {left: r.start(r.a, left, {"lib.py": "def f(): return 1\n# left\n"}),
                 right: r.start(r.b, right, {"lib.py": "def f(): return 1\n# right\n"})}
    got = concurrently({branch: lambda w=w: r.ply(w, "wait") for branch, w in worktrees.items()})
    assert sorted(code for code, _ in got.values()) == [0, 5], got
    loser = next(branch for branch, (code, _) in got.items() if code == 5)
    assert "conflicts with" in got[loser][1], got[loser][1]
    r.run(["git", "pull", "-q", "--no-rebase", "origin", r.base], worktrees[loser], check=False)
    r.write(worktrees[loser], {"lib.py": "def f(): return 1\n# left\n# right\n"}, "resolve")
    expect(r.ply(worktrees[loser], "wait"), 0, "merged into")
    assert len(r.base_log(before)) == 2, r.base_log(before)
    assert not r.lock(), "lock left behind"
    for branch in worktrees:
        assert not r.remote_refs(f"refs/heads/{branch}", f"refs/plyline/work/{branch}"), f"{branch} left behind"


def red_check(r: Run):
    """A failing check ends with 2, prints its output and leaves the base alone; fixed, the task merges"""
    before = r.remote_sha(f"refs/heads/{r.base}")
    w = r.start(r.a, r.task("red"), {"FAIL": "x"})
    out = expect(r.ply(w, "wait"), 2, "FAIL is there")
    assert "check failed" in out and "Output:" in out, out
    assert r.remote_sha(f"refs/heads/{r.base}") == before, "the base moved"
    assert not r.lock(), "lock left behind"
    r.write(w, {"FAIL": None}, "fix")
    expect(r.ply(w, "wait"), 0)


def risk_reason(r: Run):
    """Changing a file the check names ends with 11; with a reason it merges and the reason is in the merge commit"""
    w = r.start(r.a, r.task("risk"), {"check.py": CHECK + "# tweak\n"})
    out = expect(r.ply(w, "wait"), 11, "check.py")
    digest = re.search(r'plyline status --risk "([0-9a-f]+) <reason>"', out)[1]
    expect(r.ply(w, "status", "--risk", f"{digest} tweak the check for e2e"), 0)
    expect(r.ply(w, "wait"), 0)
    assert f"risk: {digest} tweak the check for e2e" in r.merge_message(), r.merge_message()


def approve_at_terminal(clone, plyline, branch, env):
    """plyline approve as a person at a terminal answers it: y on a pseudo-terminal"""
    master, slave = os.openpty()
    process = subprocess.Popen([plyline, "approve", branch], cwd=clone, stdin=slave, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, env=env)
    os.close(slave)
    os.write(master, b"y\n")
    try:
        out, _ = process.communicate(timeout=120)
    finally:
        os.close(master)
    return process.returncode, out


def lost_test_approval(r: Run):
    """A lost test needs a reason (11), then a person's approval (10); approved at a terminal it merges with 0"""
    branch = r.task("lost")
    w = r.start(r.b, branch, {"test_lib.py": DROP_THREE})
    out = expect(r.ply(w, "wait"), 11)
    digest = re.search(r'plyline status --risk "([0-9a-f]+) <reason>"', out)[1]
    expect(r.ply(w, "status", "--risk", f"{digest} test_three duplicates test_one"), 0)
    expect(r.ply(w, "wait"), 10, f"plyline approve {branch}")
    expect(r.ply(r.a, "approve", branch), 1, "terminal")
    expect(approve_at_terminal(r.a, r.plyline, branch, r.env), 0, "test_three")
    assert r.remote_sha(f"refs/plyline/approved/{branch}"), "the approval isn't on the remote"
    expect(r.ply(w, "wait"), 0)
    assert re.search(r"approved: [0-9a-f]+ \(1 test lost\) by e2e-A", r.merge_message()), r.merge_message()
    assert not r.remote_sha(f"refs/plyline/approved/{branch}"), "the approval is left after the merge"


def self_approval(r: Run):
    """With plyline.selfApprove on, a lost test merges on the agent's reason (11, then 0) and the merge says so"""
    branch = r.task("self")
    expect(r.ply(r.b, "init", "--self-approve"), 0, r"\[self-approved\]")
    try:
        w = r.start(r.b, branch, {"test_lib.py": DROP_TWO_AND_THREE})
        out = expect(r.ply(w, "wait"), 11, "plyline.selfApprove is on")
        assert "plyline approve" not in out, out
        digest = re.search(r'plyline status --risk "([0-9a-f]+) <reason>"', out)[1]
        expect(r.ply(w, "status", "--risk", f"{digest} test_two duplicates test_one"), 0)
        expect(r.ply(w, "wait"), 0)
    finally:
        expect(r.ply(r.b, "init", "--no-self-approve"), 0)
    message = r.merge_message()
    assert re.search(r"approved: [0-9a-f]+ \(1 test lost\) self-approved by the task's agent", message), message
    assert not r.remote_sha(f"refs/plyline/approved/{branch}"), "an approval ref was written"


def shared_history(r: Run):
    """Two clones that share their waits each keep one ref up to date, and stats --all in a third reads both"""
    good, bad = r.task("shared"), r.task("shared-red")
    for clone in (r.a, r.b):
        expect(r.ply(clone, "init", "--share-history"), 0, "plyline.shareHistory is true")
    try:
        w_good = r.start(r.a, good, {"shared.txt": "x\n"})
        w_bad = r.start(r.b, bad, {"FAIL": "x"})
        outs = [expect(r.ply(w_good, "wait"), 0), expect(r.ply(w_bad, "wait"), 2)]
        first = r.remote_sha(r.histories()["B"])
        r.write(w_bad, {"FAIL": None, "shared-red.txt": "x\n"}, "fix")
        outs.append(expect(r.ply(w_bad, "wait"), 0))
    finally:
        for clone in (r.a, r.b):
            expect(r.ply(clone, "init", "--no-share-history"), 0)
    assert all("Couldn't share the history" not in out for out in outs), outs
    refs = r.histories()
    assert set(refs) == {"A", "B"}, refs
    on_remote = r.remote_refs("refs/plyline/history/*")
    assert set(refs.values()) <= set(on_remote), f"{refs} aren't all on the remote"
    assert first and on_remote[refs["B"]] != first, "the second wait of a clone didn't take its first copy's place"
    reader = r.clone("C", r.base)
    expect(r.ply(reader, "stats", "--all"), 0, r"plyline wait in \d+ clones")
    # Another run on the same repo can share histories of its own
    lines = [json.loads(line) for line in expect(r.ply(reader, "stats", "--all", "--json"), 0).splitlines()]
    seen = [(line["branch"], line["code"], f"refs/plyline/history/{line['clone']}") for line in lines
            if line["branch"] in (good, bad)]
    assert seen == [(good, 0, refs["A"]), (bad, 2, refs["B"]), (bad, 0, refs["B"])], seen


def lock_heartbeat(r: Run):
    """A check longer than plyline.turn keeps the lock by renewing it; the other wait queues and merges after"""
    before = r.remote_sha(f"refs/heads/{r.base}")
    slow, queued = r.task("slow"), r.task("queue")
    w_slow = r.start(r.a, slow, {"SLOW": str(SLOW_CHECK_S), "slow.txt": "slow\n"})
    w_queued = r.start(r.b, queued, {"queue.txt": "queue\n"})
    seen, done = set(), threading.Event()

    def watch_lock():
        while not done.is_set():
            sha = r.lock()
            if sha:
                seen.add(sha)
            time.sleep(3)

    def queue_later():
        # Gives the slow task time to take the lock first
        time.sleep(8)
        return r.ply(w_queued, "wait")

    watcher = threading.Thread(target=watch_lock)
    watcher.start()
    try:
        got = concurrently({slow: lambda: r.ply(w_slow, "wait"), queued: queue_later})
    finally:
        done.set()
        watcher.join()
    expect(got[slow], 0)
    expect(got[queued], 0, "waiting for the lock")
    assert all("lost the lock" not in out for _, out in got.values()), got
    assert len(seen) >= 3, f"the lock wasn't renewed: {seen}"
    assert r.base_log(before) == [f"Merge {queued} into {r.base}", f"Merge {slow} into {r.base}"], r.base_log(before)


def unpushed_and_stalled(r: Run):
    """wait pushes commits the task hasn't pushed; list marks a task idle past plyline.stale as stalled"""
    unpushed, idle = r.task("unpushed"), r.task("idle")
    w = r.start(r.a, unpushed)
    # The slow check merged in lock_heartbeat would slow every later wait
    r.write(w, {"unpushed.txt": "x\n", "SLOW": None}, "local only", push=False)
    w_idle = r.start(r.b, idle)
    r.git(r.a, "config", "plyline.stale", "1s")
    try:
        time.sleep(3)
        expect(r.ply(r.a, "list"), 0, rf"\[stalled \d+m\] {idle}")
    finally:
        r.git(r.a, "config", "--unset", "plyline.stale")
    expect(r.ply(w, "wait"), 0, f"Pushed {unpushed}")
    expect(r.ply(w_idle, "drop"), 0)


def deliver(r: Run):
    """deliver lists every merge with its risk reason, approval and checks, and the commit pushed around plyline"""
    r.git(r.a, "fetch", "-q", "origin", r.base)
    r.git(r.a, "checkout", "-q", "-B", "direct", "FETCH_HEAD")
    r.write(r.a, {"direct.txt": "x\n"}, "pushed straight to base", push=False)
    r.git(r.a, "push", "-q", "origin", f"HEAD:refs/heads/{r.base}")
    out = expect(r.ply(r.a, "deliver", "--into", r.into), 0)
    print("\n".join("      " + line for line in out.splitlines()))
    risky, own = r.task("risk"), r.task("self")
    for text in [rf"since where it forked from {re.escape(r.into)}: \d+ tasks, 1 self-approved,"
                 rf" 1 commit without plyline wait",
                 rf"Task {own} \({own}\)  \[self-approved\]  \[tests\]", r"Risk: test_two duplicates test_one",
                 rf"Task {risky} \({risky}\)  \[risk\]", r"Risk: tweak the check for e2e",
                 r"approved: [0-9a-f]+ \(1 test lost\) by e2e-A", r"\[without plyline wait\] pushed straight to base"]:
        assert re.search(text, out), f"expected /{text}/ in the list"
    expect(r.ply(r.a, "deliver", "--into", r.mark + "-no-such-branch"), 8, "doesn't exist")


def protected_base(r: Run):
    """A base the forge protects: wait ends with 8 and says why, leaves no lock and keeps the base and the task"""
    branch = r.task("protected")
    clone = r.clone("P", r.protected_base)
    r.forge.protect(r.protected_base)
    try:
        # The forge applies a new rule a moment after it answers
        time.sleep(3)
        w = r.start(clone, branch, {"x.txt": "x\n"})
        before = r.remote_sha(f"refs/heads/{r.protected_base}")
        out = expect(r.ply(w, "wait"), 8)
        assert re.search(r"refused to move .* protected branch or a ruleset", out, re.S), out
        assert r.remote_sha(f"refs/heads/{r.protected_base}") == before, "the protected base moved"
        assert not r.lock(r.protected_base), "lock left behind"
        assert r.remote_sha(f"refs/heads/{branch}"), "the task branch is gone"
    finally:
        r.forge.unprotect(r.protected_base)


SCENARIOS = [start_and_list, concurrent_conflict, red_check, risk_reason, lost_test_approval, self_approval,
             shared_history, lock_heartbeat, unpushed_and_stalled, deliver, protected_base]


def run_scenarios(r: Run):
    results = []
    for scenario in SCENARIOS:
        print(f"== {scenario.__name__}: {scenario.__doc__}", flush=True)
        started = time.monotonic()
        try:
            scenario(r)
            verdict = "PASS"
        except Exception as error:
            verdict = "FAIL"
            print(f"    FAIL: {error}", flush=True)
        results.append((scenario.__name__, verdict, time.monotonic() - started))
    return results


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("forge", choices=FORGES)
    parser.add_argument("--plyline", default=shutil.which("plyline"),
                        help="the plyline executable to test (default: plyline on PATH)")
    args = parser.parse_args(argv)
    if not args.plyline:
        sys.exit("No plyline on PATH; pass --plyline <executable>")
    work = Path(tempfile.mkdtemp(prefix="plyline-remote-"))
    r = Run(FORGES[args.forge](), args.plyline, work)
    version = r.run([args.plyline, "--version"], work).stdout.strip()
    print(f"{version} ({args.plyline}) on {r.url}\nbase {r.base}, deliver target {r.into}, work in {work}", flush=True)
    results = []
    try:
        r.set_up()
        results = run_scenarios(r)
    finally:
        left = r.clean_up()
        shutil.rmtree(work, ignore_errors=True)
    for name, verdict, seconds in results:
        print(f"{verdict} {name} ({seconds:.0f}s)")
    if left:
        print("Left on the remote:\n" + "\n".join(f"  {ref}" for ref in left))
    passed = len(results) == len(SCENARIOS) and all(verdict == "PASS" for _, verdict, _ in results) and not left
    print("All scenarios passed" if passed else "Some scenarios failed")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
