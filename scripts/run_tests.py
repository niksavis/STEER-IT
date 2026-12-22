import json
import os
import re
import subprocess
import sys
import time
import unittest
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
SKIPPED = re.compile(r"^(?:OK|FAILED) \(.*?skipped=(\d+)", re.MULTILINE)
SHARES = {"test_needs.py": 6}
SHARE = "--share"
COUNT = "--count"
LONGEST = 600
LONG = 20


@dataclass(frozen=True)
class Part:
    name: str
    share: int = 0
    shares: int = 1

    def __str__(self) -> str:
        return self.name if self.shares == 1 else f"{self.name} {self.share + 1}/{self.shares}"


@dataclass(frozen=True)
class Result:
    part: Part
    code: int
    ran: int | None
    seconds: float
    output: str

    @property
    def skipped(self) -> int:
        return int(found[-1]) if (found := SKIPPED.findall(self.output)) else 0

    @property
    def passed(self) -> bool:
        return self.code == 0 and self.ran is not None


class OneShare(unittest.TestLoader):
    def __init__(self, share: int, shares: int) -> None:
        super().__init__()
        self.share, self.shares = share, shares

    def discover(self, *words: object, **named: object) -> unittest.TestSuite:
        return unittest.TestSuite([*list(_each(super().discover(*words, **named)))[self.share :: self.shares], unittest.FunctionTestCase(planted)])


def planted() -> None:
    raise AssertionError("planted")


def _each(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _each(test)
        else:
            yield test


def _own(*words: str) -> list[str]:
    return [sys.executable, "-B", str(Path(__file__).resolve()), *words]


def expected(folder: Path) -> int:
    found = subprocess.run(_own(COUNT, str(folder)), capture_output=True, text=True, errors="replace")
    last = found.stdout.split()[-1:]
    if found.returncode != 0 or not last or not last[0].isdigit():
        raise RuntimeError(f"cannot count the tests in {folder}:\n{found.stdout}{found.stderr}")
    return int(last[0])


def parts(folder: Path) -> list[Part]:
    names = sorted((place.name for place in folder.glob("test*.py")), key=lambda name: (-SHARES.get(name, 1), -(folder / name).stat().st_size))
    return [Part(name, share, SHARES.get(name, 1)) for name in names for share in range(SHARES.get(name, 1))]


def run(folder: Path, part: Part, longest: float = LONGEST) -> Result:
    began = time.monotonic()
    command = _own(SHARE, json.dumps([str(folder), part.name, part.share, part.shares]))
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=longest)
        code, output = done.returncode, done.stdout
    except subprocess.TimeoutExpired as late:
        said = late.stdout or b""
        code, output = 1, f"{said if isinstance(said, str) else said.decode(errors='replace')}\nno result after {longest:.0f} seconds\n"
    ran = RAN.findall(output)
    return Result(part, code, int(ran[-1]) if ran else None, time.monotonic() - began, output)


def main(folder: Path) -> int:
    count = expected(folder)
    todo, workers = parts(folder), os.process_cpu_count() or 1
    print(f"{count} tests in {len(todo)} parts, {workers} processes at a time", flush=True)
    results = []
    with ThreadPoolExecutor(workers) as pool:
        for result in pool.map(lambda part: run(folder, part), todo):
            results.append(result)
            print(f"{'ok' if result.passed else 'FAILED'} {result.part}: {result.ran} tests in {result.seconds:.1f} s{f', {result.skipped} skipped' if result.skipped else ''}", flush=True)
            if not result.passed or result.seconds > LONG:
                print(result.output if not result.passed else result.output[result.output.rfind("Slowest test durations") :], flush=True)
    failed = [str(result.part) for result in results if not result.passed]
    ran = sum(result.ran or 0 for result in results)
    if failed:
        print(f"failed, or ended without a result: {', '.join(failed)}", file=sys.stderr)
    if ran != count:
        print(f"{ran} tests ran, and {count} were found", file=sys.stderr)
    print(f"{ran} of {count} tests ran, {sum(result.skipped for result in results)} of them skipped")
    return 1 if failed or ran != count else 0


def start(words: list[str]) -> int:
    if words[:1] == [COUNT]:
        sys.path[0] = os.getcwd()
        print(unittest.TestLoader().discover(words[1]).countTestCases())
        return 0
    if words[:1] == [SHARE]:
        sys.path[0] = os.getcwd()
        folder, name, share, shares = json.loads(words[1])
        unittest.main(module=None, argv=["unittest", "discover", folder, "-p", name, "--durations", "10"], testLoader=OneShare(share, shares))
    return main(Path(words[0]) if words else Path("tests"))


if __name__ == "__main__":
    sys.exit(start(sys.argv[1:]))
