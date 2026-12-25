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

from steer_it import consent, facts, note_branch, note_files, note_lines, private_notes, readers, sealed
from steer_it.session import SourceError, private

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
LOCKED = "Private notes are not shared now: {problem}"
KEY_PERSON = "only a person in a terminal can see the key of the private notes. Run steer facts key there yourself"
NO_KEY = "your private notes are only on this computer, so there is no key. To share them locked with a key, run steer setup in a workspace whose tasks are shared"
KEY = "{key}\nThis key opens your private notes in the shared repository. Keep it in your password manager: without it and without a computer that has it, nobody can open them. Type it on your other computer when steer setup asks for it."
INSIDE = "a Codex or Copilot session cannot share notes. The next steer facts command or session start outside of it does"


def add(**given: object) -> int:
    return _then_sync(facts.add(**given), private=not given["not_private"] and not facts._codex_or_copilot())


def remove(identity: str) -> int:
    return _then_sync(facts.remove(identity))


def restore(identity: str) -> int:
    return _then_sync(facts.restore(identity))


def erase(identity: str) -> int:
    return _then_sync(facts.erase(identity, bool(private_notes.held_key())))


def keep(identity: str, until: str) -> int:
    return _then_sync(facts.keep(identity, until))


def search(words: list[str]) -> int:
    sent = private_notes.sent()

    def where(store: str, identity: str, note: dict) -> str:
        if note["other"] or facts._codex_or_copilot():
            return ""
        if store == facts.PRIVATE and not private_notes.key():
            return "private"
        shares = SHARED if identity in sent else NOT_SHARED
        return f"private, {shares}" if store == facts.PRIVATE else shares

    return facts.search(words, where)


def sync() -> int:
    try:
        if facts._codex_or_copilot():
            raise SourceError(INSIDE)
        if not address():
            raise SourceError(NOT_ON)
        told, problem = _sync(SECONDS)
        print("\n".join(told))
        if problem:
            raise SourceError(LOCKED.format(problem=problem))
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def key() -> int:
    if consent.by_an_agent() or not all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout)):
        print(f"steer: {KEY_PERSON}", file=sys.stderr)
        return 1
    if not (given := private_notes.held_key()):
        print(f"steer: {NO_KEY}", file=sys.stderr)
        return 1
    print(KEY.format(key=sealed.shown(given)))
    return 0


def locked_files() -> dict[str, bytes]:
    found: dict[str, bytes] = {}

    def take(files: dict[str, bytes], _: list[str]) -> dict[str, bytes]:
        found.update(files)
        return {}

    deadline = time.monotonic() + SECONDS
    with _alone(deadline):
        note_branch.exchange(note_files.folder(), address(), {private_notes.STORE: private_notes.SUFFIX}, set(), set(), take, lambda: None, deadline)
    return found


def before(prompt: str, stores: Iterable[str] = tuple(facts.MOST)) -> str:
    fresh()
    return facts.before(prompt, stores)


def fresh() -> None:
    with contextlib.suppress(SourceError, OSError):
        if not facts._codex_or_copilot() and address() and time.time() - _tried() > AGAIN_SECONDS:
            _sync(QUICK_SECONDS, speaks=False)


def address() -> str:
    return note_files.address()


def answered() -> bool:
    return bool(_settings())


def counts() -> tuple[int, int]:
    shown = {store: sum(not note.get("removed") and not note["other"] for note in facts._read(store).values()) for store in facts.MOST}
    return sum(shown[store] for store in facts.NOT_PRIVATE), shown[facts.PRIVATE]


def choose(given: str) -> None:
    _save({"address": given, "name": _settings().get("name") or secrets.token_hex(8)} if given else {**_settings(), "address": ""})


def _then_sync(code: int, private: bool = False) -> int:
    if code or private and not private_notes.key() or facts._codex_or_copilot():
        return code
    try:
        if address():
            told, problem = _sync(QUICK_SECONDS)
            if private_notes.ROLLED_BACK in told:
                print(private_notes.ROLLED_BACK)
            if problem:
                print(LOCKED.format(problem=problem))
    except (SourceError, OSError) as error:
        print(f"Saved on this computer, not shared yet: {error}. The next session start and steer facts sync try it again.")
    return 0


