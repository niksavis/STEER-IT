import errno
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
from unittest import mock

from steer_it import mail

NAMES = ("O1", "O2", "W1", "W2")
TURNED = ("Z1", "Z2", "A1", "A2")
REASON = "The session has ended."
WAIT = 0.1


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
        found = {each.name: each.lstat().st_ino for each in folder.iterdir()}
        place = self.side / "folders" / f"{folder.stat().st_ino}.json"
        place.with_suffix(".part").write_text(json.dumps(found))
        os.rename(place.with_suffix(".part"), place)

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
        self.steps = place / "steps"
        with self.here():
            for name in names:
                mail.make(name)
        self.disk = Disk(self.root, place / "side")

    def here(self):
        return mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root)})

    def rules(self) -> mail.Rules:
        return mail.Rules(lambda sender, receiver: sender == self.chief, lambda message: {"saved": True, "work": len(self.worked(message["id"]))})

    def worked(self, key: str) -> list[dict]:
        return [line for line in self.lines("worked") if line["key"] == key]

    def write(self, **line: object) -> None:
        handle = os.open(self.log, os.O_WRONLY | os.O_APPEND)
        os.write(handle, f"{json.dumps(line)}\n".encode())
        os.close(handle)

    def lines(self, what: str) -> list[dict]:
        return [line for line in map(json.loads, self.log.read_text().splitlines()) if line["what"] == what]

    def start(self, work: Callable[[], None], at: int = 0, with_signal: int = signal.SIGKILL) -> int:
        child = os.fork()
        if child:
            return child
        status = 70
        try:
            with self.here():
                count = self.count(at, with_signal)
                work()
                self.steps.write_text(str(count["at"]))
            status = 0
        except BaseException as error:
            print(f"{type(error).__name__}: {error}", file=sys.stderr, flush=True)
        finally:
            os._exit(status)

    def run(self, work: Callable[[], None], at: int = 0) -> tuple[bool, int]:
        _, status = os.waitpid(self.start(work, at), 0)
        if os.WIFSIGNALED(status):
            return False, 0
        if status:
            raise AssertionError("a step ended with an error")
        return True, int(self.steps.read_text())

    def beside(self, work: Callable[[], None], other: Callable[[], None], at: int) -> bool:
        first = self.start(work, at, signal.SIGSTOP)
        _, status = os.waitpid(first, os.WUNTRACED)
        if not os.WIFSTOPPED(status):
            return False
        second = self.start(other)
        ends = time.monotonic() + WAIT
        while time.monotonic() < ends and not os.waitid(os.P_PID, second, os.WEXITED | os.WNOHANG | os.WNOWAIT):
            time.sleep(0.005)
        os.kill(first, signal.SIGCONT)
        if any([os.waitpid(child, 0)[1] for child in (first, second)]):
            raise AssertionError("two carriers at the same time ended with an error")
        return True

    def count(self, at: int, with_signal: int) -> dict:
        count = {"at": 0}

        def before(real: Callable, forced: bool = False) -> Callable:
            def call(*given: object, **named: object) -> object:
                count["at"] += 1
                if count["at"] == at:
                    os.kill(os.getpid(), with_signal)
                if forced:
                    return self.disk.forced(given[0])
                return real(*given, **named)

            return call

        for name in ("fsync", "link", "unlink", "replace"):
            setattr(os, name, before(getattr(os, name), name == "fsync"))
        return count

    def send(self, sender: str, receiver: str, kind: str, text: str, **more: str) -> Callable[[], None]:
        def work() -> None:
            key, _ = mail.send(sender, receiver, kind, text, **more)
            self.write(what="told", key=key, text=text, of=None)
            mail.carry(self.rules())

        return work

    def read(self, name: str, carries: bool = True) -> Callable[[], None]:
        number = self.numbers[name]

        def work() -> None:
            handed, wrong = mail.take(name, number, self.rules())
            if wrong:
                raise AssertionError(wrong)
            for one in handed:
                key = one.message["id"]
                self.write(what="handed", key=key, reader=f"{number}-{name}", how=one.how, kind=one.message["kind"], text=one.message["text"])
                if not one.was_read:
                    mail.tell(name, key, mail.READ)
                if one.message["kind"] == mail.ORDER and (one.how in (mail.NEW, mail.AGAIN) or not self.worked(key)):
                    self.write(what="worked", key=key, reader=f"{number}-{name}")
            if carries:
                mail.carry(self.rules())

        return work

    def reply(self, name: str, words: str, result: dict[str, str]) -> Callable[[], None]:
        def work() -> None:
            seen = {line["key"] for line in self.lines("handed") if line["reader"].endswith(f"-{name}")}
            for one, key in self.open(name):
                if key in seen and one["kind"] in result:
                    if mail.is_over(one["from"], key) and not self.answers(name, key, "out", "sent"):
                        self.write(what="late", key=key, reader=name)
                    try:
                        answer, _ = mail.send(name, one["from"], mail.ANSWER, words, of=key, result=result[one["kind"]])
                        self.write(what="told", key=answer, text=words, of=key)
                    except mail.SourceError:
                        [first] = self.answers(name, key, "out")
                        self.write(what="told", key=first["id"], text=first["text"], of=key)
            mail.carry(self.rules())

        return work

    def answers(self, name: str, asked: str, *parts: str) -> list[dict]:
        there = [mail._load(mail._part(name, part) / key) for part in parts for key in mail._own(mail._part(name, part), name)]
        return [one for one in there if one["of"] == asked]

    def open(self, name: str) -> list[tuple[dict, str]]:
        return [(mail._load(mail._part(name, "in") / key), key) for key in mail._names(mail._part(name, "in"))]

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
            found += [f"{key} waits for {name}, which has ended" for key, one in here.items() if one["kind"] not in (mail.ANSWER, mail.NOTICE)]
            for key, (message, state, reason) in states.items():
                if message["to"] == name and not mail.is_over(key[9:], key) and (key not in here or (state, reason) != ("stored", f"{name} has ended, and nobody takes its messages yet")):
                    found.append(f"dropped or without a word to the sender: {key} is {state} ({reason})")
        return found

    def wrong(self) -> list[str]:
        found, handed, states = [], self.lines("handed"), self.states()
        for line in self.lines("told"):
            if line["key"] not in states or any(states[line["key"]][0][field] != line[field] for field in ("text", "of")):
                found.append(f"lost: {line['key']} was told as stored")
        got = {line["key"] for line in handed}
        late = {(line["key"], line["reader"]) for line in self.lines("late")}
        for key, (message, state, reason) in states.items():
            if not mail.is_over(key[9:], key):
                found.append(f"no end: {key} is {state}")
            if state in (mail.READ, "done", "declined", "answered") and key not in got:
                found.append(f"not handed over: {key} is {state}")
            if state in (mail.REFUSED, mail.NOT_REACHABLE, mail.NOT_KNOWN) and f"{key}~{mail.END}" not in got:
                found.append(f"not told: {key} is {state}")
            if message["of"] and (message["of"], message["from"]) not in late and state == mail.REFUSED and reason.endswith(f": {mail.NOT_REACHABLE}."):
                found.append(f"an end overtook the answer: {key}")
            if message["of"] in states and state in (mail.READ, mail.DELIVERED, "stored") and states[message["of"]][1] != mail.NOT_KNOWN:
                end = mail._load(mail._part(message["of"][9:], "receipt") / f"{message['of']}~{mail.END}") if mail.is_over(message["of"][9:], message["of"]) else {"by": None}
                if end["by"] != key:
                    found.append(f"an answer was taken after the end: {key}")
            if state in (mail.REFUSED, mail.NOT_REACHABLE) and not reason:
                found.append(f"no reason: {key} is {state}")
        found += [f"the notice says something else: {key}" for key, said in self.notices() if said != states[key][1:]]
        again = Counter((line["key"], line["reader"]) for line in handed if line["how"] != mail.STILL_OPEN)
        again += Counter((line["key"], "a second session as new") for line in handed if line["how"] == mail.NEW)
        found += [f"twice: {key} to {reader}" for (key, reader), count in again.items() if count > 1]
        done = Counter(line["key"] for line in self.lines("worked"))
        found += [f"work done twice: {key}" for key, count in done.items() if count > 1]
        for name in self.living():
            found += [f"left in the box of {name}: {key}" for _, key in self.open(name)]
        return found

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


