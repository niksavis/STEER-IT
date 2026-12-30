import contextlib
import errno
import fcntl
import json
import os
import random
import shutil
import signal
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import IO
from unittest import mock

from steer_it import mail

NAMES = ("O1", "O2", "W1", "W2")
TURNED = ("Z1", "Z2", "A1", "A2")
REASON = "The session has ended."
STOPPED = 71
ONCE, FROM_NOW_ON = 1, 1_000_000


class Disk:
    def __init__(self, root: Path, side: Path) -> None:
        self.root, self.side = root, side
        for name in ("files", "folders"):
            (side / name).mkdir(parents=True)
        self.link = os.link
        for folder, _, names in os.walk(root):
            for name in names:
                self.keep(Path(folder, name))
            self.entries(Path(folder))

    def keep(self, path: Path) -> None:
        held = self.side / "files" / str(path.stat().st_ino)
        if not held.exists():
            self.link(path, held)

    def entries(self, folder: Path) -> None:
        found = {}
        for each in folder.iterdir():
            with contextlib.suppress(FileNotFoundError):
                found[each.name] = each.lstat().st_ino
        place = self.side / "folders" / f"{folder.stat().st_ino}.json"
        part = place.with_suffix(f".{os.getpid()}")
        part.write_text(json.dumps(found))
        os.rename(part, place)

    def forced(self, handle: int) -> None:
        path = Path(os.readlink(f"/proc/self/fd/{handle}"))
        if path.is_dir():
            self.entries(path)
        else:
            self.keep(path)

    def cut(self, choice: random.Random | None) -> None:
        after = self.root.with_name("after")
        self.copy(self.root, after, choice)
        shutil.rmtree(self.root)
        os.rename(after, self.root)
        shutil.rmtree(self.side)
        self.__init__(self.root, self.side)

    def copy(self, folder: Path, target: Path, choice: random.Random | None) -> None:
        target.mkdir(mode=0o700)
        place = self.side / "folders" / f"{folder.stat().st_ino}.json"
        kept = json.loads(place.read_text()) if place.exists() else {}
        now = {each.name: each.lstat().st_ino for each in folder.iterdir()}
        for name in sorted({*kept, *now}):
            number = now.get(name) if choice and choice.random() < 0.5 else kept.get(name)
            if number is None:
                continue
            if (folder / name).is_dir():
                self.copy(folder / name, target / name, choice)
                continue
            held = self.side / "files" / str(number)
            (target / name).write_bytes(held.read_bytes() if held.exists() else b"")


