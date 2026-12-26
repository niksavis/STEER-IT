import json
import shlex
from pathlib import Path

from steer_it import caller, claude, move, role, role_holder
from steer_it.session import SourceError


def allowed(name: str, kind: str, who: caller.Caller) -> None:
    if who.codex_or_copilot or who.process is None or not role_holder.leads(who.process, claude._entries(move.QUICK_SECONDS)):
        raise SourceError(f"only a person in a terminal, or the Orchestrator that STEER-IT started with its role, can take over a session. Run it in a terminal yourself: steer move {shlex.quote(name)} --role {kind}")


def options(given: list[str], kind: str, folder: str, agent: str = "") -> list[str]:
    task = role.task("claude", {"role": kind}, Path(folder))
    hooks = json.loads(task["hooks"]) if task.get("hooks") else role.state_hooks()
    pairs = _pairs(given)
    if agent and agent != task.get("agent") and not any(option == "--agent" for option, _ in pairs):
        pairs.append(("--agent", agent))
    own = any(option == "--agent" and value != claude.NO_AGENT for option, value in pairs)
    chosen = {} if own else {f"--{option}": task[option] for option in ("agent", "agents") if task.get(option)}
    kept, text, settings = [], task.get("system") or "", {}
    for option, value in pairs:
        if option == "--settings":
            settings = _object(value)
        elif option == "--append-system-prompt" and text:
            text = value if text in value else f"{value}\n{text}"
        elif option not in chosen:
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
