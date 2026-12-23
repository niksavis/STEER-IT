import json
import re
import shlex
from collections.abc import Callable, Iterator
from functools import cache
from pathlib import Path

from steer_it import beside, claude, role, seen, start_values
from steer_it.session import TRACKER_SESSION, SourceError

SHOWN = ("--model", "--effort", "--agent", "--setting-sources", "--fallback-model", "--autocompact", "--add-dir", "--plugin-dir")
TOOLS = ("--allowedTools", "--allowed-tools", "--disallowedTools", "--disallowed-tools", "--tools")
TOOL = re.compile(r"[A-Z][A-Za-z]*|mcp__[\w*-]+|default|\*|")
ADDED = "--append-system-prompt"


def parted(options: tuple[str, ...], one: tuple[str, ...], folder: str) -> tuple[list[str], list[str]]:
    kept, out = [], []

    @cache
    def own() -> dict[str, list]:
        return _own(folder)

    for option, equals, values in _groups(options, one):
        shown, left_out = _judged(option, values, own)
        out += [each for each in left_out if each not in out]
        if shown is not None:
            kept += [f"{option}={shown[0]}"] if equals else [option, *shown]
    return kept, out


def _groups(options: tuple[str, ...], one: tuple[str, ...]) -> Iterator[tuple[str, bool, list[str]]]:
    left = list(options)
    while left:
        word = left.pop(0)
        option, equals, value = word.partition("=")
        values = [value] if equals else []
        if not equals and option in one:
            values = [left.pop(0)] if left else []
        while left and not equals and option not in one and not left[0].startswith("-"):
            values.append(left.pop(0))
        yield option, bool(equals), values


def _judged(option: str, values: list[str], own: Callable[[], dict[str, list]]) -> tuple[list[str] | None, list[str]]:
    if not values or option in SHOWN or (option in TOOLS and all(TOOL.fullmatch(name) for value in values for name in re.split(r"[,\s]+", value))):
        return values, []
    if option == "--mcp-config":
        files = [value for value in values if "{" not in value and "://" not in value]
        return files or None, ["the inline part of --mcp-config"] if files != values else []
    if option == "--settings" and isinstance(settings := _object(values[0]), dict):
        shown, left_out = _settings(settings, own)
        return [json.dumps(shown)] if shown else None, left_out
    if option == "--agents" and isinstance(agents := _object(values[0]), dict) and agents:
        overseer = agents.get(role.OVERSEER)
        guarded = isinstance(overseer, dict) and overseer.get("hooks")
        return (values, []) if agents in own()["agents"] else (None, [f"{option}{' with the guard hooks of the Overseer' if guarded else ''}"])
    if option == ADDED and (not (text := claude.added_text(values[0])) or text in own()["texts"]):
        return values, []
    return None, [seen.clean(option, 64)]


def _settings(settings: dict, own: Callable[[], dict[str, list]]) -> tuple[dict, list[str]]:
    shown, out = {}, []
    for key, value in settings.items():
        if key == "env" and isinstance(value, dict):
            names = {name: held for name, held in value.items() if name in (*TRACKER_SESSION, beside.VARIABLE) or (name == "PATH" and beside.VARIABLE in value)}
            shown |= {key: names} if names else {}
            out += ["the env of --settings"] if names != value else []
        elif (key == start_values.SIZED and start_values._is_size(value)) or (key == "hooks" and value in own()["hooks"]):
            shown[key] = value
        else:
            out.append(f"the {seen.clean(key, 64)} of --settings")
    return shown, out


def _own(folder: str) -> dict[str, list]:
    try:
        parts = role.shipped_parts(Path(folder))
        first, *others = (shlex.quote(program) for program in role.programs())
    except (SourceError, OSError, ValueError):
        return {"texts": [], "hooks": [], "agents": []}
    held = {name: [_object(text.replace(f"{first} ", f"{program} ")) for text in parts[name] for program in (first, *others)] for name in ("hooks", "agents")}
    return held | {"texts": [claude.added_text(text) for text in parts["texts"]]}


def _object(text: str) -> object:
    try:
        return json.loads(text)
    except ValueError:
        return None
