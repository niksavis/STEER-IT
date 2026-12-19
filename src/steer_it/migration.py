import contextlib
import os
from pathlib import Path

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
    if runtime and (Path(runtime) / "steerly-verifier" / "socket").is_socket() and (base / LEGACY).is_dir():
        return base / LEGACY
    return data_folder(base)


def verifier_folder(base: Path) -> Path:
    current = base / "steer-it-verifier"
    previous = base / "steerly-verifier"
    return previous if not current.exists() and (previous / "socket").is_socket() else current


def up_file() -> str:
    current = "steer-it.toml"
    previous = "steerly.toml"
    return previous if not Path(current).exists() and Path(previous).is_file() else current
