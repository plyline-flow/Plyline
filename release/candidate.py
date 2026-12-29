"""candidate.py [commit]: checks a commit, origin/plyline/beta by default, can go out as a release or a release candidate.

VERSION must be X.Y.Z, or X.Y.ZrcN for a release candidate, above the newest v* tag and not on PyPI yet. The sdist and the wheel are then built from the
commit with the builder release.yml uses, the wheel's description must have only links that work on PyPI, each is
installed with uv tool install, and the commit's tests run against the installed wheel's plyline: tests/ without the
dashboard extra, where plyline dashboard must say how to install it, and tests_dashboard/ with it. Needs git, uv and
the network (PyPI, and the builder's own dependencies).
"""
import io
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

from checks import (INIT, RULES, ROOT, Tool, clean_env, dashboard_problems, failures, git, on_pypi, readme_problems,
                    show, version_in, version_problem)

# release.yml runs python3 -m build; this is the same tool, run by uv so the project needs no dependency for it
BUILD = ["uvx", "--from", "build", "pyproject-build"]


def export(commit, folder):
    """The commit's files, without anything the working tree adds or leaves out"""
    data = subprocess.run(["git", "-C", str(ROOT), "archive", "--format=tar", commit], check=True,
                          stdout=subprocess.PIPE).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(folder)


def build(source, out):
    subprocess.run([*BUILD, "--outdir", str(out), str(source)], check=True)
    sdist, = out.glob("plyline-*.tar.gz")
    wheel, = out.glob("plyline-*.whl")
    return sdist, wheel


def wheel_problems(wheel):
    """Files the wheel holds outside the package, such as release/ or tests/ picked up by mistake"""
    names = zipfile.ZipFile(wheel).namelist()
    stray = [name for name in names if not name.startswith(("plyline/", "plyline-"))]
    return [f"the wheel holds files outside the package: {', '.join(stray)}"] if stray else []


def description(wheel):
    """The description PyPI shows: what follows the headers of the wheel's METADATA"""
    archive = zipfile.ZipFile(wheel)
    metadata, = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
    return archive.read(metadata).decode("utf-8").partition("\n\n")[2]


def run_tests(source, executable, folder="tests", python=sys.executable):
    """Runs the commit's tests against the installed plyline and returns the failed ones, or None when all pass"""
    print(f"Running {source / folder} against {executable}; this can take a few minutes", flush=True)
    result = subprocess.run([str(python), "-m", "unittest", "discover", "-s", folder], cwd=source, text=True,
                            encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            env=clean_env(PLYLINE_EXECUTABLE=str(executable), PYTHONDONTWRITEBYTECODE="1"))
    print(result.stdout, end="")
    if result.returncode == 0:
        return None
    # A crash before any test ran leaves no FAIL or ERROR line, and still fails the release
    return failures(result.stdout) or [f"unittest exited with {result.returncode}"]


def main():
    args = sys.argv[1:]
    if len(args) > 1:
        sys.exit(__doc__.splitlines()[0])
    commit = args[0] if args else "origin/plyline/beta"
    git("fetch", "-q", "--tags", "origin")
    sha = git("rev-parse", "--verify", f"{commit}^{{commit}}").strip()
    version = version_in(show(sha, INIT))
    print(f"{commit} is {sha}, VERSION {version}", flush=True)
    problem = version_problem(version, git("tag", "--list", "v*").split(), on_pypi(version))
    if problem:
        sys.exit(f"FAIL: {problem}")

    folder = Path(tempfile.mkdtemp(prefix="plyline-candidate-"))
    source = folder / "source"
    export(sha, source)
    sdist, wheel = build(source, folder / "dist")
    rules = show(sha, RULES)
    problems = wheel_problems(wheel)
    files = set(git("ls-tree", "-r", "-t", "--name-only", sha).splitlines())
    problems += readme_problems(description(wheel), version, files)
    tools = {}
    for package in (sdist, wheel):
        tool = tools[package] = Tool(folder / f"{package.name}-install")
        code, out = tool.install(str(package))
        if code:
            print(out, end="")
            problems.append(f"uv tool install {package.name} exited with {code}")
            continue
        found = tool.problems(version, rules) + dashboard_problems(*tool.result("dashboard"))
        problems += [f"{package.name}: {problem}" for problem in found]
    extra = Tool(folder / "dashboard-install")
    code, out = extra.install(f"plyline[dashboard] @ {wheel.as_uri()}")
    if code:
        print(out, end="")
        problems.append(f"uv tool install {wheel.name} with the dashboard extra exited with {code}")
    if not problems:
        failed = run_tests(source, tools[wheel].executable)
        if failed:
            problems.append("tests failed against the installed wheel:\n" + "\n".join(f"  {line}" for line in failed))
        # Run by the install's own Python, the only one that has Textual
        failed = run_tests(source, extra.executable, "tests_dashboard", extra.python)
        if failed:
            problems.append("dashboard tests failed against the wheel installed with the dashboard extra:\n"
                            + "\n".join(f"  {line}" for line in failed))

    for problem in problems:
        print(f"FAIL: {problem}")
    if problems:
        print(f"Files in {folder}")
        return 1
    shutil.rmtree(folder)
    print(f"pass: {sha} can be released as {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
