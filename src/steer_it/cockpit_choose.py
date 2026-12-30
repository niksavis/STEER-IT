import json

from steer_it import caller, cockpit_reach, cockpit_state, cockpit_words

JSON_VERSION = 1
ANSWER_WITHIN = 7.0


def run(name: str | None = None, next_waiting: bool = False, role: str | None = None) -> int:
    reply = _asked({"next_waiting": True} if next_waiting else {"role": role} if role else {"name": name})
    chosen = cockpit_reach.chosen(reply.get("chosen"))
    code = None if chosen else cockpit_reach.code(reply, cockpit_words.UNSURE)
    print(json.dumps({"version": JSON_VERSION, "chosen": chosen, "code": code, "wait": cockpit_reach.wait(reply) if code else None, "reason": cockpit_words.WORDS[code] if code else None}))
    return 1 if code else 0


def _asked(target: dict) -> dict:
    if caller.find().codex_or_copilot:
        return {"code": cockpit_words.CODEX}
    message = {"op": cockpit_state.CHOOSE, **target}
    if target.get("name") == "" or len(json.dumps(message)) >= cockpit_state.LONGEST:
        return {"code": cockpit_words.NOBODY}
    return cockpit_reach.ask(message, ANSWER_WITHIN, cockpit_words.UNSURE)