def play(place: Path, at_step: int, at_write: int, cut: bool, choice: random.Random | None, names: tuple[str, ...], turn: bool) -> tuple[bool, list[str]]:
    world = World(place, names)
    reached = False
    for number, (_, make, before) in enumerate(story(world)):
        before()
        whole, _ = world.run(make(), at_write if number == at_step else 0)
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
        ended = {message["text"] for message, state, _ in mail.states(boss) if state in (mail.REFUSED, mail.NOT_REACHABLE)}
        stored = Counter((name, message["to"], message["text"], message["of"]) for name in names for message, state, _ in mail.states(name) if state not in (mail.NOT_REACHABLE, mail.REFUSED))
    if not turn:
        wrong += ["an order without the right was handed over" for line in world.lines("handed") if line["kind"] == mail.ORDER and line["text"] == "fill the hole"]
    if not ended:
        wrong += [f"the session that came back did not get: {text}" for text in ("yes", "no spade") if not got[text]]
    wrong += [f"stored twice: {text}" for (_, _, text, _), count in stored.items() if count > 1]
    return reached, wrong


def every(cut: bool = False, seed: int | None = None, steps: range = range(STEPS), stride: int = 1, first: bool = False, names: tuple[str, ...] = NAMES, turn: bool = False) -> tuple[int, list[str]]:
    count, wrong = 0, []
    for at_step in steps:
        at_write = 1 + 7 * at_step % stride
        while True:
            with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place:
                choice = random.Random(f"{seed}-{at_step}-{at_write}") if seed is not None else None
                reached, found = play(Path(place), at_step, at_write, cut, choice, names, turn)
            wrong += [f"step {at_step + 1}, write {at_write}: {each}" for each in found]
            if first and wrong:
                return count, wrong
            if not reached:
                break
            count += 1
            at_write += stride
    return count, wrong


