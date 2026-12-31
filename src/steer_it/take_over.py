import json
import shlex
from pathlib import Path

from steer_it import bring, caller, claude, move, role, role_holder
from steer_it.session import OnlyPerson


def allowed(name: str, kind: str, who: caller.Caller) -> None:
    listed = [] if who.codex_or_copilot or who.process is None else claude._entries(move.QUICK_SECONDS)
    if who.process is None or not role_holder.leads(who.process, listed):
        way = "" if who.codex_or_copilot else role_holder.way(who.process, listed)
        raise OnlyPerson(f"only a person in a terminal, or the Orchestrator that STEER-IT knows, can take over a session. Run it in a terminal yourself: steer move {shlex.quote(name)} --role {kind}{way}")


def options(given: list[str], kind: str, folder: str, agent: str = "") -> list[str]:
    task = role.task("claude", {"role": kind}, Path(folder))
    hooks = json.loads(task["hooks"]) if task.get("hooks") else role.state_hooks()
    hooks = role.with_messages(hooks)
    pairs = _pairs(given)
    if agent and agent != task.get("agent") and not any(option == "--agent" for option, _ in pairs):
        pairs.append(("--agent", agent))
    own = any(option == "--agent" and value != claude.NO_AGENT for option, value in pairs)
    chosen = {} if own else {f"--{option}": task[option] for option in ("agent", "agents") if task.get(option)}
    kept, texts, settings = [], [text for text in (task.get("system"), bring.TOLD) if text], {}
    for option, value in pairs:
        if option == "--settings":
            settings = _object(value)
        elif option == "--append-system-prompt" and value is not None:
            texts = [value, *(text for text in texts if text not in value)]
        elif option not in chosen:
            kept += [option] if value is None else [option, value]
    before = settings.get("hooks") if isinstance(settings.get("hooks"), dict) else {}
    settings["hooks"] = role.joined(before, hooks)
    return ["--settings", json.dumps(settings), *(word for pair in chosen.items() for word in pair), "--append-system-prompt", "\n".join(texts), *kept]


def with_new_hooks(given: list[str]) -> list[str]:
    try:
        pairs = _pairs(given)
        settings = _object(dict(pairs).get("--settings"))
        if not brings(settings.get("hooks")):
            return given
        settings["hooks"] = role.with_messages(settings["hooks"])
    except (AttributeError, IndexError, TypeError, ValueError):
        return given
    return [word for option, value in pairs for word in ((option,) if value is None else (option, json.dumps(settings) if option == "--settings" else value))]


def brings(hooks: object) -> bool:
    ours = role._after_program(bring.hook(role._program()))
    return isinstance(hooks, dict) and any(role._after_program(each["command"]) == ours for entry in hooks.get("SessionStart") or [] for each in entry["hooks"])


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
