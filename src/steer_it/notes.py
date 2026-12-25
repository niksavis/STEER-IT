import contextlib
import fcntl
import getpass
import json
import os
import pwd
import re
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Iterable, Iterator
from pathlib import Path

from steer_it import facts, note_branch, note_lines, readers
from steer_it.session import SourceError, private, state_folder

FOLDER = "notes"
SECONDS = 60
QUICK_SECONDS = 5
AGAIN_SECONDS = 60
NAME = re.compile(r"[0-9a-f]{16}")
NOT_ON = "your notes are only on this computer. To share those that are not private, run steer setup in a workspace whose tasks are shared"
SHARED = "shared with your other computers"
NOT_SHARED = "not shared with your other computers"
NOW_PUBLIC = "everyone can read {address} without a login now, so nothing goes there. What went there before is visible to everyone. A note that you removed or erased is still there too. Make the repository private on its web page"
NO_ANSWER = "STEER-IT could not test whether everyone can read {address}, so nothing goes there now. A note that you removed or erased is still there"
LOST = "the shared repository holds {count} of this computer, or a change to them, that the files on this computer do not hold. So nothing goes there now, and what is there stays. To get this back as notes of another computer and to share again, delete {settings} and run steer setup FOLDER --share {address}"
INSIDE = "a Codex or Copilot session cannot share notes. The next steer facts command or session start outside of it does"


def add(**given: object) -> int:
    return _then_sync(facts.add(**given), private=not given["not_private"] and not facts._codex_or_copilot())


def remove(identity: str) -> int:
    return _then_sync(facts.remove(identity))


def restore(identity: str) -> int:
    return _then_sync(facts.restore(identity))


def erase(identity: str) -> int:
    return _then_sync(facts.erase(identity))


def keep(identity: str, until: str) -> int:
    return _then_sync(facts.keep(identity, until))


def search(words: list[str]) -> int:
    sent = _sent()

    def where(store: str, identity: str, note: dict) -> str:
        if not facts.SHARING or note["other"] or facts._codex_or_copilot():
            return ""
        return "private" if store == facts.PRIVATE else SHARED if identity in sent else NOT_SHARED

    return facts.search(words, where)


def sync() -> int:
    try:
        if facts._codex_or_copilot():
            raise SourceError(INSIDE)
        if not address():
            raise SourceError(NOT_ON)
        print("\n".join(_sync(SECONDS)))
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def before(prompt: str, stores: Iterable[str] = tuple(facts.MOST)) -> str:
    fresh()
    return facts.before(prompt, stores)


def fresh() -> None:
    with contextlib.suppress(SourceError, OSError):
        if not facts._codex_or_copilot() and address() and time.time() - _tried() > AGAIN_SECONDS:
            _sync(QUICK_SECONDS)


def address() -> str:
    if not facts.SHARING:
        return ""
    given = _settings().get("address")
    return given if isinstance(given, str) else ""


def answered() -> bool:
    return bool(_settings())


def counts() -> tuple[int, int]:
    shown = {store: sum(not note.get("removed") and not note["other"] for note in facts._read(store).values()) for store in facts.MOST}
    return sum(shown[store] for store in facts.NOT_PRIVATE), shown[facts.PRIVATE]


def choose(given: str) -> None:
    _save({"address": given, "name": _settings().get("name") or secrets.token_hex(8)} if given else {**_settings(), "address": ""})


def _then_sync(code: int, private: bool = False) -> int:
    if code or private or facts._codex_or_copilot():
        return code
    try:
        if address():
            _sync(QUICK_SECONDS)
    except (SourceError, OSError) as error:
        print(f"Saved on this computer, not shared yet: {error}. The next session start and steer facts sync try it again.")
    return 0


