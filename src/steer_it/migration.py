import contextlib
import os
from pathlib import Path

from steer_it import beside

LEGACY = "steerly"


def data_folder(base: Path) -> Path:
    current = base / "steer-it"
    previous = base / LEGACY
    if current.exists() or current.is_symlink() or not previous.is_dir():
        return current
    try:
        previous.rename(current)
    except OSError:
        return current if current.exists() else previous
    with contextlib.suppress(FileExistsError):
        previous.symlink_to(current.name, target_is_directory=True)
    return current


def config_folder() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and not os.path.lexists(base / "steer-it") and _in_use(Path(runtime) / "steerly-verifier") and (base / LEGACY).is_dir():
        return beside.own(base / LEGACY)
    return beside.own(data_folder(base))


def _in_use(folder: Path) -> bool:
    return (folder / "socket").is_socket() or (folder.is_dir() and not os.access(folder, os.W_OK))


def verifier_folder(base: Path) -> Path:
    current = base / "steer-it-verifier"
    previous = base / "steerly-verifier"
    return previous if not current.exists() and (previous / "socket").is_socket() else current


def up_file() -> str:
    current = "steer-it.toml"
    previous = "steerly.toml"
    return previous if not Path(current).exists() and Path(previous).is_file() else current
