import importlib.metadata
import os
from pathlib import Path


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
