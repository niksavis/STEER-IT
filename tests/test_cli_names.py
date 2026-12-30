import contextlib
import importlib.metadata
import io
import os
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from steer_it import cli, role
from steer_it.session import own_program

PYPROJECT = Path(__file__).resolve().parent.parent / "pyproject.toml"


def scripts() -> dict[str, str]:
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["scripts"]


def help_of(argv0: str) -> tuple[int | str | None, str]:
    out = io.StringIO()
    with (
        mock.patch.object(sys, "argv", [argv0, "--help"]),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        try:
            code = cli.main()
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue()


def said_by(*arguments: str, argv0: str = "/venv/bin/steer") -> tuple[int | str | None, str, str]:
    out, wrong = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "argv", [argv0, *arguments]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(wrong):
        try:
            code = cli.main()
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), wrong.getvalue()


TITLE = "STEER-IT! One cockpit for your coding agents\n\n"


class ShortCommand(unittest.TestCase):
    def test_all_three_commands_run_the_same_entry_point(self):
        found = scripts()
        self.assertEqual(found["steer"], "steer_it.cli:main")
        self.assertEqual(found["steer"], found["steer-it"])
        self.assertEqual(found["steer"], found["steerly"])

    def test_the_gate_commands_are_unchanged(self):
        found = scripts()
        self.assertEqual((found["steer-it-gate"], found["steerly-gate"]), ("steer_it.gate:main", "steer_it.gate:main"))

    def test_the_help_names_steer(self):
        for argv0 in ("/venv/bin/steer", "/x/steer_it/__main__.py"):
            with self.subTest(argv0):
                code, said = help_of(argv0)
                self.assertEqual(code, 0)
                self.assertTrue(said.startswith(f"{TITLE}usage: steer "), said)
                self.assertIn("steer alone opens the cockpit", said)
                self.assertNotIn("steer-it ", said)
                self.assertNotIn("steerly ", said)

    def test_the_help_names_the_alias_that_was_typed(self):
        for typed in ("steer-it", "steerly"):
            with self.subTest(typed):
                self.assertTrue(help_of(f"/venv/bin/{typed}")[1].startswith(f"{TITLE}usage: {typed} "))


class NewUser(unittest.TestCase):
    def test_the_help_of_start_names_each_built_in_role(self):
        code, said, _ = said_by("start", "--help")
        self.assertEqual(code, 0)
        text = " ".join(said.split())
        for name in role.SHIPPED:
            with self.subTest(name):
                self.assertRegex(text, rf"the role of the session: [a-z, ]*\b{name}\b[a-z, ]* are built in")

    def test_the_version_option_prints_the_installed_version(self):
        for argv0 in ("/venv/bin/steer", "/venv/bin/steer-it"):
            with self.subTest(argv0), mock.patch.object(importlib.metadata, "version", side_effect={"steer-it": "7.8.9"}.__getitem__):
                self.assertEqual(said_by("--version", argv0=argv0), (0, "STEER-IT 7.8.9\n", ""))
        with mock.patch.object(importlib.metadata, "version", side_effect=importlib.metadata.PackageNotFoundError):
            self.assertEqual(said_by("--version")[0], 0)

    def test_without_a_terminal_the_cockpit_says_what_to_run(self):
        for arguments in ((), ("--host",), ("--plain",)):
            with self.subTest(arguments):
                code, _, wrong = said_by(*arguments)
                self.assertEqual(code, 2)
                self.assertIn("needs a terminal", wrong)
                self.assertIn("steer needs", wrong)

    def test_a_missing_part_is_named_with_the_next_step_and_no_private_program(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
            Path(".steer-it").mkdir()
            Path(".steer-it", "workspace.toml").touch()
            empty = {"HOME": folder, "PATH": os.environ["PATH"]}
            for arguments, told in ((("up",), "steer up FILE"), (("up", "plans/other.toml"), "plans/other.toml. Write it"), (("pace",), "status line of Claude Code"), (("lessons",), "no folder for lessons. Make it with: steer workspace init"), (("server", "start"), "login terminal")):
                with self.subTest(arguments), mock.patch.dict(os.environ, empty, clear=True):
                    code, _, wrong = said_by(*arguments)
                    self.assertEqual(code, 1)
                    self.assertIn(told, wrong)
                    self.assertNotRegex(wrong.replace(folder, ""), "orch|ORCH|Errno")


class OwnProgram(unittest.TestCase):
    def test_a_typed_name_is_kept(self):
        for typed in ("steer", "steer-it", "steerly"):
            with self.subTest(typed), mock.patch.object(sys, "argv", [f"/venv/bin/{typed}"]):
                self.assertEqual(own_program(), typed)

    def test_an_unknown_start_names_steer_first_then_steer_it(self):
        with tempfile.TemporaryDirectory() as folder:
            place = Path(folder)
            for name in ("steer", "steer-it", "steerly"):
                (place / name).write_text("#!/bin/sh\n")
                (place / name).chmod(0o755)
            with mock.patch.object(sys, "argv", ["/x/steer_it/__main__.py"]), mock.patch.dict(os.environ, {"PATH": folder}):
                self.assertEqual(own_program(), "steer")
                (place / "steer").unlink()
                self.assertEqual(own_program(), "steer-it")
                (place / "steer-it").unlink()
                self.assertEqual(own_program(), "steerly")
                (place / "steerly").unlink()
                self.assertEqual(own_program(), "steer-it")


if __name__ == "__main__":
    unittest.main()
