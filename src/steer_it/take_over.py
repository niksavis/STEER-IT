import json
from pathlib import Path

from steer_it import caller, entries, move, role, role_holder
from steer_it.session import SourceError

ROLES = (*entries.LEADS, role.WORKER)


def allowed(name: str, kind: str, who: caller.Caller) -> None:
    held = role_holder.who(who.process) if who.process else None
    if who.codex_or_copilot or held is None or held["role"] != role.ORCHESTRATOR:
        raise SourceError(f"only a person in a terminal, or the Orchestrator that STEER-IT opened itself, can take over a session. Run it in a terminal yourself: steer move {name} --role {kind}")
    if kind == role.ORCHESTRATOR:
        raise SourceError(f"an Orchestrator cannot take over another Orchestrator. A person can do it in a terminal: steer move {name} --role {kind}")


def options(given: list[str], kind: str, folder: str) -> list[str]:
    task = role.task("claude", {"role": kind}, Path(folder))
    hooks = json.loads(task["hooks"]) if task.get("hooks") else role.state_hooks()
    chosen = {f"--{option}": task[option] for option in ("agent", "agents") if task.get(option)}
    kept, text, settings = [], task.get("system") or "", {}
    for option, value in _pairs(given):
        if option == "--settings":
            settings = _object(value)
        elif option == "--append-system-prompt" and text:
            text = value if text in value else f"{value}\n{text}"
        elif option not in ("--agent", "--agents"):
            kept += [option] if value is None else [option, value]
    before = settings.get("hooks") if isinstance(settings.get("hooks"), dict) else {}
    settings["hooks"] = before | {event: [*(old := before.get(event) or []), *(each for each in added if each not in old)] for event, added in hooks.items()}
    return ["--settings", json.dumps(settings), *(word for pair in chosen.items() for word in pair), *(["--append-system-prompt", text] if text else []), *kept]


def _pairs(given: list[str]) -> list[tuple[str, str | None]]:
    found, left = [], list(given)
    while left:
        word = left.pop(0)
        option, equals, value = word.partition("=")
        if option in move.WITH_ONE:
            found.append((option, value if equals else left.pop(0)))
        else:
            found.append((word, None))
    if sum(option == "--settings" for option, _ in found) > 1:
        raise ValueError("settings in a form that it cannot read")
    return found


def _object(value: str | None) -> dict:
    try:
        held = json.loads(value or "")
    except ValueError:
        held = None
    if not isinstance(held, dict):
        raise ValueError("a settings file or settings that it cannot add to")
    return held
