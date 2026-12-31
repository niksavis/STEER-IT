import contextlib
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_tests

PASSES = "self.assertTrue(True)"
GOOD = f"import os\nimport time\nimport unittest\n\n\nclass Good(unittest.TestCase):\n    def test_one(self):\n        {PASSES}\n\n    def test_two(self):\n        {PASSES}\n"
UNREADABLE = "import nothing_with_this_name\n"
FEWER = GOOD + "\n\ndef setUpModule():\n    raise unittest.SkipTest('left out')\n"


def second(text):
    first, last = GOOD.rsplit(PASSES, 1)
    return first + text + last


class RunTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.names = [f"test_part_{number}.py" for number in range(3)]
        for name in self.names:
            (self.folder / name).write_text(GOOD)
        self.enterContext(mock.patch.dict(run_tests.SHARES, {self.names[0]: 2}, clear=True))

    def result(self):
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
            return run_tests.main(self.folder), said.getvalue()

    def test_all_tests_run_once_and_pass(self):
        code, said = self.result()
        self.assertEqual(code, 0, said)
        self.assertIn("6 of 6 tests ran, 0 of them skipped", said)
        self.assertEqual(said.count(": 1 tests in"), 2)
        self.assertEqual(said.count(": 2 tests in"), 2)

    def test_one_fault_in_any_process_fails_the_run_and_is_shown(self):
        fails, ends = "self.fail('planted')", "os._exit(0)"
        faults = {
            "the first test fails": (GOOD.replace(PASSES, fails, 1), "planted"),
            "the second test fails": (second(fails), "planted"),
            "the first process ends without a result": (GOOD.replace(PASSES, ends, 1), "ended with code 0 and without a result"),
            "the second process ends without a result": (second(f"print('Ran 2 tests in 0.1s', flush=True) or {ends}"), "ended with code 0 and without a result"),
            "a failure that the end of the process hides": ("import atexit\n" + second(f"atexit.register(os._exit, 0) and {fails}"), "planted"),
            "the process ends with another code after its tests": ("import atexit\n" + second("atexit.register(os._exit, 3)"), "the tests passed, and then the process ended with code 3"),
            "the file cannot be read": (UNREADABLE, "nothing_with_this_name"),
            "the tests do not run": (FEWER, "did not run: "),
        }
        for name in self.names:
            for fault, (text, shown) in faults.items():
                with self.subTest(fault, name=name):
                    (self.folder / name).write_text(text)
                    code, said = self.result()
                    self.assertEqual(code, 1, said)
                    self.assertIn(shown, said)
            (self.folder / name).write_text(GOOD)

    def test_a_part_without_a_result_has_no_memory_and_the_others_have(self):
        ends, passes = self.names[1:]
        (self.folder / ends).write_text(GOOD.replace(PASSES, "os._exit(0)", 1))
        code, said = self.result()
        self.assertEqual(code, 1, said)
        self.assertRegex(said, rf"(?m)^FAILED {ends}: 0 tests in .* s, unknown memory$")
        self.assertRegex(said, rf"(?m)^ok {passes}: 2 tests in .* s, \d+ MB$")

    def test_a_part_that_is_left_out_fails_the_run(self):
        todo = run_tests.parts(self.folder)
        self.assertEqual(len(todo), 4)
        for gone in todo:
            with self.subTest(str(gone)), mock.patch.object(run_tests, "parts", return_value=[part for part in todo if part != gone]):
                code, said = self.result()
                self.assertEqual(code, 1, said)
                self.assertIn(f"did not run: {gone.name.removesuffix('.py')}.Good.test_", said)

    def test_a_lost_test_and_a_second_run_of_another_do_not_cancel(self):
        inner = self.folder / "inner"
        inner.mkdir()
        (inner / "__init__.py").write_text(GOOD)
        (inner / "test_lost.py").write_text(GOOD.replace(PASSES, "self.fail('planted')"))
        code, said = self.result()
        self.assertEqual(code, 1, said)
        self.assertIn("did not run: inner.test_lost.Good.test_one, inner.test_lost.Good.test_two", said)
        self.assertIn("discovery does not list them: inner.Good.test_one", said)

    def test_a_folder_without_tests_fails(self):
        for name in self.names:
            (self.folder / name).unlink()
        code, said = self.result()
        self.assertEqual(code, 1, said)
        self.assertIn("there are no tests", said)

    def test_text_and_children_of_a_passing_test_change_nothing(self):
        child = "import subprocess; print('Ran 5 tests in 1s'); subprocess.Popen(['sleep', '5'])"
        (self.folder / self.names[1]).write_text(GOOD.replace(PASSES, child, 1))
        began = time.monotonic()
        code, said = self.result()
        self.assertEqual(code, 0, said)
        self.assertLess(time.monotonic() - began, 5)

    def test_a_skipped_test_is_counted_and_named(self):
        (self.folder / self.names[1]).write_text(second("self.skipTest('not here')"))
        code, said = self.result()
        self.assertEqual(code, 0, said)
        self.assertIn(f"ok {self.names[1]}: 2 tests in", said)
        self.assertIn("6 of 6 tests ran, 1 of them skipped", said)

    def test_a_process_that_does_not_end_fails(self):
        (self.folder / self.names[1]).write_text(second("time.sleep(60)"))
        result = run_tests.run(self.folder, run_tests.Part(self.names[1]), 1)
        self.assertFalse(result.passed)
        self.assertIn("no result after 1 seconds", result.output)

    def test_a_process_that_does_not_end_after_its_tests_fails_and_says_so(self):
        (self.folder / self.names[1]).write_text(GOOD.replace(PASSES, "__import__('threading').Thread(target=time.sleep, args=(60,)).start()", 1))
        result = run_tests.run(self.folder, run_tests.Part(self.names[1]), 2)
        self.assertFalse(result.passed)
        self.assertIn("the tests passed, and then the process did not end in 2 seconds", result.output)

    def test_the_program_ends_with_the_code_of_the_result(self):
        for text, code in ((GOOD, 0), (second("self.fail()"), 1)):
            with self.subTest(code=code):
                (self.folder / self.names[1]).write_text(text)
                self.assertEqual(subprocess.run([sys.executable, "-B", run_tests.__file__, str(self.folder)], capture_output=True).returncode, code)

    def only(self, *words):
        with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
            return run_tests.chosen(self.folder, [str(word) for word in words]), said.getvalue()

    def test_the_named_files_run_once_and_no_other(self):
        (self.folder / self.names[1]).write_text(UNREADABLE)
        code, said = self.only(self.folder / self.names[0], self.folder / self.names[2], self.folder / self.names[0])
        self.assertEqual(code, 0, said)
        self.assertIn("4 of 4 tests ran, 0 of them skipped", said)
        self.assertNotIn(self.names[1], said)

    def test_a_fault_in_a_named_file_fails_the_run(self):
        for fault in (GOOD.replace(PASSES, "self.fail('planted')", 1), UNREADABLE, FEWER):
            with self.subTest(fault):
                (self.folder / self.names[1]).write_text(fault)
                self.assertEqual(self.only(self.folder / self.names[1])[0], 1)

    def test_a_named_file_without_a_test_fails_the_run(self):
        for name, text in (("test-no-module.py", GOOD.replace(PASSES, "self.fail('planted')")), ("test_nothing.py", "plum = 1\n")):
            with self.subTest(name):
                (self.folder / name).write_text(text)
                code, said = self.only(self.folder / self.names[0], self.folder / name)
                self.assertEqual(code, 1)
                self.assertIn(f"no test ran in: {name}\n", said)

    def test_named_files_never_use_more_than_four_processes(self):
        with mock.patch("os.process_cpu_count", return_value=32):
            self.assertIn("4 processes at a time", self.only(self.folder / self.names[0])[1])
        with mock.patch("os.process_cpu_count", return_value=2):
            self.assertIn("2 processes at a time", self.only(self.folder / self.names[0])[1])

    def test_a_word_that_is_no_test_file_of_the_folder_runs_nothing(self):
        (self.folder / "helper.py").write_text(GOOD)
        for word in (self.folder / "test_gone.py", self.folder / "helper.py", self.names[0], self.folder / "deeper" / self.names[0], "--list"):
            with self.subTest(word):
                code, said = self.only(self.folder / self.names[1], word)
                self.assertEqual(code, 1)
                self.assertIn(f"not a test file in {self.folder}: {word}", said)
                self.assertNotIn("processes at a time", said)
        self.assertEqual(self.only()[0], 1)

    def test_the_gate_runs_this_program(self):
        listed = (Path(__file__).resolve().parents[1] / "basicly.toml").read_text()
        self.assertIn('"scripts/run_tests.py"]\nmodes = ["full"]', listed)

    def job(self, said):
        done = subprocess.run([sys.executable, "-B", run_tests.__file__, str(self.folder)], capture_output=True, text=True, env=os.environ | {run_tests.JOB: said}, check=False)
        return done.returncode, done.stdout, done.stderr

    def test_the_jobs_together_run_each_test_once(self):
        self.enterContext(mock.patch.dict(run_tests.SHARES, dict.fromkeys(self.names, 2)))
        whole = Counter(run_tests.expected(self.folder, [run_tests.ALL])[run_tests.ALL])
        for total in (1, 2, 3, 4, 5, 6):
            with self.subTest(total=total):
                ran = Counter()
                for index in range(total):
                    todo = run_tests.parts(self.folder)[index::total]
                    with contextlib.redirect_stdout(io.StringIO()) as said:
                        self.assertEqual(run_tests.main(self.folder, mine=run_tests.Job(index, total)), 0, said.getvalue())
                    files = run_tests.expected(self.folder, [part.name for part in todo])
                    ran.update(run_tests._in(todo, files))
                    if total > 1:
                        self.assertEqual(said.getvalue().split("tests that ran\n")[1].split("\n::endgroup::")[0].splitlines(), sorted(run_tests._in(todo, files).elements()))
                self.assertEqual(ran, whole)

    def test_the_order_in_which_a_computer_lists_the_files_changes_no_job(self):
        sizes = {(self.folder / name).stat().st_size for name in self.names}
        self.assertEqual(len(sizes), 1)
        listed = [self.folder / name for name in self.names]
        orders = []
        for given in (listed, listed[::-1]):
            with mock.patch.object(run_tests.Path, "glob", return_value=iter(given)):
                orders.append(run_tests.parts(self.folder))
        self.assertEqual(*orders)

    def test_a_job_fails_for_its_own_red_test_and_names_only_its_own_tests(self):
        (self.folder / self.names[2]).write_text(second("self.fail('planted')"))
        for index in range(3):
            own = any(part.name == self.names[2] for part in run_tests.parts(self.folder)[index::3])
            with self.subTest(index=index), contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
                self.assertEqual(run_tests.main(self.folder, mine=run_tests.Job(index, 3)), int(own))
                self.assertEqual("planted" in said.getvalue(), own)
        self.assertEqual(sorted(self.job(f"{index}/3")[0] for index in range(3)), [0, 0, 1])

    def test_a_test_in_no_part_or_in_two_parts_fails_each_job(self):
        todo = run_tests.parts(self.folder)
        for fault, wrong, shown in (("none", todo[1:], "in no part of any job: "), ("two", [*todo, todo[0]], "in more than one part: ")):
            for index in range(3):
                with self.subTest(fault, job=index), mock.patch.object(run_tests, "parts", return_value=wrong):
                    with contextlib.redirect_stdout(io.StringIO()) as said, contextlib.redirect_stderr(said):
                        code = run_tests.main(self.folder, mine=run_tests.Job(index, 3))
                    self.assertEqual(code, 1)
                    self.assertIn(shown + todo[0].name.removesuffix(".py"), said.getvalue())

    def test_a_job_without_a_test_fails(self):
        code, _, wrong = self.job("7/8")
        self.assertEqual(code, 1)
        self.assertIn("there are no tests", wrong)

    def test_a_wrong_number_of_a_job_runs_no_test(self):
        for said in ("3/3", "1", "a/3", "1/", "/3", "-1/3", "0/0", " 0/3"):
            with self.subTest(said):
                code, told, wrong = self.job(said)
                self.assertNotEqual(code, 0)
                self.assertNotIn("processes at a time", told)
                self.assertIn(run_tests.JOB, wrong)

    def test_the_test_processes_do_not_get_the_number_of_the_job(self):
        (self.folder / self.names[0]).write_text(GOOD.replace(PASSES, f"self.assertNotIn({run_tests.JOB!r}, os.environ)"))
        self.assertEqual([self.job(f"{index}/2")[0] for index in range(2)], [0, 0])

    def test_the_last_job_is_green_only_when_all_others_are(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "basicly-gates.yml").read_text()
        tests, _, last = workflow.partition("\n  tests:\n")[2].partition("\n  gates:\n")
        last = last.partition("\n  overload:\n")[0]
        self.assertIn(f"{run_tests.JOB}: ${{{{ strategy.job-index }}}}/${{{{ strategy.job-total }}}}", tests)
        self.assertNotIn("continue-on-error", workflow)
        self.assertIn("needs: [checks, tests]\n    if: always()\n", last)
        self.assertIn("RESULTS: ${{ join(needs.*.result, ' ') }}", last)
        script = "\n".join(line.strip() for line in last.partition("run: |\n")[2].splitlines())
        for results in ("success success", "success failure", "failure success", "success cancelled", "success skipped", "skipped success", "success", ""):
            with self.subTest(results):
                self.assertEqual(subprocess.run(["bash", "-e", "-c", script], env=os.environ | {"RESULTS": results}, capture_output=True, check=False).returncode == 0, results == "success success")
