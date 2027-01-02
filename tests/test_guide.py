"""plyline guide, which tells an agent how to set up and work with a tool that starts the agents, and what leads an
agent there"""
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from support import BASE, SRC, PlylineTest, _remove_read_only, git, identify

sys.path.insert(0, str(SRC))

from plyline import cli  # noqa: E402

GUIDES = SRC / "plyline" / "guides"
TOOLS = {"orca": "--external-worktree-visibility show", "multica": "multica project resource add",
         "gastown": "directives/polecat.md"}
COMMAND = re.compile(r"\bplyline ([a-z]+)([^`\n]*)")
OPTION = re.compile(r"--[a-z][a-z-]*")
START = "<!-- plyline:start -->"


def subcommands():
    """Each plyline command with the options it takes"""
    parser = cli.build_parser()
    action, = [action for action in parser._actions if action.dest == "command"]
    return {name: {option for taken in command._actions for option in taken.option_strings}
            for name, command in action.choices.items()}


class GuideTest(PlylineTest):
    def test_each_guide_prints_the_shared_setup_and_then_its_own_part(self):
        setup = (GUIDES / "setup.md").read_text(encoding="utf-8")
        for tool, own in TOOLS.items():
            with self.subTest(tool):
                result = self.plyline(self.main, "guide", tool)
                self.assertExit(result, 0, setup)
                part = (GUIDES / f"{tool}.md").read_text(encoding="utf-8")
                self.assertIn(own, part)
                self.assertLess(result.out.index(setup), result.out.index(part))
                for other in TOOLS.keys() - {tool}:
                    self.assertNotIn(TOOLS[other], result.out)

    def test_a_guide_needs_no_git_repo(self):
        folder = Path(tempfile.mkdtemp(prefix="plyline-guide-"))
        self.addCleanup(shutil.rmtree, folder, onerror=_remove_read_only)
        for tool, own in TOOLS.items():
            with self.subTest(tool):
                self.assertExit(self.plyline(folder, "guide", tool), 0, own)

    def test_an_unknown_or_missing_tool_ends_with_8_and_names_the_ones_there_are(self):
        for args in (("guide", "setup"), ("guide", "conductor"), ("guide",)):
            with self.subTest(args):
                result = self.plyline(self.main, *args)
                self.assertExit(result, 8)
                for tool in TOOLS:
                    self.assertIn(tool, result.out)

    def test_every_plyline_command_and_option_a_guide_names_exists(self):
        known = subcommands()
        for path in sorted(GUIDES.glob("*.md")):
            found = COMMAND.findall(path.read_text(encoding="utf-8"))
            self.assertTrue(found, path.name)
            for name, rest in found:
                with self.subTest(guide=path.name, command=name + rest):
                    self.assertIn(name, known)
                    self.assertLessEqual(set(OPTION.findall(rest)), known[name])

    def test_every_guide_has_the_section_merged_first_and_never_picks_a_release_branch(self):
        for tool in TOOLS:
            with self.subTest(tool):
                text = self.plyline(self.main, "guide", tool).out
                self.assertIn(START, text)
                self.assertIn(f"`{BASE}`", text)
                self.assertRegex(text, r"Never pick .*\bmain\b")


class WaysToTheGuideTest(PlylineTest):
    def test_help_and_the_rules_name_the_guide_and_its_tools(self):
        for command in ("--help", "rules"):
            with self.subTest(command):
                text = " ".join(self.plyline(self.main, command).out.split())
                self.assertIn("plyline guide <tool>", text)
                for tool in ("Orca", "Multica", "Gas Town"):
                    self.assertIn(tool, text)

    def test_only_the_first_init_or_one_with_rules_points_to_the_guide(self):
        fresh = self.tmp / "fresh"
        git(self.tmp, "init", "-q", str(fresh))
        self.assertExit(self.plyline(fresh, "init", "--check", "true"), 0, "plyline guide")
        again = self.plyline(fresh, "init", "--check", "true")
        self.assertExit(again, 0)
        self.assertNotIn("plyline guide", again.out)
        self.assertExit(self.plyline(fresh, "init", "--rules"), 0, "plyline guide")


class SetUpForAToolTest(PlylineTest):
    def test_the_steps_lead_to_a_new_worktree_that_has_the_section(self):
        git(self.remote, "branch", "-D", BASE)
        clone = self.tmp / "person"
        git(self.tmp, "clone", "-q", str(self.remote), str(clone))
        identify(clone, "person")

        first = self.plyline(clone, "init", "--check", f'"{sys.executable}" check.py')
        self.assertExit(first, 0, "plyline guide")
        create = re.search(r"create it from main with git (push origin \S+)", first.out)[1]
        git(clone, *create.split())

        started = self.plyline(clone, "start", "docs/agents", "Point agents to the rules", "AGENTS.md")
        self.assertExit(started, 0, f"Started docs/agents from {BASE}")
        task = Path(started.out.split("Worktree: ")[1].splitlines()[0])
        git(task, "add", "AGENTS.md")
        git(task, "commit", "-q", "-m", "Point agents to the rules")
        git(task, "push", "-q", "origin", "HEAD")
        self.assertExit(self.plyline(task, "wait"), 0, BASE)

        # An agent that starts in the clone, still on main, reads this copy until main has the section too
        git(clone, "worktree", "remove", "--force", str(task))
        self.assertIn(START, (clone / "AGENTS.md").read_text(encoding="utf-8"))

        # As the tools do it: a worktree of their own, without plyline start
        git(clone, "fetch", "-q", "origin", BASE)
        made_by_tool = self.tmp / "made-by-tool"
        git(clone, "worktree", "add", "-q", "--detach", str(made_by_tool), f"origin/{BASE}")
        self.assertIn(START, (made_by_tool / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertExit(self.plyline(made_by_tool, "list"), 0, f"nothing in progress; tasks merge into {BASE}")


if __name__ == "__main__":
    unittest.main()
