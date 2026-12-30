import json

from steer_it import caller, cockpit_choose, cockpit_reach, cockpit_tab, cockpit_turn, cockpit_words


def run(action: str, page: str = "", name: str = "", state: str = "", by: int = 0) -> int:
    message = {
        cockpit_turn.SHOW: {"page": page},
        cockpit_turn.SET: {"name": name, "on": state == "on"},
        cockpit_turn.SCROLL: {"by": by},
        cockpit_turn.BACK: {},
    }[action]
    reply = _asked({"op": action, **message})
    screen, changed = cockpit_reach.screen(reply.get("screen")), reply.get("changed")
    if screen is not None and isinstance(changed, bool):
        code, about = None, {"changed": changed, "page": screen["page"], "toggles": screen["toggles"], "part": screen["part"]}
    else:
        code = cockpit_reach.code(reply, cockpit_words.UNSURE)
        about = {"changed": None if code == cockpit_words.UNSURE else False, "page": None, "toggles": None, "part": None}
    print(json.dumps({"version": cockpit_tab.JSON_VERSION, "action": action, **about, "code": code, "wait": cockpit_reach.wait(reply) if code else None, "reason": cockpit_words.WORDS[code] if code else None}))
    return 1 if code else 0


def _asked(message: dict) -> dict:
    if caller.find().codex_or_copilot:
        return {"code": cockpit_words.CODEX}
    return cockpit_reach.ask(message, cockpit_choose.ANSWER_WITHIN, cockpit_words.UNSURE)


def lines(text: str) -> int:
    by = int(text)
    if not 0 < abs(by) <= cockpit_turn.FARTHEST:
        raise ValueError(text)
    return by
