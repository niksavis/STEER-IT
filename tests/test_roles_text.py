import argparse
import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steer_it import bundle, cli, role

COMMAND = re.compile(r"`(steer [^`]+)`")
PRIVATE = re.compile(r"\borch\b|\.orchestrator|\.basicly|\bbasicly|steerly|/home/|~/|\bprincipal\b", re.IGNORECASE)
PARSE = argparse.ArgumentParser.parse_args


class Parsed(Exception):
    pass


def parse(parser, *given):
    raise Parsed(PARSE(parser, *given))


class Text(unittest.TestCase):
    def test_each_command_in_a_role_text_is_one_that_steer_takes(self):
        for kind in role.SHIPPED:
            commands = COMMAND.findall(role.built_in(kind))
            self.assertGreater(len(commands), 1, kind)
            for command in commands:
                errors = io.StringIO()
                with self.subTest(kind=kind, command=command), mock.patch("sys.argv", shlex.split(command)), mock.patch.object(argparse.ArgumentParser, "parse_args", parse), contextlib.redirect_stderr(errors):
                    try:
                        cli.main()
                    except Parsed:
                        continue
                    except SystemExit:
                        self.fail(errors.getvalue())

    def test_each_ledger_command_in_a_role_text_is_one_that_the_tracker_takes(self):
        found = [shlex.split(command)[2:] for kind in role.SHIPPED for command in COMMAND.findall(role.built_in(kind)) if command.startswith("steer ledger ")]
        self.assertGreater(len(found), 4)
        for verb, *words in found:
            with self.subTest(verb=verb):
                told = subprocess.run(bundle.tracker(verb, "--help"), capture_output=True, text=True, timeout=60)
                self.assertEqual(told.returncode, 0, told.stderr)
                self.assertEqual([word for word in words if word.startswith("--") and word not in told.stdout], [])
                self.assertTrue(verb != "create" or "--prefix" in words)

    def test_a_task_made_as_the_orchestrator_text_says_can_be_done_as_the_worker_text_says(self):
        [made] = [command for command in COMMAND.findall(role.built_in("orchestrator")) if command.startswith("steer ledger create ")]
        [shape] = re.findall(r"`(When SITUATION[^`]+)`", role.built_in("orchestrator"))
        given = {"NAME": "pear", "--description TEXT": f"--description '{shape}'"}
        for old, new in given.items():
            made = made.replace(old, new)
        with tempfile.TemporaryDirectory() as folder:
            clean = {name: value for name, value in os.environ.items() if not name.startswith(("GIT_", "BASICLY_"))} | {"BASICLY_HOLDER": "made-up", "XDG_STATE_HOME": folder}

            def run(*words):
                done = subprocess.run(words, cwd=folder, capture_output=True, text=True, timeout=60, env=clean)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                return done.stdout

            run("git", "init", "-q", ".")
            told = json.loads(run(*bundle.tracker(*shlex.split(made)[2:])))
            self.assertEqual(told["blocking"], [])
            for command in COMMAND.findall(role.built_in("worker")):
                words = shlex.split(command.replace("RECORD", told["record"]).replace("COMMAND", "git --version"))
                if words[1] == "ledger":
                    run(*bundle.tracker(*words[2:]))
            self.assertEqual(json.loads(run(*bundle.tracker("show", told["record"])))["status"], "closed")

    def test_a_role_text_stands_alone_and_names_nothing_private(self):
        self.assertTrue(PRIVATE.search("run orch brief"))
        for kind in role.SHIPPED:
            with self.subTest(kind):
                self.assertIsNone(PRIVATE.search(role.built_in(kind)))

    def test_each_file_has_the_head_that_copilot_needs_and_fits_its_limit(self):
        held = sorted((Path(role.ROLES) / "agents").iterdir())
        self.assertEqual([place.name for place in held], [f"{kind}.agent.md" for kind in sorted(role.SHIPPED)])
        for place in held:
            text = place.read_text(encoding="utf-8")
            kind = place.name.removesuffix(".agent.md")
            with self.subTest(kind):
                self.assertRegex(text, rf"\A---\nname: {kind}\ndescription: .+\ndisable-model-invocation: true\n---\n\n# ")
                self.assertLess(len(text), 30_000)


if __name__ == "__main__":
    unittest.main()
