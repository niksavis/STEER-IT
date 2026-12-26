import contextlib
import importlib.util
import io
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).parents[1] / "scripts" / "claude_trial.py"


def script():
    spec = importlib.util.spec_from_file_location("claude_trial", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ClaudeTrial(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "home"
        self.trial = Path(folder.name) / "trial"
        self.data = self.home / ".local" / "share"
        self.link = self.home / ".local" / "bin" / "claude"
        self.old = self.program(self.data / "claude" / "versions" / "1.0.0")
        self.new = self.program(self.trial / "claude" / "versions" / "1.0.1")
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(self.old)
        self.ran = Path(folder.name) / "ran"

    def program(self, place):
        place.parent.mkdir(parents=True)
        place.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        place.chmod(0o755)
        return place

    def run_it(self, *words, **more):
        env = {"HOME": str(self.home), "PATH": f"{self.link.parent}{os.pathsep}{os.defpath}", **more}
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            code = script().main([str(SCRIPT), *words], env, self.home)
        return code, said.getvalue()

    def python(self, code, *words, **more):
        return self.run_it("--", sys.executable, "-c", f"import os, sys\nopen({str(self.ran)!r}, 'w').write(os.environ.get('DISABLE_UPDATES', 'not set'))\n{code}", *words, **more)

    def test_a_data_folder_of_a_trial_starts_nothing_and_is_named(self):
        for home in (self.home, self.trial):
            with self.subTest(home=home.name):
                code, said = self.python("", XDG_DATA_HOME=str(self.trial), HOME=str(home))
                self.assertEqual((code, self.ran.exists()), (125, False))
                self.assertIn("XDG_DATA_HOME", said)
                self.assertIn(str(self.trial), said)

    def test_a_relative_data_folder_starts_nothing(self):
        self.assertEqual((self.python("", XDG_DATA_HOME="share")[0], self.ran.exists()), (125, False))

    def test_the_data_folder_of_the_person_or_none_starts_the_trial(self):
        for more in ({}, {"XDG_DATA_HOME": ""}, {"XDG_DATA_HOME": str(self.data)}, {"XDG_DATA_HOME": f"{self.data}/"}):
            with self.subTest(more=more):
                self.ran.unlink(missing_ok=True)
                self.assertEqual((self.python("", **more), self.ran.exists()), ((0, ""), True))

    def test_a_way_through_a_link_to_the_data_folder_of_the_person_starts_nothing(self):
        self.trial.mkdir(exist_ok=True)
        (self.trial / "data").symlink_to(self.data)
        (self.trial / "local").symlink_to(self.data.parent)
        for named in (self.trial / "data", f"{self.trial / 'data'}/", self.trial / "local" / "share"):
            with self.subTest(named=str(named)):
                code, said = self.python("", XDG_DATA_HOME=str(named))
                self.assertEqual((code, self.ran.exists()), (125, False))
                self.assertIn("XDG_DATA_HOME", said)

    def test_a_data_folder_that_the_person_made_a_link_starts_the_trial(self):
        moved = self.home / "disk"
        self.data.rename(moved)
        self.data.symlink_to(moved)
        for named in (self.data, moved):
            self.ran.unlink(missing_ok=True)
            self.assertEqual((self.python("", XDG_DATA_HOME=str(named)), self.ran.exists()), ((0, ""), True))

    def test_the_trial_runs_with_updates_turned_off(self):
        self.python("", DISABLE_UPDATES="0")
        self.assertEqual(self.ran.read_text(encoding="utf-8"), "1")

    def test_a_moved_link_is_red_and_shows_both_targets(self):
        for ends in (0, 7):
            with self.subTest(ends=ends):
                self.link.unlink()
                self.link.symlink_to(self.old)
                code, said = self.python("os.unlink(sys.argv[1]); os.symlink(sys.argv[2], sys.argv[1]); sys.exit(int(sys.argv[3]))", str(self.link), str(self.new), str(ends))
                self.assertEqual(code, 125)
                self.assertIn(str(self.old), said)
                self.assertIn(str(self.new), said)

    def test_a_link_that_is_gone_is_red(self):
        code, said = self.python("os.unlink(sys.argv[1])", str(self.link))
        self.assertEqual(code, 125)
        self.assertIn(str(self.old), said)

    def test_a_link_whose_program_is_gone_is_red(self):
        code, said = self.python("os.unlink(sys.argv[1])", str(self.old))
        self.assertEqual(code, 125)
        self.assertIn(str(self.old), said)

    def test_a_claude_command_in_another_folder_of_the_path_is_watched(self):
        other = self.trial / "bin" / "claude"
        other.parent.mkdir()
        other.symlink_to(self.old)
        code, said = self.python("os.unlink(sys.argv[1]); os.symlink(sys.argv[2], sys.argv[1])", str(other), str(self.new), PATH=f"{other.parent}{os.pathsep}{os.defpath}")
        self.assertEqual(code, 125)
        self.assertIn(str(other), said)

    def test_the_exit_code_of_the_trial_comes_back(self):
        self.assertEqual(self.python("sys.exit(7)"), (7, ""))

    def test_a_trial_that_a_signal_ended_is_not_green(self):
        self.assertEqual(self.python("os.kill(os.getpid(), 9)")[0], 137)

    def test_a_command_that_does_not_start_is_named(self):
        code, said = self.run_it("--", "no-such-trial")
        self.assertEqual(code, 127)
        self.assertIn("no-such-trial", said)

    def test_a_script_of_the_current_folder_is_named_with_the_command_that_starts_it(self):
        self.trial.mkdir(exist_ok=True)
        (self.trial / "try it.sh").write_text("exit 0\n", encoding="utf-8")
        with contextlib.chdir(self.trial):
            for word in ("try it.sh", "./try it.sh"):
                with self.subTest(word=word):
                    code, said = self.run_it("--", word)
                    self.assertEqual(code, 127)
                    self.assertIn(f"python3 {SCRIPT} -- sh './try it.sh'", said.splitlines())

    def test_the_commands_for_a_file_of_the_current_folder_start_it(self):
        self.trial.mkdir(exist_ok=True)
        program = shutil.which("true")
        files = (("trial", None, 0o755), ("2.1.9", None, 0o755), ("try-here", "#!/bin/sh\n", 0o755), ("try-plain", "exit 0\n", 0o644), ("try.sh", "exit 0\n", 0o755), ("try.py", "", 0o644), ("no-program", "#!/no/such/program\n", 0o755))
        with contextlib.chdir(self.trial):
            for name, text, mode in files:
                if text is None:
                    shutil.copy(program, name)
                else:
                    Path(name).write_text(text, encoding="utf-8")
                Path(name).chmod(mode)
                runs = "python3" if name == "try.py" else "sh"
                direct, through = f"python3 {SCRIPT} -- ./{name} 'a b'", f"python3 {SCRIPT} -- {runs} ./{name} 'a b'"
                with self.subTest(name=name):
                    code, said = self.run_it("--", name, "a b")
                    self.assertEqual((code, [line for line in said.splitlines() if line.startswith("python3 ")]), (127, [direct, through]))
                    works = direct if text is None or name == "try-here" else through
                    self.assertEqual(self.run_it(*shlex.split(works)[2:]), (0, ""))

    def test_a_file_that_was_named_with_its_folder_gets_only_the_command_with_a_program(self):
        self.trial.mkdir(exist_ok=True)
        script = self.trial / "try-plain"
        script.write_text("exit 0\n", encoding="utf-8")
        with contextlib.chdir(self.trial):
            for word in ("./try-plain", str(script)):
                with self.subTest(word=word):
                    code, said = self.run_it("--", word)
                    self.assertEqual((code, [line for line in said.splitlines() if line.startswith("python3 ")]), (127, [f"python3 {SCRIPT} -- sh {word}"]))

    def test_no_command_shows_the_usage(self):
        for words in ((), ("--",), ("--help",), ("true",)):
            code, said = self.run_it(*words)
            self.assertEqual(code, 2)
            self.assertIn("usage", said)

    def test_an_end_from_outside_still_compares_the_link(self):
        for sent, whole in ((signal.SIGINT, True), (signal.SIGTERM, False), (signal.SIGHUP, False), (signal.SIGQUIT, False), (signal.SIGQUIT, True)):
            with self.subTest(sent=sent.name):
                self.link.unlink()
                self.link.symlink_to(self.old)
                code = "import signal, sys, time, os\nsignal.signal(signal.SIGINT, signal.SIG_DFL)\nos.unlink(sys.argv[1]); os.symlink(sys.argv[2], sys.argv[1])\nprint('moved', flush=True)\ntime.sleep(30)"
                start = f"import sys; sys.path.insert(0, {str(SCRIPT.parent)!r}); sys.dont_write_bytecode = True\nimport claude_trial; from pathlib import Path\nsys.exit(claude_trial.main(['claude_trial', '--', sys.executable, '-c', {code!r}, {str(self.link)!r}, {str(self.new)!r}], {{'HOME': {str(self.home)!r}, 'PATH': {str(self.link.parent)!r}}}, Path({str(self.home)!r})))"
                with subprocess.Popen([sys.executable, "-c", start], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True) as run:
                    self.assertEqual(run.stdout.readline(), "moved\n")
                    (os.killpg if whole else os.kill)(run.pid, sent)
                    said = run.communicate(timeout=20)[1]
                self.assertEqual(run.returncode, 125)
                self.assertIn(str(self.new), said)

    def test_the_message_names_the_command_that_puts_the_link_back(self):
        _, said = self.python("os.unlink(sys.argv[1]); os.symlink(sys.argv[2], sys.argv[1])", str(self.link), str(self.new))
        self.assertIn(f"ln -sfn {self.old} {self.link}", said.splitlines())

    def test_a_command_that_cannot_be_put_back_names_the_folder_that_must_stay(self):
        moves = "import contextlib\nwith contextlib.suppress(FileNotFoundError): os.unlink(sys.argv[1])\nos.symlink(sys.argv[2], sys.argv[1])\nif len(sys.argv) > 3: os.unlink(sys.argv[3])"
        for before in ("a plain file", "missing", "a dead link", "deleted during the trial"):
            with self.subTest(before=before):
                self.link.unlink(missing_ok=True)
                if before == "a plain file":
                    self.link.write_text("#!/bin/sh\n", encoding="utf-8")
                elif before == "a dead link":
                    self.link.symlink_to(self.home / "nowhere")
                elif before != "missing":
                    self.link.symlink_to(self.old)
                code, said = self.python(moves, str(self.link), str(self.new), *([str(self.old)] if before == "deleted during the trial" else []))
                self.assertEqual(code, 125)
                self.assertIn(f"The claude command of this computer now lies in {self.new.parent}. Do not delete that folder before Claude Code is installed again", said)
                self.assertNotIn("ln -sfn", said)

    def test_a_plain_file_behind_a_linked_folder_is_not_linked_to_itself(self):
        self.link.unlink()
        self.link.write_text("#!/bin/sh\n", encoding="utf-8")
        (self.home / "bin").symlink_to(self.link.parent)
        code, said = self.python("os.unlink(sys.argv[1]); os.symlink(sys.argv[2], sys.argv[1])", str(self.link), str(self.new), PATH=f"{self.home / 'bin'}{os.pathsep}{os.defpath}")
        self.assertEqual((code, said.count(f"now lies in {self.new.parent}. Do not delete that folder")), (125, 2))
        self.assertNotIn("ln -sfn", said)

    def test_a_signal_after_the_end_of_the_trial_still_compares_the_link(self):
        for sent in (signal.SIGTERM, signal.SIGINT, signal.SIGQUIT):
            with self.subTest(sent=sent.name):
                self.link.unlink()
                self.link.symlink_to(self.old)
                module, said, looks = script(), io.StringIO(), []
                look = module.targets

                def late(*words, looks=looks, look=look, sent=sent):
                    looks.append(sent)
                    if len(looks) == 2:
                        os.kill(os.getpid(), sent)
                    return look(*words)

                moves = "import os, sys; os.unlink(sys.argv[1]); os.symlink(sys.argv[2], sys.argv[1])"
                with mock.patch.object(module, "targets", late), contextlib.redirect_stderr(said):
                    code = module.main([str(SCRIPT), "--", sys.executable, "-c", moves, str(self.link), str(self.new)], {"PATH": os.defpath}, self.home)
                self.assertEqual(code, 125)
                self.assertIn(str(self.new), said.getvalue())

    def test_a_signal_before_the_start_reaches_the_trial(self):
        for sent in (signal.SIGTERM, signal.SIGINT, signal.SIGQUIT):
            with self.subTest(sent=sent.name):
                module = script()
                start = subprocess.Popen

                def late(*words, sent=sent, start=start, **more):
                    os.kill(os.getpid(), sent)
                    return start(*words, **more)

                with mock.patch.object(module.subprocess, "Popen", late), module.signals_kept() as run:
                    self.assertEqual(run(["sleep", "20"], {}), 128 + sent)

    def test_a_link_behind_the_link_is_watched(self):
        middle = self.home / "current"
        middle.symlink_to(self.old)
        self.link.unlink()
        self.link.symlink_to(middle)
        self.assertEqual(self.python("os.unlink(sys.argv[1]); os.symlink(sys.argv[2], sys.argv[1])", str(middle), str(self.new))[0], 125)


if __name__ == "__main__":
    unittest.main()