def two_carriers(stride: int = 1, names: tuple[str, ...] = NAMES) -> tuple[int, list[str]]:
    count, wrong, (boss, _, one, two) = 0, [], names
    pairs = (
        lambda world: (world.send(one, two, mail.ORDER, "no right", record="demo-1"), world.read(one)),
        lambda world: (world.send(boss, one, mail.QUESTION, "which tree?"), world.read(one)),
        lambda world: (world.reply(two, "a deep one", {mail.QUESTION: "answered"}), world.read(boss)),
        lambda world: (world.read(two), world.end(one)),
    )
    for number, pair in enumerate(pairs):
        at = 1 + 5 * number % stride
        while True:
            with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place:
                world = World(Path(place), names)
                world.run(world.send(boss, two, mail.QUESTION, "which hole?"))
                if number == 2:
                    world.run(world.read(two))
                work, other = pair(world)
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
        for number in range(6):
            key, _ = mail.send(two, boss, mail.QUESTION, f"flood {number}")
            world.write(what="told", key=key, text=f"flood {number}", of=None)
            if number % 3 == 2:
                mail.carry(world.rules())

    def check() -> list[str]:
        ends = {message["text"]: state for message, state, _ in world.states().values()}
        texts = [line["text"] for line in world.lines("handed") if line["how"] == mail.NEW and line["key"].endswith(two) and line["reader"].endswith(boss)]
        wrong = [f"{text} is {ends[text]}" for text in ("may I?", "plant a tree") if ends[text] in (mail.REFUSED, mail.NOT_REACHABLE)]
        return wrong + ([] if texts == sorted(texts) else [f"not in order: {texts}"])

    return [
        lambda: pile,
        lambda: world.send(one, boss, mail.QUESTION, "may I?"),
        lambda: world.send(boss, one, mail.ORDER, "plant a tree", record="demo-1"),
        lambda: world.read(boss),
        lambda: world.read(boss),
    ], check


def backlog(world: World) -> tuple[list[Callable[[], Callable[[], None]]], Callable[[], list[str]]]:
    boss, other, one, two = world.names

    def pile(name: str) -> Callable[[], None]:
        def work() -> None:
            for number in range(3):
                key, _ = mail.send(name, other, mail.NOTE, f"log {number}")
                world.write(what="told", key=key, text=f"log {number}", of=None)
            for message, asked in world.open(name):
                if message["kind"] == mail.ORDER:
                    key, _ = mail.send(name, boss, mail.ANSWER, f"done by {name}", of=asked, result="done")
                    world.write(what="told", key=key, text=f"done by {name}", of=asked)

        return work

    def gone() -> Callable[[], None]:
        world.closed.add(one)
        return world.end(one)

    def again() -> Callable[[], None]:
        world.restart(two)
        return world.read(two)

    def check() -> list[str]:
        ends = {message["text"]: state for message, state, _ in world.states().values()}
        wanted = {"plant a tree": "done", "dig a hole": "done", f"done by {one}": mail.READ, f"done by {two}": mail.READ}
        return [f"{text} is {ends.get(text)}" for text, state in wanted.items() if ends.get(text) != state]

    return [
        lambda: world.send(boss, one, mail.ORDER, "plant a tree", record="demo-1"),
        lambda: world.send(boss, two, mail.ORDER, "dig a hole", record="demo-2"),
        lambda: world.read(one),
        lambda: world.read(two),
        lambda: pile(one),
        lambda: pile(two),
        gone,
        again,
        lambda: world.read(boss),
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


def scene(make: Callable, cut: bool = False, stride: int = 1, names: tuple[str, ...] = NAMES, first: bool = False) -> tuple[int, list[str]]:
    count, wrong, at_step, more = 0, [], 0, True
    while more:
        at_write = 1 + 3 * at_step % stride
        whole = False
        while not whole:
            with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place, mock.patch.object(mail, "FULL", 3):
                world, whole = World(Path(place), names), True
                steps, check = make(world)
                for number, step in enumerate(steps):
                    if not world.run(step(), at_write if number == at_step else 0)[0]:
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
        more = at_step < len(steps)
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
            what = choice.choices(("note", "question", "order", "read", "reply", "restart", "end", "back", "right"), (4, 4, 4, 8, 6, 2, 1, 1, 1))[0]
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
            elif what == "reply":
                ways = {mail.ORDER: choice.choice(mail.RESULTS[mail.ORDER]), mail.QUESTION: choice.choice(mail.RESULTS[mail.QUESTION])}
                work = world.reply(name, f"reply {choice.randrange(3)}", ways)
            else:
                if what == "right":
                    world.chief = choice.choice(world.names)
                if what == "restart":
                    world.restart(name)
                work = world.read(name)
            if not world.run(work, choice.randrange(1, 60) if choice.random() < 0.5 else 0)[0]:
                if choice.random() < 0.5:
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
