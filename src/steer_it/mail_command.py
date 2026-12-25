import json
import os
import sys
from collections.abc import Callable
from pathlib import Path

from steer_it import caller, lifecycle, mail, seat
from steer_it.session import SourceError, state_folder

BOOT = Path("/proc/sys/kernel/random/boot_id")
ENDED_SHOWN = 20
RULES = mail.NOBODY


def send(to: str, text: str, question: bool, order: str | None) -> int:
    kind = mail.ORDER if order else mail.QUESTION if question else mail.NOTE
    return _run(lambda name, number: _store(name, to, kind, text, record=order))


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


def sent() -> int:
    return _run(_sent)


def me() -> tuple[str, int]:
    if caller.find().codex_or_copilot:
        raise SourceError("steer mail does not run in a Codex or Copilot session yet")
    entries = [entry for path in sorted((state_folder() / "network" / "sessions").glob("*.json")) if (entry := _entry(path))]
    boot = BOOT.read_text(encoding="utf-8").strip()
    for pid in lifecycle.ancestors(os.getpid()):
        for entry in entries:
            if entry["process"] == {"pid": pid, "began": seat.started(pid), "boot": boot}:
                return entry["name"], entry["number"]
    raise SourceError("this session is not in the list of sessions of STEER-IT, so it has no box")


def _entry(path: Path) -> dict | None:
    try:
        entry = json.loads(path.read_text(encoding="utf-8"))
        fits = entry["name"] == path.stem and type(entry["number"]) is int and entry["open"] is True and isinstance(entry["process"], dict)
        return entry if fits else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _run(work: Callable[[str, int], None]) -> int:
    try:
        work(*me())
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def _store(name: str, to: str, kind: str, text: str, **more: str | None) -> None:
    try:
        key, new = mail.send(name, to, kind, text, **more)
    except OSError as error:
        raise SourceError(f"the message is not stored: {error.strerror or type(error).__name__}") from None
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


def _read(name: str, number: int) -> None:
    handed, wrong = mail.take(name, number, RULES)
    print("\n\n".join(map(mail.shown, handed)) or "No open message.", flush=True)
    for one in handed:
        if not one.was_read:
            mail.tell(name, one.message["id"], mail.READ)
    _warn(wrong)
    _carry()


def _sent(name: str, number: int) -> None:
    _carry()
    rows = mail.states(name)
    ended = [message["id"] for message, state, reason in rows if mail.is_over(name, message["id"])]
    left_out = set(ended[:-ENDED_SHOWN])
    for message, state, reason in rows:
        if message["id"] not in left_out:
            print(f"{mail.code(message['id'])}  {message['kind']} to {message['to']}: {state}{f' ({reason})' if reason else ''}")
    if not rows:
        print("This session sent no message.")


def _carry() -> None:
    try:
        _warn(mail.carry(RULES))
    except OSError as error:
        _warn([error.strerror or type(error).__name__])


def _warn(wrong: list[str]) -> None:
    for each in dict.fromkeys(wrong):
        print(f"steer: stored messages could not be carried now, the next steer mail command tries again: {each}", file=sys.stderr)
