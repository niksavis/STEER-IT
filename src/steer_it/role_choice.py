import json
import os
import re
import tempfile
from pathlib import Path

from steer_it import claude, copilot, decide_repo, role as roles
from steer_it.session import NAME, PROMPT_BYTES, SourceError, WrongUse, state_folder, tokens

FILE = "role-choices.json"
KINDS = (roles.ORCHESTRATOR, roles.OVERSEER)
TOOLS = tuple(roles.WRITE)
DEFAULTS = {"tool": TOOLS[0], "model": "", "effort": "", "message": "", "autocompact": ""}
OF_THE_TOOL = ("model", "effort", "autocompact")
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,127}")
EFFORTS = {"claude": claude.EFFORTS, "copilot": copilot.EFFORTS}
NO_SETTING = {"copilot": "Copilot has no such setting"}


def choices(role: str) -> dict[str, str]:
    held = _read().get(role.casefold())
    held = held if isinstance(held, dict) else {}
    tool = held.get("tool")
    if _wrong("tool", tool, tool):
        tool, held = DEFAULTS["tool"], {"tool": DEFAULTS["tool"], "message": held.get("message")}
    return {key: default if _wrong(key, held.get(key), tool) else held[key] for key, default in DEFAULTS.items()}


def save(role: str, chosen: dict[str, str]) -> None:
    kept = checked(role, chosen)
    _write({**_read(), role.casefold(): kept})


def checked(role: str, chosen: dict[str, str]) -> dict[str, str]:
    kind = role.casefold()
    if kind not in KINDS:
        raise WrongUse(f"STEER-IT saves choices for the roles {' and '.join(KINDS)}, not for {role}")
    if unknown := sorted(chosen.keys() - DEFAULTS.keys()):
        raise WrongUse(f"STEER-IT saves no {unknown[0]} for a role. It saves {', '.join(DEFAULTS)}")
    kept = {**DEFAULTS, **{key: value for key, value in chosen.items() if value}}
    for key, value in kept.items():
        if why := _wrong(key, value, kept["tool"]):
            raise WrongUse(f"the {key} is not saved: {why}")
    return kept


def source(role: str, tool: str) -> str:
    here = Path.cwd()
    try:
        repo = decide_repo.repo_root(here)
    except SourceError:
        return "built in"
    found = next((place for place in roles.paths(tool, role, here, repo, os.environ) if place.is_file()), None)
    if found is None:
        return "built in"
    if found.is_relative_to(repo):
        return str(found.relative_to(repo))
    return f"~/{found.relative_to(Path.home())}" if found.is_relative_to(Path.home()) else str(found)


def autocompact_note(tool: str) -> str:
    return NO_SETTING.get(tool, "")


def fill(tool: str | None, given: dict[str, str | None]) -> tuple[str, dict[str, str | None], str]:
    kind = str(given.get("role") or "").casefold()
    if kind not in KINDS:
        return tool or TOOLS[0], given, ""
    saved = choices(kind)
    chosen = tool or saved["tool"]
    added = {key: saved[key] for key in OF_THE_TOOL if chosen == saved["tool"] and saved[key] and not given.get(key)}
    return chosen, {**given, **added}, "" if given.get("prompt") else saved["message"]


def is_model(tool: str, name: str) -> bool:
    return not _wrong("model", name, tool)


def _wrong(key: str, value: object, tool: object) -> str:
    if not isinstance(value, str):
        return "it is no text"
    if key == "tool":
        return "" if value in TOOLS else f"choose from {', '.join(TOOLS)}"
    if not value:
        return ""
    if key == "message":
        return _wrong_message(value)
    if key == "autocompact":
        return copilot.NO_AUTOCOMPACT if tool == "copilot" else _wrong_size(value)
    if key == "effort" and tool in EFFORTS:
        return "" if value in EFFORTS[tool] else f"choose from {', '.join(EFFORTS[tool])}"
    return "" if (NAME if tool == "codex" else WORD).fullmatch(value) else f"{value!r} is no name that {tool} takes"


def _wrong_message(value: str) -> str:
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        return "it is no UTF-8 text"
    if not value.strip() or "\0" in value:
        return "it is empty or no text"
    return f"it has more than {PROMPT_BYTES} bytes" if size > PROMPT_BYTES else ""


def _wrong_size(value: str) -> str:
    try:
        tokens(value)
    except SourceError as error:
        return str(error)
    return ""


def _read() -> dict[str, object]:
    try:
        held = json.loads((state_folder() / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return held if isinstance(held, dict) else {}


def _write(held: dict[str, object]) -> None:
    place = state_folder() / FILE
    try:
        place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle, part = tempfile.mkstemp(dir=place.parent, prefix=".role-", suffix=".part")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(held, file, indent=1)
            os.replace(part, place)
        finally:
            Path(part).unlink(missing_ok=True)
    except (OSError, ValueError) as error:
        raise SourceError(f"the choices of the role are not saved ({type(error).__name__})") from None
