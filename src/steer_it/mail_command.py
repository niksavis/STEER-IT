import sys
from collections.abc import Callable
from datetime import UTC, datetime

from steer_it import caller, copilot_list, entries, mail, role_holder, seen
from steer_it.session import SourceError

ENDED_SHOWN = 20
BOXES_NAMED = 3
RULES = mail.NOBODY


def send(to: str, text: str, question: bool, order: str | None) -> int:
    kind = mail.ORDER if order else mail.QUESTION if question else mail.NOTE
    return _run(lambda name, number: _send(name, to, kind, text, order))


def read() -> int:
    return _run(_read)


def accept(code: str) -> int:
    return _run(lambda name, number: _accept(name, code))


def decline(code: str, reason: str) -> int:
    return _run(lambda name, number: _reply(name, code, "declined", reason))


def done(code: str, result: str) -> int:
    return _run(lambda name, number: _reply(name, code, "done", result))


def answer(code: str, text: str) -> int:
    return _run(lambda name, number: _reply(name, code, "answered", text))


def withdraw(code: str) -> int:
    return _run(lambda name, number: _withdraw(name, code))


def sent() -> int:
    return _run(_sent)


def me() -> tuple[str, int]:
    asks = caller.find()
    if asks.codex_or_copilot:
        raise SourceError("steer mail does not run in a Codex or Copilot session yet")
    entry = role_holder.who(asks.process) if asks.process else None
    if entry:
        return entry["name"], entry["number"]
    if wrong := entries.every()[1]:
        raise SourceError(f"no box is opened, because the list of sessions cannot be read completely: {len(wrong)} not readable")
    raise SourceError("this session is not in the list of sessions of STEER-IT, so it has no box")


def _run(work: Callable[[str, int], None]) -> int:
    try:
        name, number = me()
        copilot_list.close_ended()
        entries.mend()
        work(name, number)
    except SourceError as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"steer: the box of this session cannot be read or written: {error.strerror or type(error).__name__}", file=sys.stderr)
        return 1
    return 0


def _send(name: str, to: str, kind: str, text: str, order: str | None) -> None:
    if not mail.has_box(to):
        raise SourceError(
            f"{seen.clean(to, 64)} has no box, because no session with this name is on the list of sessions of STEER-IT. Nothing is stored. "
            f"A Claude Code session gets a box with: steer move NAME --role worker. A Copilot session gets one when it starts with: steer start NAME --tool copilot. A Codex session cannot have one yet"
        )
    _store(name, to, kind, text, record=order)


def _store(name: str, to: str, kind: str, text: str, **more: str | None) -> None:
    try:
        try:
            key, new = mail.send(name, to, kind, text, **more)
        except SourceError:
            _carry()
            key, new = mail.send(name, to, kind, text, **more)
    except OSError as error:
        raise SourceError(f"the message is not stored, because the box {name} cannot be read or written: {error.strerror or type(error).__name__}") from None
    print(f"{'Stored' if new else 'Not stored again, the first one is still open'}: {mail.code(key)}", flush=True)
    _carry()
    for message, state, reason in mail.states(name):
        if message["id"] == key and reason:
            print(f"{mail.code(key)}: {state} ({reason})")


def _reply(name: str, code: str, result: str, text: str) -> None:
    asked = mail.find(name, code)
    if result not in mail.RESULTS.get(asked["kind"], ()):
        fits = {mail.ORDER: "accept, done or decline", mail.QUESTION: "answer or decline"}.get(asked["kind"], "no reply")
        raise SourceError(f"message {code} is a {asked['kind']} and takes {fits}")
    _store(name, asked["from"], mail.ANSWER, text, of=asked["id"], result=result)


def _accept(name: str, code: str) -> None:
    asked = mail.find(name, code)
    if asked["kind"] not in mail.RESULTS:
        raise SourceError(f"message {code} is a {asked['kind']} and needs no answer")
    mail.tell(name, asked["id"], mail.ACCEPTED)
    print(f"Accepted: {code}", flush=True)
    _carry()


def _withdraw(name: str, code: str) -> None:
    reason, wrong = mail.withdraw(name, code, RULES)
    print(f"Withdrawn: {code}{f'. {reason}' if reason else ''}", flush=True)
    _warn(wrong)


def _read(name: str, number: int) -> None:
    handed, wrong, left = mail.take(name, number, RULES)
    print(mail.together(handed) or "No open message.", flush=True)
    if left:
        new = sum(one.how != mail.STILL_OPEN or not one.was_read for one in left)
        known = f"{new} of them new to this session" if new else "and this session had all of them already"
        print(f"\nNot shown: {len(left)} {'message' if len(left) == 1 else 'messages'}, {known}. The next ones come with: steer mail read", flush=True)
    for one in handed:
        if not one.was_read:
            mail.tell(name, one.message["id"], mail.READ)
    try:
        wrong += mail.carry(RULES)
    except OSError as error:
        wrong.append(error.strerror or type(error).__name__)
    each = list(dict.fromkeys(wrong))
    _warn(each[:BOXES_NAMED])
    if more := len(each[BOXES_NAMED:]):
        print(f"steer: the same is true for {more} more {'box' if more == 1 else 'boxes'}", file=sys.stderr)


def _sent(name: str, number: int) -> None:
    _carry()
    rows = mail.states(name)
    ended = [message["id"] for message, state, reason in rows if mail.is_over(name, message["id"])]
    left_out = set(ended[:-ENDED_SHOWN])
    gone = {entry["name"] for entry in entries.every()[0] if entries.state(entry) == entries.ENDED}
    for message, state, reason in rows:
        if message["id"] not in left_out:
            if message["to"] in gone and not mail.is_over(name, message["id"]):
                reason = f"{message['to']} ended and was not opened again"
            print(f"{mail.code(message['id'])}  {message['kind']} to {message['to']}: {state}{f' ({reason})' if reason else ''}{_times(name, message['id'])}")
    if not rows:
        print("This session sent no message.")


def _times(name: str, key: str) -> str:
    return "".join(f". {what.capitalize()}: {_shown(at)}" for what, at in mail.times(name, key))


def _shown(at: float) -> str:
    return f"{datetime.fromtimestamp(at, UTC).replace(tzinfo=None).isoformat(' ', 'milliseconds')} UTC"


def _carry() -> None:
    try:
        _warn(mail.carry(RULES))
    except OSError as error:
        _warn([error.strerror or type(error).__name__])


def _warn(wrong: list[str]) -> None:
    for each in dict.fromkeys(wrong):
        print(f"steer: stored messages could not be carried now, the next steer mail command tries again: {each}", file=sys.stderr)
