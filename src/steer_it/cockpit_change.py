import json
import time

from steer_it import caller, cockpit_choose, cockpit_load, cockpit_reach, cockpit_state, cockpit_tab, cockpit_turn, cockpit_words, engine, up_tab

LOADED_WITHIN = cockpit_load.STARTS_WITHIN + 15
LOOK_EVERY = 0.2


def run(action: str, page: str = "", name: str = "", state: str = "", by: int = 0) -> int:
    message = {
        cockpit_turn.SHOW: {"page": page},
        cockpit_turn.SET: {"name": name, "on": state == "on"},
        cockpit_turn.SCROLL: {"by": by},
        cockpit_turn.BACK: {},
        cockpit_turn.LOAD: {},
    }[action]
    reply = _asked({"op": action, **message})
    screen, changed = cockpit_reach.screen(reply.get("screen")), reply.get("changed")
    if screen is not None and isinstance(changed, bool):
        code, about = None, {"changed": changed, "page": screen["page"], "toggles": screen["toggles"], "part": screen["part"]}
    else:
        code = cockpit_reach.code(reply, cockpit_words.UNSURE)
        about = {"changed": None if code == cockpit_words.UNSURE else False, "page": None, "toggles": None, "part": None}
    if action == cockpit_turn.LOAD:
        found = _in_the_tabs() if code in (None, cockpit_words.OLD_AGAIN) else None
        about["runs"] = found.version if found else None
    print(json.dumps({"version": cockpit_tab.JSON_VERSION, "action": action, **about, "code": code, "wait": cockpit_reach.wait(reply) if code else None, "reason": cockpit_words.WORDS[code] if code else None}))
    return 1 if code else 0


def _asked(message: dict) -> dict:
    if caller.find().codex_or_copilot:
        return {"code": cockpit_words.CODEX}
    reply, before = cockpit_reach.ask_one(message, cockpit_choose.ANSWER_WITHIN, cockpit_words.UNSURE)
    return _loaded(before, time.time()) if reply.get("loads") is True and message["op"] == cockpit_turn.LOAD else reply


def _loaded(before: int | None, asked_at: float) -> dict:
    until = time.monotonic() + LOADED_WITHIN
    while time.monotonic() < until:
        time.sleep(LOOK_EVERY)
        reply, pid = cockpit_reach.ask_one(cockpit_state.MESSAGE, cockpit_state.ANSWER_WITHIN)
        screen = cockpit_reach.screen(reply.get("screen"))
        if screen is None or screen["at"] <= asked_at:
            continue
        if pid == before:
            return {"code": cockpit_words.OLD_AGAIN}
        found = _in_the_tabs()
        if found is not None and pid == found.pid:
            return {"changed": True, "screen": screen}
    return {"code": cockpit_words.UNSURE}


def _in_the_tabs() -> engine.Cockpit | None:
    try:
        return engine.TmuxEngine(engine.folder()).proven()
    except up_tab.FAILED:
        return None


def lines(text: str) -> int:
    by = int(text)
    if not 0 < abs(by) <= cockpit_turn.FARTHEST:
        raise ValueError(text)
    return by
