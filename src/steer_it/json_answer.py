import argparse
import json
import os
import sys
import tempfile
import traceback
from collections.abc import Callable
from typing import BinaryIO

JSON_VERSION = 1
FAILED = 1


def add(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--json", dest="answers", action="store_const", const=command.prog.partition(" ")[2], default=argparse.SUPPRESS,
        help="print one JSON line with what the command said and if it was done; a command that asks a question refuses then",
    )


def give(command: str, work: Callable[[], int]) -> int:
    sys.stdout.flush()
    sys.stderr.flush()
    with tempfile.TemporaryFile() as said, tempfile.TemporaryFile() as errors:
        if (child := os.fork()) == 0:
            _work(work, said, errors)
        code = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
        print(json.dumps({"version": JSON_VERSION, "command": command, "done": code == 0, "exit": code, "said": _lines(said), "errors": _lines(errors)}))
    return code if code >= 0 else FAILED


def _work(work: Callable[[], int], said: BinaryIO, errors: BinaryIO) -> None:
    code = FAILED
    try:
        with open(os.devnull, "rb") as nothing:
            for number, stream in enumerate((nothing, said, errors)):
                os.dup2(stream.fileno(), number)
        code = work()
    except SystemExit as end:
        code = end.code if isinstance(end.code, int) else FAILED if end.code else 0
    except BaseException:
        traceback.print_exc()
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)


def _lines(kept: BinaryIO) -> list[str]:
    kept.seek(0)
    return kept.read().decode("utf-8", "replace").splitlines()
