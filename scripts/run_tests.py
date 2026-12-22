import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

RAN = re.compile(r"^Ran (\d+) tests? in ", re.MULTILINE)
COUNT = "import sys, unittest; print(unittest.TestLoader().discover(sys.argv[1]).countTestCases())"
LONGEST = 900
SLOWEST = "10"


@dataclass(frozen=True)
class Part:
    name: str
    code: int
    ran: int | None
    seconds: float
    output: str

    @property
    def passed(self) -> bool:
        return self.code == 0 and self.ran is not None


def expected(folder: Path) -> int:
    found = subprocess.run([sys.executable, "-B", "-c", COUNT, str(folder)], capture_output=True, text=True, errors="replace")
    last = found.stdout.split()[-1:]
    if found.returncode != 0 or not last or not last[0].isdigit():
        raise RuntimeError(f"cannot count the tests in {folder}:\n{found.stdout}{found.stderr}")
    return int(last[0])


def run(folder: Path, name: str, longest: float = LONGEST) -> Part:
    began = time.monotonic()
    command = [sys.executable, "-B", "-m", "unittest", "discover", str(folder), "-p", name, "--durations", SLOWEST]
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=longest)
        code, output = done.returncode, done.stdout
    except subprocess.TimeoutExpired as late:
        code, output = 1, f"{(late.stdout or b'').decode(errors='replace')}\nno result after {longest:.0f} seconds\n"
    ran = RAN.findall(output)
    return Part(name, code, int(ran[-1]) if ran else None, time.monotonic() - began, output)


def main(argv: list[str]) -> int:
    folder = Path(argv[0]) if argv else Path("tests")
    count = expected(folder)
    names = sorted((place.name for place in folder.glob("test*.py")), key=lambda name: -(folder / name).stat().st_size)
    workers = os.process_cpu_count() or 1
    print(f"{count} tests in {len(names)} files, {workers} processes at a time", flush=True)
    parts = []
    with ThreadPoolExecutor(workers) as pool:
        for part in pool.map(lambda name: run(folder, name), names):
            parts.append(part)
            print(f"{'ok' if part.passed else 'FAILED'} {part.name}: {part.ran} tests in {part.seconds:.1f} s", flush=True)
            if not part.passed:
                print(part.output, flush=True)
    failed = [part.name for part in parts if not part.passed]
    ran = sum(part.ran or 0 for part in parts)
    if failed:
        print(f"failed, or ended without a result: {', '.join(failed)}", file=sys.stderr)
    if ran != count:
        print(f"{ran} tests ran, and {count} were found", file=sys.stderr)
    print(f"{ran} of {count} tests ran")
    return 1 if failed or ran != count else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
