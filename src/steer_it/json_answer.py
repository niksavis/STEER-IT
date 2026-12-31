import argparse
import contextlib
import io
import itertools
import json
import os
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import TextIO

from steer_it.session import LOOK, OnlyPerson, SourceError, WrongUse

JSON_VERSION = 1
OPTION = "--json"
WRONG_USE = 2
OF_A_SESSION = ("start", "restart")
OF_THE_LIST = ("restart", "stop", "attach", "move", "set-aside", "send", "mail send")


class Asks(OnlyPerson):
    reason = "asks-a-question"


class OpensHere(OnlyPerson):
    reason = "opens-in-this-window"


class NotReady(SourceError):
    reason = "not-ready"


class Unsure(SourceError):
    reason = "unsure"
    next_step = LOOK


REASONS = tuple(kind.reason for kind in (OnlyPerson, Asks, OpensHere, NotReady, WrongUse, Unsure, SourceError))


@dataclass
class _Kept:
    refused: SourceError | None = None
    name: str | None = None
    id: str | None = None
    after: Callable[[], None] | None = None
    also: dict[str, object] = field(default_factory=dict)


_kept: _Kept | None = None
_commands: set[str] = set()


def add(command: argparse.ArgumentParser) -> None:
    name = command.prog.partition(" ")[2]
    _commands.add(name)
    command.add_argument(
        OPTION, dest="answers", action="store_const", const=name, default=argparse.SUPPRESS,
        help="print one JSON line with what the command said and if it was done; a command that asks a question or opens in this window refuses then",
    )


def parsed(parser: argparse.ArgumentParser) -> argparse.Namespace:
    words = list(itertools.takewhile(lambda word: word != "--", sys.argv[1:]))
    names = [word for word in words if word != OPTION]
    command = max((each for each in _commands if names[: len(each.split())] == each.split()), key=len, default="") if OPTION in words else ""
    if not command:
        return parser.parse_args()
    errors = io.StringIO()
    try:
        with contextlib.redirect_stderr(errors):
            arguments = parser.parse_args()
        return argparse.Namespace(**vars(arguments) | ({"answers": command} if "answers" in arguments else {}))
    except SystemExit as end:
        if end.code == WRONG_USE:
            _print(command, WRONG_USE, [], errors.getvalue().splitlines(), _Kept(WrongUse()))
        else:
            sys.stderr.write(errors.getvalue())
        raise


def give(command: str, work: Callable[[], int]) -> int:
    global _kept
    kept = _kept = _Kept()
    with _file() as said, _file() as errors:
        try:
            with _into(said, errors):
                code = _ended(work, kept)
        finally:
            _kept = None
        _print(command, code, _lines(said), _lines(errors), kept)
    if kept.after:
        try:
            kept.after()
        except (SourceError, OSError) as error:
            tell(error if isinstance(error, SourceError) else SourceError(error.strerror or type(error).__name__), before="the answer is printed, but the step after it failed: ")
    return code


def when_printed(step: Callable[[], None]) -> None:
    if _kept is None:
        step()
    else:
        _kept.after = step


def tell(error: Exception, more: str = "", before: str = "") -> int:
    print(f"steer: {before}{error}{more}", file=sys.stderr)
    if _kept is not None and _kept.refused is None:
        _kept.refused = error if isinstance(error, SourceError) else SourceError()
    return 1


def found(name: str | None, session: str | None) -> None:
    if _kept is not None:
        _kept.name, _kept.id = name, session


def also(name: str, value: object) -> None:
    if _kept is not None:
        _kept.also[name] = value


def asked() -> bool:
    return _kept is not None


def no_question() -> None:
    if _kept is not None:
        raise Asks(f"this command asks a person a question, and with {OPTION} nobody can answer it. Nothing changed. A person can run it in a terminal without {OPTION}")


def opens_here(next_step: str = "") -> None:
    if _kept is not None:
        raise OpensHere(f"this opens in the window where the command runs, so it does not work with {OPTION}. Nothing changed. Run it in a terminal without {OPTION}", next_step=next_step)


def _ended(work: Callable[[], int], kept: _Kept) -> int:
    try:
        return work()
    except SystemExit as end:
        if end.code is None or isinstance(end.code, int):
            return end.code or 0
        print(end.code, file=sys.stderr)
    except Exception:
        traceback.print_exc()
        kept.refused = Unsure()
    return 1


def _file() -> TextIO:
    return tempfile.TemporaryFile("w+", buffering=1, encoding="utf-8", errors="backslashreplace", newline="")


@contextlib.contextmanager
def _into(said: TextIO, errors: TextIO) -> Iterator[None]:
    sys.stdout.flush()
    sys.stderr.flush()
    before = [(os.dup(number), number) for number in (1, 2)]
    try:
        os.dup2(said.fileno(), 1)
        os.dup2(errors.fileno(), 2)
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(errors):
            yield
    finally:
        for own, number in before:
            os.dup2(own, number)
            os.close(own)


def _lines(kept: TextIO) -> list[str]:
    kept.seek(0)
    return kept.read().splitlines()


def _next(command: str, why: SourceError) -> str:
    return why.next_step or (LOOK if command in OF_THE_LIST and not isinstance(why, WrongUse) else f"steer {command} --help")


def _print(command: str, code: int, said: list[str], errors: list[str], kept: _Kept) -> None:
    why = (kept.refused or SourceError()) if code else None
    answer = {
        "version": JSON_VERSION, "command": command, "done": code == 0, "exit": code,
        "refused": why.reason if why else None, "next": _next(command, why) if why else None,
        **({"name": kept.name, "id": kept.id} if command in OF_A_SESSION else {}),
        **kept.also,
        "said": said, "errors": errors,
    }
    print(json.dumps(answer), flush=True)