class World:
    def __init__(self, place: Path, names: tuple[str, ...] = NAMES) -> None:
        self.names = names
        self.place, self.root, self.log = place, place / "state", place / "log"
        self.root.mkdir()
        self.log.touch()
        self.numbers = Counter({name: 1 for name in names})
        self.closed: set[str] = set()
        self.chief = names[0]
        self.over: bool | None = False
        self.steps = place / "steps"
        with self.here():
            for name in names:
                mail.make(name)
        self.disk = Disk(self.root, place / "side")

    def here(self):
        return mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root)})

    def rules(self) -> mail.Rules:
        def facts(message: dict) -> dict | None:
            return None if self.over is None else {"saved": True, "work": len(self.worked(message["id"])), **({"over": True} if self.over else {})}

        return mail.Rules(lambda sender, receiver: sender == self.chief, facts)

    def worked(self, key: str) -> list[dict]:
        return [line for line in self.lines("worked") if line["key"] == key]

    def write(self, **line: object) -> None:
        handle = os.open(self.log, os.O_WRONLY | os.O_APPEND)
        os.write(handle, f"{json.dumps({**line, 'at': time.time()})}\n".encode())
        os.close(handle)

    def lines(self, what: str) -> list[dict]:
        return [line for line in map(json.loads, self.log.read_text().splitlines()) if line["what"] == what]

    def start(self, work: Callable[[], None], at: int = 0, with_signal: int = signal.SIGKILL, full: int = 0) -> int:
        child = os.fork()
        if child:
            return child
        status, count = 70, {"at": 0}
        try:
            with self.here():
                self.count(count, at, with_signal, full)
                work()
                self.steps.write_text(str(count["at"]))
            status = 0
        except BaseException as error:
            if not full or count["at"] < at:
                print(f"{type(error).__name__}: {error}", file=sys.stderr, flush=True)
        finally:
            os._exit(STOPPED if full and count["at"] >= at else status)

    def run(self, work: Callable[[], None], at: int = 0, full: int = 0) -> tuple[bool, int]:
        _, status = os.waitpid(self.start(work, at, full=full if at else 0), 0)
        if os.WIFSIGNALED(status) or os.waitstatus_to_exitcode(status) == STOPPED:
            return False, 0
        if status:
            raise AssertionError("a step ended with an error")
        return True, int(self.steps.read_text())

    def beside(self, work: Callable[[], None], other: Callable[[], None], at: int) -> bool:
        first = self.start(work, at, signal.SIGSTOP)
        _, status = os.waitpid(first, os.WUNTRACED)
        if not os.WIFSTOPPED(status):
            return False
        second = self.start(self.stops_once_at_a_taken_lock(other))
        os.waitid(os.P_PID, second, os.WEXITED | os.WSTOPPED | os.WNOWAIT)
        for child in (first, second):
            os.kill(child, signal.SIGCONT)
        if any([os.waitpid(child, 0)[1] for child in (first, second)]):
            raise AssertionError("two carriers at the same time ended with an error")
        return True

    @staticmethod
    def stops_once_at_a_taken_lock(work: Callable[[], None]) -> Callable[[], None]:
        real = fcntl.flock

        def flock(handle: IO[str], how: int) -> None:
            try:
                real(handle, how | fcntl.LOCK_NB)
            except BlockingIOError:
                fcntl.flock = real
                os.kill(os.getpid(), signal.SIGSTOP)
                real(handle, how)

        def call() -> None:
            fcntl.flock = flock
            work()

        return call

    def count(self, count: dict[str, int], at: int, with_signal: int, full: int) -> None:
        def before(real: Callable, name: str) -> Callable:
            def call(*given: object, **named: object) -> object:
                count["at"] += 1
                if full and at <= count["at"] < at + full and name != "unlink":
                    raise OSError(errno.ENOSPC, "No space left on device")
                if not full and count["at"] == at:
                    os.kill(os.getpid(), with_signal)
                if name == "fsync":
                    return self.disk.forced(given[0])
                return real(*given, **named)

            return call

        for name in ("fsync", "link", "unlink", "replace"):
            setattr(os, name, before(getattr(os, name), name))

    def send(self, sender: str, receiver: str, kind: str, text: str, **more: str) -> Callable[[], None]:
        def work() -> None:
            key, _ = mail.send(sender, receiver, kind, text, **more)
            self.write(what="told", key=key, text=text, of=None)
            mail.carry(self.rules())

        return work

    def read(self, name: str, carries: bool = True) -> Callable[[], None]:
        number = self.numbers[name]

        def work() -> None:
            handed, wrong, _ = mail.take(name, number, self.rules())
            for one in handed:
                self.write(what="handed", key=one.message["id"], reader=f"{number}-{name}", how=one.how, kind=one.message["kind"], text=one.message["text"])
            for one in handed:
                key = one.message["id"]
                if not one.was_read:
                    mail.tell(name, key, mail.READ)
                if one.message["kind"] == mail.ORDER and (one.how in (mail.NEW, mail.AGAIN) or one.how != mail.OVER and not self.worked(key)):
                    self.write(what="worked", key=key, reader=f"{number}-{name}")
            if wrong:
                raise AssertionError(wrong)
            if carries:
                mail.carry(self.rules())

        return work

    def reply(self, name: str, words: str, result: dict[str, str]) -> Callable[[], None]:
        def work() -> None:
            seen = {line["key"] for line in self.lines("handed") if line["reader"].endswith(f"-{name}")}
            for one, key in self.open(name):
                if key in seen and one["kind"] in result:
                    self.answer(name, words, key, result[one["kind"]])
            mail.carry(self.rules())

        return work

    def answer(self, name: str, words: str, asked: str, result: str) -> None:
        try:
            key, _ = mail.send(name, asked[9:], mail.ANSWER, words, of=asked, result=result)
            self.write(what="told", key=key, text=words, of=asked)
        except mail.SourceError:
            out = mail._part(name, "out")
            for one in filter(None, (self.loaded(out / key) for key in mail._own(out, name))):
                if one["of"] == asked:
                    self.write(what="told", key=one["id"], text=one["text"], of=asked)

    def withdraw(self, name: str, text: str) -> Callable[[], None]:
        def work() -> None:
            for message, _, _ in mail.states(name):
                key = message["id"]
                if message["text"] == text and message["kind"] != mail.ANSWER and not mail.is_over(name, key):
                    try:
                        _, wrong = mail.withdraw(name, mail.code(key), self.rules())
                    except mail.SourceError:
                        return
                    if wrong:
                        raise AssertionError(wrong)
                    return

        return work

    @staticmethod
    def loaded(path: Path) -> dict | None:
        try:
            return mail._load(path)
        except FileNotFoundError:
            return None

    def open(self, name: str) -> list[tuple[dict, str]]:
        place = mail._part(name, "in")
        return [(one, key) for one, key in ((self.loaded(place / key), key) for key in mail._names(place)) if one]

    def end(self, name: str) -> Callable[[], None]:
        def work() -> None:
            mail.close(name, REASON)
            mail.carry(self.rules())

        return work

    def back(self, name: str) -> Callable[[], None]:
        def work() -> None:
            mail.reopen(name)
            mail.carry(self.rules())

        return work

    def restart(self, *names: str) -> None:
        for name in names:
            self.numbers[name] += 1

    def settle(self) -> list[str]:
        closed = sorted(self.closed)
        for name in closed:
            self.run(self.end(name))
        self.talk()
        with self.here():
            found = self.waiting()
        for name in closed:
            self.closed.discard(name)
            self.restart(name)
            self.run(self.back(name))
        self.talk()
        with self.here():
            return found + self.wrong()

    def talk(self) -> None:
        for _ in range(3):
            for name in self.living():
                self.run(self.read(name))
                self.run(self.reply(name, f"end of {name}", {mail.ORDER: "done", mail.QUESTION: "answered"}))

    def living(self) -> list[str]:
        return [name for name in self.names if name not in self.closed]

    def states(self) -> dict[str, tuple[dict, str, str]]:
        return {row[0]["id"]: row for name in self.names for row in mail.states(name)}

    def waiting(self) -> list[str]:
        found, states = [], self.states()
        for name in sorted(self.closed):
            here = {key: one for one, key in self.open(name)}
            for key, (message, state, reason) in states.items():
                if message["to"] != name or mail.is_over(key[9:], key):
                    continue
                if key not in here:
                    found.append(f"dropped: {key} is {state} ({reason})")
                elif message["kind"] == mail.ANSWER:
                    if not reason.endswith(f"{name} has ended, and nobody takes its messages yet"):
                        found.append(f"without a word to the sender: {key} is {state} ({reason})")
                elif not mail._was_read(name, message) and not (reason.startswith(f"{name} ended at ") and mail._held(key[9:], f"{key}~{mail.GONE}")):
                    found.append(f"the sender does not know that {name} is gone: {key} is {state} ({reason})")
        return found

    def wrong(self) -> list[str]:
        found, handed, told, states = [], self.lines("handed"), self.lines("told"), self.states()
        for line in told:
            if line["key"] not in states or any(states[line["key"]][0][field] != line[field] for field in ("text", "of")):
                found.append(f"lost: {line['key']} was told as stored")
        got = {line["key"] for line in handed}
        for key, (message, state, reason) in states.items():
            if not mail.is_over(key[9:], key):
                found.append(f"no end: {key} is {state}")
                continue
            by = mail._load(mail._part(key[9:], "receipt") / f"{key}~{mail.END}")["by"]
            if message["kind"] in mail.RESULTS and state in mail.RESULTS[message["kind"]]:
                fits = by in states and states[by][0]["of"] == key
            elif state == mail.WITHDRAWN:
                fits = by == message["from"] and message["kind"] != mail.ANSWER
                found += self.withdrawn(message, key in got, got)
            else:
                fits = state == mail.REFUSED and key not in got or state == mail.READ and message["kind"] not in mail.RESULTS
            if not fits:
                found.append(f"an end that nobody gave: {key} is {state}")
            if state not in (mail.REFUSED, mail.WITHDRAWN) and key not in got:
                found.append(f"not handed over: {key} is {state}")
            if state == mail.REFUSED and (not reason or f"{key}~{mail.END}" not in got):
                found.append(f"not told or no reason: {key} is {state}")
            if message["of"] in states and state != mail.REFUSED and self.ended_by(message["of"]) != key:
                found.append(f"an answer was taken after the end: {key}")
        found += [f"the notice says something else: {key}" for key, said in self.notices() if said != states[key][1:]]
        again = Counter((line["key"], line["reader"]) for line in handed if line["how"] != mail.STILL_OPEN)
        again += Counter((line["key"], "a second session as new") for line in handed if line["how"] == mail.NEW)
        found += [f"twice: {key} to {reader}" for (key, reader), count in again.items() if count > 1]
        done = Counter(line["key"] for line in self.lines("worked"))
        found += [f"work done twice: {key}" for key, count in done.items() if count > 1]
        for name in self.living():
            found += [f"left in the box of {name}: {key}" for _, key in self.open(name)]
        return found + self.mixed(handed)

    @staticmethod
    def mixed(handed: list[dict]) -> list[str]:
        first: dict[tuple[str, str], list[str]] = {}
        for line in handed:
            key, name = line["key"], line["reader"].partition("-")[2]
            if mail.MESSAGE.fullmatch(key) and not mail._held(key[9:], f"{key}~{mail.STUCK}"):
                keys = first.setdefault((name, key[9:]), [])
                keys += [key] if key not in keys else []
        return [f"not in order: {name} got {keys}" for (name, _), keys in first.items() if keys != sorted(keys)]

    def withdrawn(self, message: dict, was_handed: bool, got: set[str]) -> list[str]:
        key, name = message["id"], message["to"]
        end = mail._load(mail._part(key[9:], "receipt") / f"{key}~{mail.END}")
        found = [f"handed over after the withdrawal: {key}" for each in mail._given(name, key) if mail._load(mail._part(name, "given") / each)["at"] > end["at"]]
        if was_handed and f"{key}~{mail.WITHDRAWN}" not in got:
            found.append(f"not told to stop: {key}")
        overtook = any(line["of"] == key and line["at"] < end["at"] for line in self.lines("told"))
        return found + ([f"a withdrawal overtook the answer: {key}"] if overtook else [])

    @staticmethod
    def ended_by(key: str) -> str | None:
        return mail._load(mail._part(key[9:], "receipt") / f"{key}~{mail.END}")["by"] if mail.is_over(key[9:], key) else None

    def notices(self) -> list[tuple[str, tuple[str, str]]]:
        found = []
        for name in self.names:
            for part in ("in", "ended"):
                for key in mail._names(mail._part(name, part)):
                    if key.endswith(f"~{mail.END}"):
                        one = mail._load(mail._part(name, part) / key)
                        found.append((key.rpartition("~")[0], (one["state"], one["reason"])))
        return found


