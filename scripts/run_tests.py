import importlib
import json
import os
import re
import resource
import subprocess
import sys
import tempfile
import time
import unittest
from collections import Counter
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

SHARES = {"test_needs.py": 8, "test_mail.py": 5, "test_own_view.py": 4, "test_wall.py": 4, "test_host_tabs.py": 4, "test_home_view.py": 3, "test_route.py": 3, "test_restart.py": 3, "test_host_start.py": 3, "test_host_tab.py": 3, "test_bundle.py": 2, "test_update.py": 2, "test_gate.py": 2, "test_shared.py": 3}
SHARE = "--share"
LIST = "--list"
ONLY = "--only"
ALL = "test*.py"
AT_ONCE = 4
LONGEST = 600
LONG = 20
NAMED = 20
JOB = "STEER_IT_TESTS_JOB"


@dataclass(frozen=True)
class Part:
    name: str
    share: int = 0
    shares: int = 1

    def __str__(self) -> str:
        return self.name if self.shares == 1 else f"{self.name} {self.share + 1}/{self.shares}"


@dataclass(frozen=True)
class Job:
    index: int = 0
    total: int = 1


@dataclass(frozen=True)
class Result:
    part: Part
    passed: bool
    ran: list[str]
    skipped: int
    seconds: float
    output: str
    peak: int | None = None


class OneShare(unittest.TestLoader):
    def __init__(self, share: int, shares: int) -> None:
        super().__init__()
        self.share, self.shares = share, shares

    def discover(self, *words: object, **named: object) -> unittest.TestSuite:
        return unittest.TestSuite(list(_each(super().discover(*words, **named)))[self.share :: self.shares])


class Named(unittest.TextTestResult):
    def __init__(self, *words: object, **named: object) -> None:
        super().__init__(*words, **named)
        self.ran: list[str] = []

    def startTest(self, test: unittest.TestCase) -> None:
        self.ran.append(test.id())
        super().startTest(test)


class Runner(unittest.TextTestRunner):
    resultclass = Named


def _each(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _each(test)
        else:
            yield test


def _process(what: str, *words: object, longest: float = LONGEST) -> tuple[int | None, dict | None, str]:
    with tempfile.TemporaryDirectory() as folder:
        report, output = Path(folder) / "report.json", Path(folder) / "output"
        with output.open("wb") as said:
            command = [sys.executable, "-B", str(Path(__file__).resolve()), what, json.dumps([str(report), *words])]
            try:
                code = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=said, stderr=subprocess.STDOUT, timeout=longest).returncode
            except subprocess.TimeoutExpired:
                code = None
        text = output.read_text(errors="replace")
        try:
            return code, json.loads(report.read_text()), text
        except (OSError, ValueError):
            return code, None, text


def expected(folder: Path, names: Sequence[str]) -> dict[str, list[str]]:
    code, report, output = _process(LIST, str(folder), *names)
    if code != 0 or report is None:
        raise RuntimeError(f"cannot list the tests in {folder}:\n{output}")
    return report["tests"]


def job(said: str) -> Job:
    found = re.fullmatch(r"([0-9]{1,2})/([0-9]{1,2})", said)
    if not found or int(found[1]) >= int(found[2]):
        raise ValueError(f"{JOB} is {said!r}, but must be the number of the job from 0 and the number of all jobs, such as 0/3")
    return Job(int(found[1]), int(found[2]))


def parts(folder: Path, only: Sequence[str] = ()) -> list[Part]:
    names = sorted(only or (place.name for place in folder.glob(ALL)), key=lambda name: (-SHARES.get(name, 1), -(folder / name).stat().st_size, name))
    return [Part(name, share, SHARES.get(name, 1)) for name in names for share in range(SHARES.get(name, 1))]


def run(folder: Path, part: Part, longest: float = LONGEST) -> Result:
    began = time.monotonic()
    code, report, output = _process(SHARE, str(folder), part.name, part.share, part.shares, longest=longest)
    seconds = time.monotonic() - began
    if report is None:
        why = f"no result after {longest:.0f} seconds" if code is None else f"the process ended with code {code} and without a result"
        return Result(part, False, [], 0, seconds, f"{output}\n{why}\n")
    if code != 0 and report["passed"]:
        output += f"\nthe tests passed, and then the process {f'did not end in {longest:.0f} seconds' if code is None else f'ended with code {code}'}\n"
    return Result(part, code == 0 and report["passed"], report["ran"], report["skipped"], seconds, output, report["peak"])


