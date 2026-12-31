import json

from steer_it import caller, cockpit_choose, cockpit_log, cockpit_print, cockpit_reach, cockpit_state, cockpit_tab, cockpit_turn, cockpit_words as words, controls, engine, up_tab

STATE, KEYS, OPEN = "steer cockpit state", "steer cockpit keys", "steer cockpit open"
HELPS = {
    words.NO_KEY: KEYS,
    words.NO_PAGE: cockpit_print.EXAMPLE,
    words.NO_WORKSPACE: "steer setup FOLDER",
    words.NO_MEANING: KEYS,
    words.NOT_BY_PRESS: KEYS,
    words.HELD: "steer needs --json",
    words.NONE_CHOSEN: "steer cockpit choose NAME",
    words.NOT_SHOWN: "steer cockpit read NAME",
    words.NO_COCKPIT: OPEN,
    words.ONLY_PERSON: controls.PERSON,
    words.PRIVATE: controls.PERSON,
    words.CODEX: controls.PERSON,
    words.ONLY: controls.PERSON,
    words.ONLY_LEAD: controls.PERSON,
}
KINDS = {words.UNSURE: "unsure", words.NO_KEY: "wrong-use", words.NO_PAGE: "wrong-use"} | {code: "only-a-person" for code, helps in HELPS.items() if helps == controls.PERSON}


def press(key: str) -> int:
    reply = _ask({"op": cockpit_turn.PRESS, "key": key}, cockpit_choose.ANSWER_WITHIN, words.UNSURE) if key in controls.KEYS else {"code": words.NO_KEY}
    screen, changed = _screen(reply), reply.get("changed")
    code = None if screen is not None and isinstance(changed, bool) else cockpit_reach.code(reply, words.UNSURE)
    return _told(cockpit_turn.PRESS, {"key": key, "changed": changed if code is None else None if code == words.UNSURE else False, "screen": None if code else screen}, code, reply)


def read(name: str | None = None, page: str | None = None, size: str | None = None) -> int:
    if page is not None or size is not None:
        return _print(page, None if name is not None else cockpit_print.size_of(page, size))
    if name is not None:
        return cockpit_tab.read(name)
    reply = _ask(cockpit_state.READ, cockpit_state.ANSWER_WITHIN, words.NO_ANSWER)
    screen, lines = _screen(reply), cockpit_reach.lines(reply.get("lines"))
    whole = screen is not None and (lines is not None or ("lines" in reply and reply["lines"] is None))
    missing = "a box, a page of the person or the private text of a Codex or Copilot session shows" if whole and lines is None else None
    code = None if whole else cockpit_reach.code(reply)
    return _told("read", {"screen": screen if whole else None, "lines": lines if whole else None, "lines_missing": missing}, code, reply)


def _print(page: str | None, size: tuple[int, int] | None) -> int:
    reply = {"code": words.NO_PAGE} if size is None or page is None else cockpit_print.drawn(page, *size)
    about = {"page": page, "size": {"columns": size[0], "rows": size[1]} if size else None, "lines": reply.get("lines"), "notes": reply.get("notes", [])}
    return _told("read", about, reply.get("code"), reply)


def _ask(message: dict, within: float, lost: str) -> dict:
    return {"code": words.CODEX} if caller.find().codex_or_copilot else cockpit_reach.ask(message, within, lost)


def _screen(reply: dict) -> dict | None:
    if (screen := cockpit_reach.screen(reply.get("screen"))) is None:
        return None
    try:
        tabs = cockpit_tab.tabs()
    except (*up_tab.FAILED, engine.Crashed):
        tabs = None
    return {**screen, "actions": cockpit_log.last(), "tabs": tabs}


def _told(action: str, about: dict, code: str | None, reply: dict) -> int:
    row = next((each for each in controls.ACTIONS if each.name == reply.get("row")), None) if code else None
    helps = HELPS.get(code, STATE) if code else None
    if row is not None and row.command not in (controls.NOT_NEEDED, controls.SAME, controls.PRESS):
        helps = row.command
    reason = words.WORDS[code] + (f": {row.why}" if row is not None and row.why else "") if code else None
    if code == words.NO_PAGE:
        reason = f"{reason}: {cockpit_print.TAKES}"
    print(json.dumps({"version": cockpit_tab.JSON_VERSION, "action": action, **about, "code": code, "wait": cockpit_reach.wait(reply) if code else None, "reason": reason, "refused": KINDS.get(code, "not-possible") if code else None, "next": helps}))
    return 1 if code else 0