def story(world: World) -> list[tuple[str, Callable[[], Callable[[], None]], Callable[[], None]]]:
    both = {mail.ORDER: "done", mail.QUESTION: "answered"}
    boss, other, one, two = world.names

    def step(name: str, make: Callable[[], Callable[[], None]], before: Callable[[], None] = lambda: None) -> tuple:
        return name, make, before

    def gone(name: str, chief: str | None = None) -> Callable[[], None]:
        def change() -> None:
            world.closed.add(name)
            world.chief = chief or world.chief

        return change

    def here(name: str) -> Callable[[], None]:
        def change() -> None:
            world.closed.discard(name)
            world.restart(name)

        return change

    return [
        step("O1 orders", lambda: world.send(boss, one, mail.ORDER, "plant a tree", record="demo-1")),
        step("O1 asks", lambda: world.send(boss, one, mail.QUESTION, "which tree?")),
        step("O1 asks more", lambda: world.send(boss, one, mail.QUESTION, "how high?")),
        step("O1 orders W2", lambda: world.send(boss, two, mail.ORDER, "dig a hole", record="demo-2")),
        step("O2 orders without the right", lambda: world.send(other, two, mail.ORDER, "fill the hole", record="demo-3")),
        step("W1 notes", lambda: world.send(one, boss, mail.NOTE, "good morning")),
        step("W1 reads", lambda: world.read(one)),
        step("W1 reads again after a restart", lambda: world.read(one), lambda: world.restart(one)),
        step("O1 ends", lambda: world.end(boss), gone(boss, other)),
        step("W1 answers", lambda: world.reply(one, "yes", both)),
        step("W2 reads", lambda: world.read(two)),
        step("W2 declines", lambda: world.reply(two, "no spade", {mail.ORDER: "declined"})),
        step("O2 reads", lambda: world.read(other)),
        step("O2 asks", lambda: world.send(other, two, mail.QUESTION, "why?")),
        step("W2 ends", lambda: world.end(two), gone(two)),
        step("O2 notes", lambda: world.send(other, two, mail.NOTE, "are you there?")),
        step("O2 reads the end", lambda: world.read(other)),
        step("O1 comes back", lambda: world.back(boss), here(boss)),
        step("O1 reads", lambda: world.read(boss)),
    ]


