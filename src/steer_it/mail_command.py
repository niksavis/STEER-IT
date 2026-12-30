import shlex
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from steer_it import bring_kept, caller, copilot_list, entries, json_answer, mail, mail_inside, role_holder, seen
from steer_it.masking import masked
from steer_it.session import SourceError, WrongUse

ENDED_SHOWN = 20
BOXES_NAMED = 3
RULES = mail.NOBODY
OWN_VENDOR = "claude"
VENDOR = "github"
ALLOW = "--allow-vendor"


@dataclass(frozen=True)
class Outside:
    name: str
    number: int

    def knows(self, name: str) -> bool:
        return mail.has_box(name)

    def send(self, to: str, kind: str, text: str, may_go: Callable[[str | None], None], **more: str | None) -> tuple[str, bool]:
        with entries._lock():
            if not more.get("of") and not self.knows(to):
                raise SourceError(_no_box(to))
            may_go(_tool(to))
            return mail.send(self.name, to, kind, text, tool=_tool(self.name), **more)

    def carry(self) -> list[str]:
        return mail.carry(RULES)

    def holds(self, to: str) -> str:
        return bring_kept.full(to, self.name)

    def rows(self) -> list[tuple[dict, str, str]]:
        return mail.states(self.name)

    def withdraw(self, code: str) -> tuple[str, list[str]]:
        return mail.withdraw(self.name, code, RULES)

    def take(self) -> tuple[list[mail.Handed], list[str], list[mail.Handed]]:
        return mail.take(self.name, self.number, RULES)

    def read(self, handed: list[mail.Handed]) -> None:
        for one in handed:
            if not one.was_read:
                mail.tell(self.name, one.message["id"], mail.READ)


Box = Outside | mail_inside.Inside


def send(to: str, text: str, question: bool, order: str | None, allow_vendor: str | None = None) -> int:
    kind = mail.ORDER if order else mail.QUESTION if question else mail.NOTE
    again = ["send", *(["--question"] if question else []), *(["--order", order] if order else [])]
    return _run(lambda box: _send(box, to, kind, text, order, _permission(again, to, to, text, allow_vendor)))


def read() -> int:
    return _run(_read)


def accept(code: str) -> int:
    return _run(lambda box: _accept(box, code))


def decline(code: str, reason: str, allow_vendor: str | None = None) -> int:
    return _run(lambda box: _reply(box, code, "declined", reason, "decline", allow_vendor))


def done(code: str, result: str, allow_vendor: str | None = None) -> int:
    return _run(lambda box: _reply(box, code, "done", result, "done", allow_vendor))


def answer(code: str, text: str, allow_vendor: str | None = None) -> int:
    return _run(lambda box: _reply(box, code, "answered", text, "answer", allow_vendor))


def withdraw(code: str) -> int:
    return _run(lambda box: _withdraw(box, code))


def sent() -> int:
    return _run(_sent)


def me() -> tuple[str, int]:
    asks = caller.find()
    if asks.codex_or_copilot:
        raise SourceError("steer mail does not run in a Codex or Copilot session yet, except in a Copilot session that has a box. It gets one when it starts with: steer start NAME --tool copilot")
    entry = role_holder.who(asks.process) if asks.process else None
    if entry:
        return entry["name"], entry["number"]
    if wrong := entries.every()[1]:
        raise SourceError(f"no box is opened, because the list of sessions cannot be read completely: {len(wrong)} not readable")
    raise SourceError("this session is not in the list of sessions of STEER-IT, so it has no box", next_step="steer start NAME")


def _run(work: Callable[[Box], None]) -> int:
    try:
        box: Box | None = mail_inside.find()
        if box is None:
            box = Outside(*me())
            copilot_list.close_ended()
            entries.mend()
        work(box)
    except SourceError as error:
        return json_answer.tell(error)
    except OSError as error:
        return json_answer.tell(SourceError(f"the box of this session cannot be read or written: {error.strerror or type(error).__name__}"))
    return 0


def _tool(name: str) -> str | None:
    if mail.start(name):
        return copilot_list.TOOL
    try:
        return (entries.read(name) or {}).get("tool")
    except SourceError:
        return None


def _permission(again: list[str], to: str, first: str, text: str, allowed: str | None) -> Callable[[str | None], None]:
    def may_go(tool: str | None) -> None:
        if tool == OWN_VENDOR:
            return
        told = f"{to} is a Copilot session, so this text would go to GitHub Copilot" if tool == copilot_list.TOOL else f"STEER-IT cannot see which coding tool {to} uses, so this text could go to GitHub Copilot"
        if found := next((where for where, each in (("the text", text), ("the text", mail._plain(text)), *(("the id of the record", one) for one in again)) if masked(each) != each), ""):
            raise SourceError(f"{told}. Nothing is stored, because the filter for secrets finds something in {found} that looks like a password, a token or a key. Take it out. When it is no secret, use other words")
        if allowed == VENDOR:
            return
        words = " ".join(map(_quoted, ["steer", "mail", *again, ALLOW, VENDOR, *(["--"] if text.startswith("-") else []), first, text]))
        raise SourceError(f"{told}. Nothing is stored. Send it nothing private. When this text may go there, run: {words}", next_step=words)

    return may_go


