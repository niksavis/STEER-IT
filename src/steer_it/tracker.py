import json
import os
import subprocess
import sys
from pathlib import Path

from steer_it.session import SourceError, private, state_folder

SECONDS = 20
AGENTS = ("CLAUDECODE", "CODEX_THREAD_ID", "COPILOT_AGENT_SESSION_ID")
MEANS = "Codex and Copilot can read and write the records of every project in this vault, when they start in this repository."
CONFIG = ".basicly-tracker.toml"
COMMAND = ("basicly", "tracker", "describe", "--json", "--vault-folder")


def vaults() -> Path:
    given = os.environ.get("XDG_STATE_HOME", "")
    base = Path(given) if given.startswith("/") else Path.home() / ".local" / "state"
    return Path(os.environ.get("BASICLY_TRACKER_STATE") or base / "basicly-tracker") / "vaults"


def opened() -> Path | None:
    allowed = _allowed()
    if not allowed:
        return None
    try:
        folder, repository = _here(), _repository()
    except SourceError:
        return None
    return folder if allowed.get(repository) == str(folder) and folder.is_dir() and _committed() else None


def rules(access: str) -> dict[str, str]:
    if not vaults().is_dir():
        return {}
    vault = opened()
    return {str(vaults()): "deny"} | ({str(vault): access} if vault else {})


def show() -> int:
    return _print(lambda: "\n".join(f"{vault} for {repository}" for repository, vault in _allowed().items()) or "No vault is open. Codex and Copilot cannot read the tracker.")


def allow() -> int:
    return _print(_allow)


def close() -> int:
    return _print(_close)


def _print(action) -> int:
    try:
        print(action())
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def _allow() -> str:
    if not sys.stdin.isatty() or any(variable in os.environ for variable in AGENTS):
        raise SourceError("only a person in a terminal can open a vault. Run it there yourself: steer tracker allow")
    folder = _here()
    if not _committed():
        raise SourceError(f"{CONFIG} differs from the last commit. Check it and commit it first.")
    if not folder.is_dir():
        raise SourceError("the vault is not on this computer yet. Run this first: basicly tracker ready")
    _save(_allowed() | {_repository(): str(folder)})
    return f"Open: {folder}\n{MEANS}\nClose it again: steer tracker close"


def _close() -> str:
    repository = _repository()
    _save({other: vault for other, vault in _allowed().items() if other != repository})
    return "Closed for this repository. The command steer tracker lists the vaults that are still open."


def _here() -> Path:
    try:
        result = subprocess.run(COMMAND, capture_output=True, text=True, timeout=SECONDS, stdin=subprocess.DEVNULL)
        folder = Path(json.loads(result.stdout)["folder"])
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SourceError(f"basicly gives no answer: {error}") from None
    except (ValueError, KeyError, TypeError):
        reason = (result.stderr.strip().splitlines() or ["no reason given"])[-1]
        raise SourceError(f"basicly names no vault folder here. It needs version 0.60.0 or newer. It says: {reason}") from None
    if folder.parent != vaults():
        raise SourceError(f"basicly names a folder outside {vaults()}")
    return folder


def _repository() -> str:
    place = _place()
    folder = _git(place, "rev-parse", "--path-format=absolute", "--git-common-dir") if place else None
    if not folder:
        raise SourceError(f"no git repository with the file {CONFIG} is here.")
    return os.fsdecode(folder.removesuffix(b"\n"))


def _committed() -> bool:
    place = _place()
    try:
        return bool(place) and _git(place, "cat-file", "blob", f"HEAD:./{CONFIG}") == (place / CONFIG).read_bytes()
    except OSError:
        return False


def _place() -> Path | None:
    here = Path.cwd()
    return next((folder for folder in (here, *here.parents) if (folder / CONFIG).is_file()), None)


def _git(place: Path, *arguments: str) -> bytes | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(place), *arguments],
            capture_output=True,
            timeout=SECONDS,
            stdin=subprocess.DEVNULL,
            env=os.environ | {"GIT_NO_LAZY_FETCH": "1"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def _file() -> Path:
    return state_folder() / "tracker-repositories.json"


def _allowed() -> dict[str, str]:
    try:
        return json.loads(_file().read_text())
    except (FileNotFoundError, ValueError):
        return {}


def _save(vaults_of: dict[str, str]) -> None:
    state_folder().mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(_file(), "w", opener=private) as file:
        json.dump(vaults_of, file)