STEPS = 19


def play(place: Path, at_step: int, at_write: int, cut: bool, choice: random.Random | None, names: tuple[str, ...], turn: bool, full: int) -> tuple[bool, list[str]]:
    world = World(place, names)
    reached = False
    for number, (_, make, before) in enumerate(story(world)):
        before()
        whole, _ = world.run(make(), at_write if number == at_step else 0, full)
        if not whole:
            reached = True
            if cut:
                world.disk.cut(choice)
                world.restart(*world.living())
            chief = world.chief
            if turn:
                world.chief = next(name for name in names[:2] if name != chief)
                world.run(lambda: mail.carry(world.rules()))
                world.chief = chief
            world.run(make())
    wrong = world.settle()
    boss = names[0]
    got = Counter(line["text"] for line in world.lines("handed") if line["reader"].endswith(f"-{boss}"))
    with world.here():
        ended = {message["text"] for message, state, _ in mail.states(boss) if state == mail.REFUSED}
        stored = Counter((name, message["to"], message["text"], message["of"]) for name in names for message, state, _ in mail.states(name) if state != mail.REFUSED)
    if not turn:
        wrong += ["an order without the right was handed over" for line in world.lines("handed") if line["kind"] == mail.ORDER and line["text"] == "fill the hole"]
    if not ended:
        wrong += [f"the session that came back did not get: {text}" for text in ("yes", "no spade") if not got[text]]
    wrong += [f"stored twice: {text}" for (_, _, text, _), count in stored.items() if count > 1]
    return reached, wrong


