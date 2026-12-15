import tomllib
from pathlib import Path

from steerly.session import SourceError

FILE = Path(".steerly") / "workspace.toml"
OLD_FILE = Path(".scripts") / "projects.toml"
EMPTY = "version = 1\n"


class NoWorkspace(SourceError):
    pass


def above(start: Path) -> list[Path]:
    here = start.resolve()
    return [here, *here.parents]


def workspace(start: Path) -> Path:
    found = [folder for folder in above(start) if (folder / FILE).is_file()]
    if not found:
        old = next((folder for folder in above(start) if (folder / OLD_FILE).is_file()), None)
        if old:
            raise NoWorkspace(f"the workspace {old} has no {FILE}. steerly no longer reads {OLD_FILE}. Run steerly workspace init {old}, then copy the [[project]] entries into {FILE}")
        raise NoWorkspace(f"no steerly workspace at or above {start}: no folder holds {FILE}. Make one with: steerly workspace init FOLDER")
    if len(found) > 1:
        raise SourceError(f"two steerly workspaces hold {start}: {found[0]} and {found[1]}. Keep one {FILE} and remove the other")
    projects(found[0])
    return found[0]


def projects(root: Path) -> list[str]:
    try:
        listed = tomllib.loads((root / FILE).read_text(encoding="utf-8")).get("project", [])
    except OSError as error:
        raise SourceError(f"steerly cannot read {FILE} of the workspace {root.name}: {error.strerror or type(error).__name__}") from None
    except ValueError:
        raise SourceError(f"{FILE} of the workspace {root.name} is not a TOML file in UTF-8") from None
    paths = [entry.get("path") if isinstance(entry, dict) else None for entry in listed] if isinstance(listed, list) else [None]
    return [_inside(root, path) for path in paths]


def _inside(root: Path, path: object) -> str:
    if not isinstance(path, str) or not path or not path.isprintable():
        raise SourceError(f'{FILE} of the workspace {root.name} has a project without a path. Write each one as [[project]] with path = "FOLDER"')
    top = root.resolve()
    if Path(path).is_absolute() or top not in (top / path).resolve().parents:
        raise SourceError(f"the project {path} in {FILE} is not a folder below the workspace {root.name}. Move it there, or remove its entry")
    return path
