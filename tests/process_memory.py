import resource
import unittest
from functools import wraps

MOST = 2 << 30
WHY = "This process passed the memory limit of a test run, {size} MB (tests/process_memory.py). Look for a list or a loop that has no end."


def limit(most: int = MOST) -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_DATA)
    sizes = [size for size in (soft, hard, most) if size != resource.RLIM_INFINITY]
    resource.setrlimit(resource.RLIMIT_DATA, (min(sizes), hard))


def explain() -> None:
    for name in ("addError", "addSubTest"):
        setattr(unittest.TestResult, name, _with_the_reason(getattr(unittest.TestResult, name)))


def _with_the_reason(add):
    @wraps(add)
    def told(result, *words):
        if words[-1] and isinstance(error := words[-1][1], MemoryError):
            error.add_note(WHY.format(size=resource.getrlimit(resource.RLIMIT_DATA)[0] >> 20))
        return add(result, *words)

    return told