def every(cut: bool = False, seed: int | None = None, steps: range = range(STEPS), stride: int = 1, first: bool = False, names: tuple[str, ...] = NAMES, turn: bool = False, full: int = 0) -> tuple[int, list[str]]:
    count, wrong = 0, []
    for at_step in steps:
        at_write = 1 + 7 * at_step % stride
        while True:
            with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place:
                choice = random.Random(f"{seed}-{at_step}-{at_write}") if seed is not None else None
                reached, found = play(Path(place), at_step, at_write, cut, choice, names, turn, full)
            wrong += [f"step {at_step + 1}, write {at_write}: {each}" for each in found]
            if first and wrong:
                return count, wrong
            if not reached:
                break
            count += 1
            at_write += stride
    return count, wrong


def two_carriers(stride: int = 1, names: tuple[str, ...] = NAMES, only: tuple[int, ...] = range(9)) -> tuple[int, list[str]]:
    count, wrong, (boss, _, one, two) = 0, [], names
    both = {mail.ORDER: "done", mail.QUESTION: "answered"}
    pairs = (
        lambda world: (world.send(one, two, mail.ORDER, "no right", record="demo-1"), world.read(one)),
        lambda world: (world.send(boss, one, mail.QUESTION, "which tree?"), world.read(one)),
        lambda world: (world.reply(two, "a deep one", both), world.read(boss)),
        lambda world: (world.read(two), world.end(one)),
        lambda world: (world.read(two), world.read(two)),
        lambda world: (world.reply(two, "a deep one", both), world.reply(two, "a small one", both)),
        lambda world: (world.reply(two, "a deep one", both), world.withdraw(boss, "which hole?")),
        lambda world: (world.read(two), world.withdraw(boss, "which hole?")),
        lambda world: (world.withdraw(boss, "which hole?"), world.reply(two, "a deep one", both)),
    )
    for number in only:
        at = 1 + 5 * number % stride
        while True:
            with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place:
                world = World(Path(place), names)
                world.run(world.send(boss, two, mail.QUESTION, "which hole?"))
                if number in (2, 5, 6, 8):
                    world.run(world.read(two, carries=number != 8))
                work, other = pairs[number](world)
                if number == 3:
                    world.closed.add(one)
                try:
                    stopped = world.beside(work, other, at)
                    found = world.settle() if stopped else []
                except AssertionError as error:
                    stopped, found = True, [str(error)]
            wrong += [f"pair {number + 1}, write {at}: {each}" for each in found]
            if not stopped:
                break
            count += 1
            at += stride
    return count, wrong


