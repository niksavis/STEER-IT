import gc
import mmap
import resource
import sys
import unittest
from functools import wraps

MOST = 2 << 30
SPARE = 64 << 20
ROOM = 512 << 20
WHY = "This process passed the memory limit of a test run, {size} MB (tests/process_memory.py). Look for a list or a loop that has no end."
_spare: list[mmap.mmap] = []
_given: list[bool] = []
_before: dict[int, set[str]] = {}


def limit(most: int = MOST) -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_DATA)
    sizes = [size for size in (soft, hard, most) if size != resource.RLIM_INFINITY]
    resource.setrlimit(resource.RLIMIT_DATA, (min(sizes), hard))


def explain() -> None:
    for name in ("addError", "addSubTest"):
        setattr(unittest.TestResult, name, _with_the_reason(getattr(unittest.TestResult, name)))
    unittest.TestResult.startTest = _started(unittest.TestResult.startTest)
    unittest.TestResult.stopTest = _stopped(unittest.TestResult.stopTest)
    _keep_spare_memory()
    seen = sys.monitoring
    tool = next(number for number in range(6) if seen.get_tool(number) is None)
    seen.use_tool_id(tool, __name__)
    seen.register_callback(tool, seen.events.RAISE, _give_spare_memory)
    seen.set_events(tool, seen.events.RAISE)


def _map(size: int) -> mmap.mmap | None:
    try:
        return mmap.mmap(-1, size, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
    except OSError:
        return None


def _keep_spare_memory() -> None:
    if spare := _map(SPARE):
        _spare.append(spare)


def _make_room() -> None:
    gc.collect()
    if room := _map(ROOM):
        room.close()
    else:
        soft, hard = resource.getrlimit(resource.RLIMIT_DATA)
        resource.setrlimit(resource.RLIMIT_DATA, (soft + ROOM if hard == resource.RLIM_INFINITY else min(soft + ROOM, hard), hard))


def _give_spare_memory(code, offset, error) -> None:
    if _spare and isinstance(error, MemoryError):
        _spare.pop().close()
        _given.append(True)


def _started(start):
    @wraps(start)
    def started(result, test):
        if _given:
            _given.clear()
            _make_room()
            _keep_spare_memory()
        _before[id(test)] = set(vars(test))
        return start(result, test)

    return started


def _stopped(stop):
    @wraps(stop)
    def stopped(result, test):
        before = _before.pop(id(test), set())
        if _given:
            for name in set(vars(test)) - before:
                delattr(test, name)
        return stop(result, test)

    return stopped


def _ran_out(error: BaseException) -> bool:
    seen: set[int] = set()
    look: list[BaseException | None] = [error]
    while look:
        each = look.pop()
        if isinstance(each, MemoryError):
            return True
        if each and id(each) not in seen:
            seen.add(id(each))
            look += [each.__cause__, each.__context__, *(each.exceptions if isinstance(each, BaseExceptionGroup) else ())]
    return False


def _with_the_reason(add):
    @wraps(add)
    def told(result, *words):
        if words[-1] and _ran_out(error := words[-1][1]):
            error.add_note(WHY.format(size=resource.getrlimit(resource.RLIMIT_DATA)[0] >> 20))
        return add(result, *words)

    return told