def _some(tests: Counter[str]) -> str:
    names = sorted(tests.elements())
    return ", ".join(names[:NAMED]) + (f" and {len(names) - NAMED} more" if len(names) > NAMED else "")


def _in(todo: Sequence[Part], files: dict[str, list[str]]) -> Counter[str]:
    return Counter(test for part in todo for test in files[part.name][part.share :: part.shares])


def main(folder: Path, only: Sequence[str] = (), mine: Job = Job()) -> int:
    every, workers = parts(folder, only), os.process_cpu_count() or 1
    files = expected(folder, [ALL, *dict.fromkeys(part.name for part in every)])
    listed = Counter(files[ALL]) if not only else _in(every, files)
    given = _in(every, files)
    todo = every[mine.index :: mine.total]
    known = _in(todo, files) if mine.total > 1 else listed
    if only:
        workers = min(workers, AT_ONCE)
    if mine.total > 1:
        print(f"job {mine.index + 1} of {mine.total}, {listed.total()} tests in all jobs", flush=True)
    print(f"{known.total()} tests in {len(todo)} parts, {workers} processes at a time", flush=True)
    results, ran = [], Counter[str]()
    with ThreadPoolExecutor(workers) as pool:
        for result in pool.map(lambda part: run(folder, part), todo):
            results.append(result)
            ran.update(result.ran)
            print(f"{'ok' if result.passed else 'FAILED'} {result.part}: {len(result.ran)} tests in {result.seconds:.1f} s, {_size(result.peak)}{f', {result.skipped} skipped' if result.skipped else ''}", flush=True)
            if not result.passed or result.seconds > LONG:
                print(result.output if not result.passed else result.output[result.output.rfind("Slowest test durations") :], flush=True)
    failed = [str(result.part) for result in results if not result.passed]
    empty = sorted(set(only) - {result.part.name for result in results if result.ran})
    faults = [
        f"failed, or ended without a result: {', '.join(failed)}" if failed else "",
        f"did not run: {_some(known - ran)}" if known - ran else "",
        f"ran, but discovery does not list them: {_some(ran - known)}" if ran - known else "",
        f"in no part of any job: {_some(listed - given)}" if listed - given else "",
        f"in more than one part: {_some(given - listed)}" if given - listed else "",
        f"no test ran in: {', '.join(empty)}" if empty else "",
        "" if known else "there are no tests",
    ]
    for fault in filter(None, faults):
        print(fault, file=sys.stderr)
    if mine.total > 1:
        print("::group::names of the tests that ran", *sorted(ran.elements()), "::endgroup::", sep="\n")
    print(f"{ran.total()} of {known.total()} tests ran, {sum(result.skipped for result in results)} of them skipped, the largest process with a result took {_size(max((result.peak for result in results if result.peak), default=None))}")
    return 1 if any(faults) else 0


def _size(peak: int | None) -> str:
    return "unknown memory" if peak is None else f"{peak} MB"


def _peak() -> int:
    return max(resource.getrusage(who).ru_maxrss for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)) >> 10


def guard(folder: str) -> None:
    if (Path(folder) / "__init__.py").is_file():
        importlib.import_module(Path(folder).name)


def chosen(folder: Path, words: list[str]) -> int:
    files = sorted({Path(word) for word in words})
    strange = [str(file) for file in files if file.parent != folder or not file.match(ALL) or not file.is_file()]
    if strange or not files:
        print(f"not a test file in {folder}: {', '.join(strange)}" if strange else f"name the test files after {ONLY}", file=sys.stderr)
        return 1
    return main(folder, [file.name for file in files])


def start(words: list[str]) -> int:
    if words[:1] == [ONLY]:
        return chosen(Path("tests"), words[1:])
    if words[:1] not in ([LIST], [SHARE]):
        said = os.environ.pop(JOB, "")
        return main(Path(words[0]) if words else Path("tests"), mine=job(said) if said else Job())
    sys.path[0] = os.getcwd()
    report, folder, *named = json.loads(words[1])
    guard(folder)
    if words[0] == LIST:
        told = {"tests": {name: [test.id() for test in _each(unittest.TestLoader().discover(folder, name))] for name in named}}
        passed = True
    else:
        name, share, shares = named
        done = unittest.main(module=None, argv=["unittest", "discover", folder, "-p", name, "--durations", "10"], testLoader=OneShare(share, shares), testRunner=Runner, exit=False).result
        passed = done.wasSuccessful()
        told = {"passed": passed, "ran": done.ran, "skipped": len(done.skipped), "peak": _peak()}
    Path(report).write_text(json.dumps(told))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(start(sys.argv[1:]))