def half_sent() -> list[str]:
    wrong, whole, at = [], False, 0
    while not whole:
        at += 1
        with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place:
            world = World(Path(place))
            boss, _, one, _ = world.names
            if world.run(world.send(one, boss, mail.NOTE, "half sent"), 3)[0]:
                raise AssertionError("the sender was not stopped")
            whole, _ = world.run(lambda: mail.carry(world.rules()), at)
            world.disk.cut(None)
            world.restart(*world.living())
            wrong += [f"write {at} of the carrier: {each}" for each in world.settle()]
    return wrong


def flood(world: World) -> tuple[list[Callable[[], Callable[[], None]]], Callable[[], list[str]]]:
    boss, other, one, two = world.names

    def pile() -> None:
        for number in range(mail.FULL):
            key, _ = mail.send(two, boss, mail.QUESTION, f"flood {number}")
            world.write(what="told", key=key, text=f"flood {number}", of=None)
        for number in range(mail.FULL, 2 * mail.FULL):
            past = f"{number + 11:08d}-{two}"
            mail._put(mail._part(two, "out"), past, {"id": past, "from": two, "to": boss, "kind": mail.QUESTION, "text": f"flood {number}", "of": None, "result": None, "record": None})
        mail.carry(world.rules())

    def check() -> list[str]:
        ends = {message["text"]: state for message, state, _ in world.states().values()}
        texts = [line["text"] for line in world.lines("handed") if line["how"] == mail.NEW and line["key"].endswith(two) and line["reader"].endswith(boss)]
        wrong = [f"{text} is {ends[text]}" for text in ("may I?", "plant a tree") if ends[text] == mail.REFUSED]
        return wrong + ([] if texts == sorted(texts) else [f"not in order: {texts}"])

    return [
        lambda: pile,
        lambda: world.send(one, boss, mail.QUESTION, "may I?"),
        lambda: world.send(boss, one, mail.ORDER, "plant a tree", record="demo-1"),
        lambda: world.read(boss),
        lambda: world.read(boss),
    ], check


