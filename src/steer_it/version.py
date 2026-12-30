import functools
import importlib.metadata
import math
import os
import re
from pathlib import Path

VERSION = re.compile(r"(?P<release>[0-9]+(?:\.[0-9]+)*)(?:(?P<step>a|b|rc)(?P<count>[0-9]+))?(?:\.post(?P<post>[0-9]+))?(?:\.dev(?P<dev>[0-9]+))?")


def number() -> str | None:
    try:
        names = os.listdir(Path(__file__).parent.parent)
    except OSError:
        names = []
    own = [name.removeprefix("steer_it-").removesuffix(".dist-info") for name in names if name.startswith("steer_it-") and name.endswith(".dist-info")]
    if len(own) == 1:
        return own[0]
    try:
        return importlib.metadata.version("steer-it")
    except importlib.metadata.PackageNotFoundError:
        return None


@functools.cache
def running() -> str | None:
    return number()


def order(number: str) -> tuple[tuple[int, ...], tuple[str, int], int, float]:
    found = VERSION.match(number)
    if not found:
        return (), ("", 0), 0, 0
    step, count, post, dev = found["step"], found["count"], found["post"], found["dev"]
    early = "" if dev and not post else "z"
    return tuple(int(part) for part in found["release"].split(".")), (step or early, int(count or 0)), int(post or -1), int(dev) if dev else math.inf