def _quoted(text: str) -> str:
    if all(each.isprintable() or each in "\n\t" for each in text):
        return f"'{text}'" if text.startswith("=") and shlex.quote(text) == text else shlex.quote(text)
    return "$'" + "".join(each if each.isprintable() and each not in "\\'" else "".join(f"\\{byte:03o}" for byte in each.encode("utf-8", "surrogateescape")) for each in text) + "'"


def _no_box(to: str) -> str:
    return (
        f"{seen.clean(masked(to), 64)} has no box, because no session with this name is on the list of sessions of STEER-IT. Nothing is stored. "
        f"A Claude Code session gets a box when it starts with: steer start NAME --role worker, or later with: steer move NAME --role worker. A Copilot session gets one when it starts with: steer start NAME --tool copilot. A Codex session cannot have one yet"
    )


def _send(box: Box, to: str, kind: str, text: str, order: str | None, may_go: Callable[[str | None], None]) -> None:
    if not box.knows(to):
        raise SourceError(_no_box(to))
    _store(box, to, kind, text, may_go, record=order)


def _store(box: Box, to: str, kind: str, text: str, may_go: Callable[[str | None], None], **more: str | None) -> None:
    if why := mail._wrong(to, kind, text, more.get("of"), more.get("result"), more.get("record")):
        raise SourceError(why)
    try:
        try:
            key, new = box.send(to, kind, text, may_go, **more)
        except SourceError:
            _carry(box)
            key, new = box.send(to, kind, text, may_go, **more)
    except OSError as error:
        raise SourceError(f"the message is not stored, because the box {box.name} cannot be read or written: {error.strerror or type(error).__name__}") from None
    what = f"your reply to {mail.code(of)}, as message {mail.code(key)}" if (of := more.get("of")) else mail.code(key)
    print(f"{'Stored' if new else 'Not stored again, the first one is still open'}: {what}", flush=True)
    _carry(box)
    for message, state, reason in box.rows():
        if message["id"] == key and (why := reason or (box.holds(to) if state == "stored" else "")):
            print(f"{mail.code(key)}: {state} ({why})")


def _reply(box: Box, code: str, result: str, text: str, work: str, allowed: str | None) -> None:
    asked = mail.find(box.name, code)
    if result not in mail.RESULTS.get(asked["kind"], ()):
        fits = {mail.ORDER: "accept, done or decline", mail.QUESTION: "answer or decline"}.get(asked["kind"], "no reply")
        raise WrongUse(f"message {code} is a {asked['kind']} and takes {fits}")
    _store(box, asked["from"], mail.ANSWER, text, _permission([work], asked["from"], code, text, allowed), of=asked["id"], result=result)


def _accept(box: Box, code: str) -> None:
    asked = mail.find(box.name, code)
    if asked["kind"] not in mail.RESULTS:
        raise WrongUse(f"message {code} is a {asked['kind']} and needs no answer")
    mail.tell(box.name, asked["id"], mail.ACCEPTED)
    print(f"Accepted: {code}", flush=True)
    _carry(box)


def _withdraw(box: Box, code: str) -> None:
    reason, wrong = box.withdraw(code)
    print(f"Withdrawn: {code}{f'. {reason}' if reason else ''}", flush=True)
    _warn(wrong)


def _read(box: Box) -> None:
    handed, wrong, left = box.take()
    print(mail.together(handed) or "No open message.", flush=True)
    if left:
        new = sum(one.how != mail.STILL_OPEN or not one.was_read for one in left)
        known = f"{new} of them new to this session" if new else "and this session had all of them already"
        print(f"\nNot shown: {len(left)} {'message' if len(left) == 1 else 'messages'}, {known}. The next ones come with: steer mail read", flush=True)
    _name(wrong)
    json_answer.when_printed(lambda: _mark(box, handed, wrong))


def _mark(box: Box, handed: list[mail.Handed], named: list[str]) -> None:
    box.read(handed)
    try:
        wrong = box.carry()
    except OSError as error:
        wrong = [error.strerror or type(error).__name__]
    _name([each for each in wrong if each not in named])


def _name(wrong: list[str]) -> None:
    each = list(dict.fromkeys(wrong))
    _warn(each[:BOXES_NAMED])
    if more := len(each[BOXES_NAMED:]):
        print(f"steer: the same is true for {more} more {'box' if more == 1 else 'boxes'}", file=sys.stderr)


def _sent(box: Box) -> None:
    _carry(box)
    name, rows = box.name, box.rows()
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


def _carry(box: Box) -> None:
    try:
        _warn(box.carry())
    except OSError as error:
        _warn([error.strerror or type(error).__name__])


def _warn(wrong: list[str]) -> None:
    for each in dict.fromkeys(wrong):
        print(f"steer: stored messages could not be carried now, the next steer mail command tries again: {each}", file=sys.stderr)