def taken_back(world: World) -> tuple[list[Callable[[], Callable[[], None]]], Callable[[], list[str]]]:
    boss, _, one, two = world.names

    def key_of(text: str) -> str:
        return min(key for key, (message, _, _) in world.states().items() if message["text"] == text)

    def done() -> None:
        world.answer(one, "it stands", key_of("plant a tree"), "done")

    def late() -> None:
        world.answer(two, "it is deep", key_of("dig a hole"), "done")
        mail.carry(world.rules())

    def check() -> list[str]:
        ends = {message["text"]: (state, reason) for message, state, reason in world.states().values()}
        too_late = f"Too late, this order was withdrawn. Send what you found as a new message to {boss}."
        wanted = {"plant a tree": ("done", ""), "dig a hole": (mail.WITHDRAWN, ""), "it is deep": (mail.REFUSED, too_late)}
        return [f"{text} is {ends.get(text)}" for text, end in wanted.items() if ends.get(text) != end]

    return [
        lambda: world.send(boss, one, mail.ORDER, "plant a tree", record="demo-1"),
        lambda: world.send(boss, two, mail.ORDER, "dig a hole", record="demo-2"),
        lambda: world.read(one),
        lambda: world.read(two),
        lambda: done,
        lambda: world.withdraw(boss, "plant a tree"),
        lambda: world.withdraw(boss, "dig a hole"),
        lambda: late,
        lambda: world.read(two),
    ], check


def gone_and_back(world: World) -> tuple[list[Callable[[], Callable[[], None]]], Callable[[], list[str]]]:
    boss, _, one, _ = world.names
    both = {mail.ORDER: "done", mail.QUESTION: "answered"}

    def gone() -> Callable[[], None]:
        world.closed.add(one)
        return world.end(one)

    def back() -> Callable[[], None]:
        world.closed.discard(one)
        world.restart(one)
        return world.back(one)

    def check() -> list[str]:
        ends = {message["text"]: state for message, state, _ in world.states().values()}
        wanted = {"plant a tree": "done", "which hole?": "answered"}
        return [f"{text} is {ends.get(text)}" for text, state in wanted.items() if ends.get(text) != state]

    return [
        lambda: world.send(boss, one, mail.ORDER, "plant a tree", record="demo-1"),
        lambda: world.read(one),
        gone,
        lambda: world.send(boss, one, mail.QUESTION, "which hole?"),
        lambda: world.read(boss),
        lambda: world.reply(one, "it stands", both),
        back,
        lambda: world.read(one),
        lambda: world.reply(one, "the deep one", both),
    ], check


def two_bobs(world: World) -> tuple[list[Callable[[], Callable[[], None]]], Callable[[], list[str]]]:
    boss, _, bob, _ = world.names

    def gone() -> Callable[[], None]:
        world.closed.add(bob)
        return world.end(bob)

    def back() -> Callable[[], None]:
        world.closed.discard(bob)
        world.restart(bob)
        return world.back(bob)

    def late() -> None:
        old = min(key for key, (message, _, _) in world.states().items() if message["text"] == "which tree?")
        for words in ("an oak", "a fir"):
            key, _ = mail.send(boss, bob, mail.ANSWER, words, of=old, result="answered")
            world.write(what="told", key=key, text=words, of=old)
            mail.carry(world.rules())

    def check() -> list[str]:
        ends = {message["text"]: mail._load(mail._part(bob, "receipt") / f"{key}~{mail.END}")["by"] for key, (message, _, _) in world.states().items() if message["from"] == bob}
        by = {text: mail._mine(boss, key)["text"] for text, key in ends.items()}
        return [] if by == {"which tree?": "an oak", "which hole?": f"end of {boss}"} else [f"an answer went to the wrong question: {by}"]

    return [
        lambda: world.send(bob, boss, mail.QUESTION, "which tree?"),
        lambda: world.read(boss),
        gone,
        back,
        lambda: world.send(bob, boss, mail.QUESTION, "which hole?"),
        lambda: late,
        lambda: world.read(bob),
    ], check