def _sync(seconds: float, speaks: bool = True) -> tuple[list[str], str]:
    deadline = time.monotonic() + seconds
    with _alone(deadline):
        settings = _settings()
        name = settings.get("name")
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise SourceError(f"{note_files.place('settings.json')} is damaged. Run steer setup FOLDER --share ADDRESS again")
        goes_to = str(settings["address"])
        note_files.place("tried").write_text("")
        told: list[str] = []
        problem, number = "", 0
        locks = bool(private_notes.key())
        sent: set[str] = set()
        known = {f"{store}/{other}.jsonl" for store in facts.NOT_PRIVATE for other in facts.others(store)} | (private_notes.known() if locks else set())
        own_files = {f"{store}/{name}.jsonl" for store in facts.NOT_PRIVATE} | ({private_notes.own()} if locks else set())
        folders = dict.fromkeys(facts.NOT_PRIVATE, ".jsonl") | ({private_notes.STORE: private_notes.SUFFIX} if locks else {})

        def take(files: dict[str, bytes], left_out: list[str]) -> dict[str, bytes]:
            nonlocal problem, number
            locked = {place: files.pop(place) for place in list(files) if place.startswith(f"{private_notes.STORE}/")}
            told[:] = [f"Not read: {each}." for each in left_out]
            for place, content in files.items():
                store, _, other = place.removesuffix(".jsonl").partition("/")
                if other != name:
                    told.extend(_keep(store, other, content))
            mine, stay = {}, 0
            sent.clear()
            hidden = _personal()
            if lost := sum(note_lines.lost(facts.checked(store, files.get(f"{store}/{name}.jsonl", b"").decode("utf-8", "replace")), facts.own_events(store)) for store in facts.NOT_PRIVATE):
                raise SourceError(LOST.format(count=f"{lost} {'note' if lost == 1 else 'notes'}", settings=note_files.place("settings.json"), address=goes_to))
            for store in facts.NOT_PRIVATE:
                own, held = facts.own_events(store), facts._known(store)
                lines, left = note_lines.outgoing(own, held, lambda fields, store=store: not facts._problem(fields, store) and not hidden.search(f"{fields['text']}\n{fields['source']}"))
                stay += left
                sent.update(event["id"] for event in map(json.loads, lines) if "text" in event)
                if lines or f"{store}/{name}.jsonl" in files:
                    mine[f"{store}/{name}.jsonl"] = "".join(f"{line}\n" for line in lines).encode()
            if stay:
                told.append(f"{stay} {'note stays' if stay == 1 else 'notes stay'} on this computer, because a line is damaged, or it holds your name, your login or the name of this computer.")
            problem = ""
            if locks:
                try:
                    private, goes, number = private_notes.take(locked, goes_to, (time.monotonic() + deadline) / 2, told, speaks)
                    mine |= private
                    sent.update(goes)
                except SourceError as error:
                    problem = str(error)
                    sent.update(private_notes.sent() & facts.own_ids(facts.PRIVATE))
            for store in facts.MOST:
                told.extend(f"Another computer deleted the text of {identity}. To delete it here too, run: steer facts erase {identity}" for identity, note in facts._known(store).items() if note.get("erase") and "text" in note and not note["other"])
            return mine

        def may_send() -> None:
            if (found := readers.public(goes_to, max(deadline - time.monotonic(), 0.1))) is not False:
                raise SourceError((NOW_PUBLIC if found else NO_ANSWER).format(address=goes_to))

        note_branch.exchange(note_files.folder(), goes_to, folders, own_files, known, take, may_send, deadline)
        note_files.replace(note_files.place("sent.json"), json.dumps(sorted(sent)))
        if locks and not problem:
            private_notes.went(number)
    told.append(f"The shared notes are up to date: {_live(facts.NOT_PRIVATE)}.")
    if not locks:
        told.append("Private notes stay on this computer.")
    elif not problem:
        told.append(f"The private notes are up to date too, locked with your key: {_live([facts.PRIVATE])}.")
    return told, problem


def _live(stores: Iterable[str]) -> str:
    own = [not note["other"] for store in stores for note in facts._read(store).values() if not note.get("removed")]
    return f"{sum(own)} of this computer, {len(own) - sum(own)} of other computers"


def _keep(store: str, other: str, content: bytes) -> list[str]:
    text = content.decode("utf-8", "replace")
    if len(text.splitlines()) > note_lines.MOST_LINES:
        return [f"Not read: {store}/{other}.jsonl has more than {note_lines.MOST_LINES} lines."]
    folder = facts.copies(store)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    clean = "".join(f"{note_lines.line(event)}\n" for event in facts.checked(store, text))
    note_files.replace(folder / f"{other}.jsonl", clean)
    return []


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
    with open(note_files.place("lock"), "a", opener=private) as file:
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise SourceError("another STEER-IT command shares the notes now") from None
                time.sleep(0.05)
        yield


def _tried() -> float:
    try:
        return note_files.place("tried").stat().st_mtime
    except OSError:
        return 0


def _settings() -> dict[str, object]:
    held = note_files.held("settings.json")
    return held if isinstance(held, dict) else {}


def _save(settings: dict[str, object]) -> None:
    note_files.replace(note_files.place("settings.json"), json.dumps(settings))