def _sync(seconds: float) -> list[str]:
    deadline = time.monotonic() + seconds
    with _alone(deadline):
        settings = _settings()
        name = settings.get("name")
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise SourceError(f"{_place('settings.json')} is damaged. Run steer setup FOLDER --share ADDRESS again")
        goes_to = str(settings["address"])
        (_place("tried")).write_text("")
        told: list[str] = []
        sent: set[str] = set()
        known = {f"{store}/{other}.jsonl" for store in facts.NOT_PRIVATE for other in facts.others(store)}

        def take(files: dict[str, bytes], left_out: list[str]) -> dict[str, bytes]:
            told[:] = [f"Not read: {each}." for each in left_out]
            for place, content in files.items():
                store, _, other = place.removesuffix(".jsonl").partition("/")
                if other != name:
                    told.extend(_keep(store, other, content))
            mine, stay = {}, 0
            sent.clear()
            hidden = _personal()
            if lost := sum(_lost(store, files.get(f"{store}/{name}.jsonl", b"")) for store in facts.NOT_PRIVATE):
                raise SourceError(LOST.format(count=f"{lost} {'note' if lost == 1 else 'notes'}", settings=_place("settings.json"), address=goes_to))
            for store in facts.NOT_PRIVATE:
                own, held = facts.own_events(store), facts._known(store)
                lines, left = note_lines.outgoing(own, held, lambda fields, store=store: not facts._problem(fields, store) and not hidden.search(f"{fields['text']}\n{fields['source']}"))
                stay += left
                sent.update(event["id"] for event in map(json.loads, lines) if "text" in event)
                if lines or f"{store}/{name}.jsonl" in files:
                    mine[f"{store}/{name}.jsonl"] = "".join(f"{line}\n" for line in lines).encode()
                told.extend(f"Another computer deleted the text of {identity}. To delete it here too, run: steer facts erase {identity}" for identity, note in held.items() if note.get("erase") and "text" in note and not note["other"])
            if stay:
                told.append(f"{stay} {'note stays' if stay == 1 else 'notes stay'} on this computer, because a line is damaged, or it holds your name, your login or the name of this computer.")
            return mine

        def may_send() -> None:
            if (found := readers.public(goes_to, max(deadline - time.monotonic(), 0.1))) is not False:
                raise SourceError((NOW_PUBLIC if found else NO_ANSWER).format(address=goes_to))

        note_branch.exchange(_folder(), goes_to, facts.NOT_PRIVATE, name, known, take, may_send, deadline)
        _replace(_place("sent.json"), json.dumps(sorted(sent)))
    from_here, there = _live(other=False), _live(other=True)
    return [*told, f"The shared notes are up to date: {from_here} of this computer, {there} of other computers. Private notes stay on this computer."]


def _live(other: bool) -> int:
    return sum(note["other"] is other and not note.get("removed") for store in facts.NOT_PRIVATE for note in facts._read(store).values())


def _keep(store: str, other: str, content: bytes) -> list[str]:
    text = content.decode("utf-8", "replace")
    if len(text.splitlines()) > note_lines.MOST_LINES:
        return [f"Not read: {store}/{other}.jsonl has more than {note_lines.MOST_LINES} lines."]
    folder = state_folder() / facts.OTHERS / store
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    clean = "".join(f"{note_lines.line(event)}\n" for event in facts.checked(store, text))
    _replace(folder / f"{other}.jsonl", clean)
    return []


def _lost(store: str, content: bytes) -> int:
    there, own = facts.checked(store, content.decode("utf-8", "replace")), facts.own_events(store)
    texts = {event.identity for event in there if "text" in event.fields} - {event.identity for event in own}
    marks = {event.identity for event in there if "text" not in event.fields} - {event.identity for event in own if "text" not in event.fields}
    return len(texts | marks)


def _personal() -> re.Pattern[str]:
    words = {socket.gethostname(), socket.gethostname().partition(".")[0]}
    with contextlib.suppress(OSError, KeyError):
        words.add(getpass.getuser())
    with contextlib.suppress(KeyError):
        entry = pwd.getpwuid(os.getuid())
        words |= {entry.pw_name, entry.pw_gecos.partition(",")[0]}
    for key in ("user.name", "user.email"):
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            words |= set(subprocess.run(["git", "config", "--get-all", key], capture_output=True, encoding="utf-8", errors="replace", timeout=2, check=False).stdout.splitlines())
    named = "|".join(sorted(re.escape(word.strip()) for word in words if word.strip()))
    return re.compile(rf"(?<![A-Za-z0-9])(?:{named})(?![A-Za-z0-9])" if named else r"(?!)", re.IGNORECASE)


@contextlib.contextmanager
def _alone(deadline: float) -> Iterator[None]:
    with open(_place("lock"), "a", opener=private) as file:
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise SourceError("another STEER-IT command shares the notes now") from None
                time.sleep(0.05)
        yield


def _folder() -> Path:
    folder = state_folder() / FOLDER
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def _place(name: str) -> Path:
    return _folder() / name


def _tried() -> float:
    try:
        return _place("tried").stat().st_mtime
    except OSError:
        return 0


def _sent() -> set[str]:
    try:
        held = json.loads((state_folder() / FOLDER / "sent.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {each for each in held if isinstance(each, str)} if isinstance(held, list) else set()


def _settings() -> dict[str, object]:
    try:
        held = json.loads((state_folder() / FOLDER / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return held if isinstance(held, dict) else {}


def _save(settings: dict[str, object]) -> None:
    _replace(_place("settings.json"), json.dumps(settings))


def _replace(place: Path, text: str) -> None:
    new = place.with_name(f"{place.name}.new")
    with open(new, "w", encoding="utf-8", opener=private) as target:
        target.write(text)
    new.replace(place)