def scene(make: Callable, cut: bool = False, stride: int = 1, names: tuple[str, ...] = NAMES, first: bool = False, full: int = 0, only: int | None = None) -> tuple[int, list[str]]:
    count, wrong, at_step, more = 0, [], only or 0, True
    while more:
        at_write = 1 + 3 * at_step % stride
        whole = False
        while not whole:
            with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place, mock.patch.object(mail, "FULL", 3):
                world, whole = World(Path(place), names), True
                steps, check = make(world)
                for number, step in enumerate(steps):
                    if not world.run(step(), at_write if number == at_step else 0, full)[0]:
                        whole = False
                        if cut:
                            world.disk.cut(None)
                            world.restart(*world.living())
                        world.run(step())
                found = world.settle()
                with world.here():
                    found = found or check()
            wrong += [f"step {at_step + 1}, write {at_write}: {each}" for each in found]
            if first and wrong:
                return count, wrong
            count += not whole
            at_write += stride
        at_step += 1
        more = only is None and at_step < len(steps)
    return count, wrong


def many_notes(count: int, names: tuple[str, ...] = NAMES) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place:
        world = World(Path(place), names)
        boss, _, one, _ = names
        for number in range(count):
            world.run(world.send(one, boss, mail.NOTE, f"note {number}"))
            world.run(world.read(boss, carries=False))
        world.run(world.send(one, boss, mail.QUESTION, "done?"))
        with world.here():
            return [f"{message['text']}: {state}" for message, state, _ in mail.states(one) if state == mail.REFUSED]


def at_random(seed: int, moves: int = 40) -> list[str]:
    choice = random.Random(seed)
    with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place:
        world = World(Path(place), choice.choice((NAMES, TURNED)))
        for number in range(moves):
            names = world.living()
            name = choice.choice(names)
            other = choice.choice([each for each in world.names if each != name])
            what = choice.choices(("note", "question", "order", "read", "reply", "restart", "end", "back", "right", "withdraw", "facts"), (4, 4, 4, 8, 6, 2, 1, 1, 1, 2, 1))[0]
            if what == "end" and len(names) > 2:
                world.closed.add(name)
                work = world.end(name)
            elif what == "back" and world.closed:
                name = choice.choice(sorted(world.closed))
                world.closed.discard(name)
                world.restart(name)
                work = world.back(name)
            elif what in ("note", "question"):
                work = world.send(name, other, what, f"{what} {choice.randrange(3)}")
            elif what == "order":
                work = world.send(name, other, what, f"order {choice.randrange(3)}", record="demo-1")
            elif what == "withdraw":
                work = world.withdraw(name, f"{choice.choice(('note', 'question', 'order'))} {choice.randrange(3)}")
            elif what == "reply":
                ways = {mail.ORDER: choice.choice(mail.RESULTS[mail.ORDER]), mail.QUESTION: choice.choice(mail.RESULTS[mail.QUESTION])}
                work = world.reply(name, f"reply {choice.randrange(3)}", ways)
            else:
                if what == "right":
                    world.chief = choice.choice(world.names)
                if what == "facts":
                    world.over = choice.choice((False, True, None))
                if what == "restart":
                    world.restart(name)
                work = world.read(name)
            full = choice.choice((0, 0, ONCE, FROM_NOW_ON))
            if not world.run(work, choice.randrange(1, 60) if choice.random() < 0.5 else 0, full)[0]:
                if not full and choice.random() < 0.5:
                    world.disk.cut(choice if choice.random() < 0.7 else None)
                    world.restart(*world.living())
                if what == "back" or choice.random() < 0.7:
                    world.run(work if what != "read" else world.read(name))
            elif choice.random() < 0.1:
                world.disk.cut(choice)
                world.restart(*world.living())
        return [f"seed {seed}: {each}" for each in world.settle()]


def main() -> int:
    seed, rounds = int(sys.argv[1]) if len(sys.argv) > 1 else int(time.time()), int(sys.argv[2]) if len(sys.argv) > 2 else 100
    print(f"seed {seed}, {rounds} random orders", flush=True)
    wrong = [each for number in range(rounds) for each in at_random(seed + number)]
    print("\n".join(wrong) or "nothing lost, nothing twice, each message has an end")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
