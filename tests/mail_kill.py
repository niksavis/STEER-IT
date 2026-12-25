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

GOAL, FIRST, SECOND, ONE, TWO = "G", "O1", "O2", "W1", "W2"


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
    def __init__(self, place: Path) -> None:
        self.place, self.root, self.log = place, place / "state", place / "log"
        self.root.mkdir()
        self.log.touch()
        self.numbers = Counter({name: 1 for name in (FIRST, SECOND, ONE, TWO)})
        self.closed: set[str] = set()
        self.holder = FIRST
        self.steps = place / "steps"
        with self.here():
            mail.make(GOAL, is_goal=True)
            for name in (FIRST, SECOND):
                mail.make(name, "orchestrator", GOAL)
            for name in (ONE, TWO):
                mail.make(name, "worker", GOAL)
        self.disk = Disk(self.root, place / "side")

    def here(self):
        return mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root)})

    def rules(self) -> mail.Rules:
        return mail.Rules(lambda goal: self.holder, lambda sender, receiver: sender == self.holder, lambda message: {"saved": True, "work": len(self.worked(message["id"]))})

    def worked(self, key: str) -> list[dict]:
        return [line for line in self.lines("worked") if line["key"] == key]

    def write(self, **line: object) -> None:
        handle = os.open(self.log, os.O_WRONLY | os.O_APPEND)
        os.write(handle, f"{json.dumps(line)}\n".encode())
        os.close(handle)

    def lines(self, what: str) -> list[dict]:
        return [line for line in map(json.loads, self.log.read_text().splitlines()) if line["what"] == what]

    def run(self, work: Callable[[], None], at: int = 0) -> tuple[bool, int]:
        child = os.fork()
        if not child:
            status = 70
            try:
                with self.here():
                    count = self.count(at)
                    work()
                    self.steps.write_text(str(count["at"]))
                status = 0
            except BaseException as error:
                print(f"{type(error).__name__}: {error}", file=sys.stderr, flush=True)
            finally:
                os._exit(status)
        _, status = os.waitpid(child, 0)
        if os.WIFSIGNALED(status):
            return False, 0
        if status:
            raise AssertionError("a step ended with an error")
        return True, int(self.steps.read_text())

    def count(self, at: int) -> dict:
        count = {"at": 0}

        def before(real: Callable, forced: bool = False) -> Callable:
            def call(*given: object, **named: object) -> object:
                count["at"] += 1
                if count["at"] == at:
                    os.kill(os.getpid(), signal.SIGKILL)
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

    def read(self, name: str) -> Callable[[], None]:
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
            mail.carry(self.rules())

        return work

    def reply(self, name: str, words: str, result: dict[str, str]) -> Callable[[], None]:
        def work() -> None:
            seen = {line["key"] for line in self.lines("handed") if line["reader"].endswith(f"-{name}")}
            for one, key in self.open(name):
                if key in seen and one["kind"] in result:
                    answer, _ = mail.send(name, one["from"], mail.ANSWER, words, of=key, result=result[one["kind"]])
                    self.write(what="told", key=answer, text=words, of=key)
            mail.carry(self.rules())

        return work

    def open(self, name: str) -> list[tuple[dict, str]]:
        return [(mail._load(mail._part(box, "in") / key), key) for box in mail._read_by(name, self.rules()) for key in mail._names(mail._part(box, "in"))]

    def end(self, name: str) -> Callable[[], None]:
        def work() -> None:
            mail.close(name, "The session has ended.")
            mail.carry(self.rules())

        return work

    def restart(self, *names: str) -> None:
        for name in names:
            self.numbers[name] += 1

    def settle(self) -> list[str]:
        for name in sorted(self.closed):
            self.run(self.end(name))
        for _ in range(3):
            for name in self.living():
                self.run(self.read(name))
                self.run(self.reply(name, f"end of {name}", {mail.ORDER: "done", mail.QUESTION: "answered"}))
        with self.here():
            return self.wrong()

    def living(self) -> list[str]:
        return [name for name in (FIRST, SECOND, ONE, TWO) if name not in self.closed]

    def wrong(self) -> list[str]:
        found, handed = [], self.lines("handed")
        states = {message["id"]: (message, state) for name in (FIRST, SECOND, ONE, TWO) for message, state, _ in mail.states(name)}
        for line in self.lines("told"):
            if line["key"] not in states or any(states[line["key"]][0][field] != line[field] for field in ("text", "of")):
                found.append(f"lost: {line['key']} was told as stored")
        for key, (message, state) in states.items():
            if not mail.is_over(key[9:], key):
                found.append(f"no end: {key} is {state}")
            if state in (mail.READ, "done", "declined", "answered") and not any(line["key"] == key for line in handed):
                found.append(f"not handed over: {key} is {state}")
            if state in (mail.REFUSED, mail.NOT_REACHABLE) and self.reached(message) and not any(line["key"] == f"{key}~{mail.END}" for line in handed):
                found.append(f"not told: {key} is {state}")
        again = Counter((line["key"], line["reader"]) for line in handed if line["how"] != mail.STILL_OPEN)
        found += [f"twice: {key} to {reader}" for (key, reader), count in again.items() if count > 1]
        done = Counter(line["key"] for line in self.lines("worked"))
        found += [f"work done twice: {key}" for key, count in done.items() if count > 1]
        for name in self.living():
            left = [key for _, key in self.open(name)]
            found += [f"left in the box of {name}: {key}" for key in left]
        return found

    def reached(self, message: dict) -> bool:
        return message["from"] not in self.closed or self.holder not in self.closed


def story(world: World) -> list[tuple[str, Callable[[], None]]]:
    both = {mail.ORDER: "done", mail.QUESTION: "answered"}

    def step(name: str, make: Callable[[], Callable[[], None]], before: Callable[[], None] = lambda: None) -> tuple:
        return name, make, before

    def gone(name: str, holder: str | None = None) -> Callable[[], None]:
        def change() -> None:
            world.closed.add(name)
            world.holder = holder or world.holder

        return change

    return [
        step("O1 orders", lambda: world.send(FIRST, ONE, mail.ORDER, "plant a tree", record="demo-1")),
        step("O1 asks", lambda: world.send(FIRST, ONE, mail.QUESTION, "which tree?")),
        step("O1 asks more", lambda: world.send(FIRST, ONE, mail.QUESTION, "how high?")),
        step("O1 orders W2", lambda: world.send(FIRST, TWO, mail.ORDER, "dig a hole", record="demo-2")),
        step("W1 notes", lambda: world.send(ONE, FIRST, mail.NOTE, "good morning")),
        step("W1 reads", lambda: world.read(ONE)),
        step("W1 reads again after a restart", lambda: world.read(ONE), lambda: world.restart(ONE)),
        step("O1 ends", lambda: world.end(FIRST), gone(FIRST, SECOND)),
        step("W1 answers", lambda: world.reply(ONE, "yes", both)),
        step("W2 reads", lambda: world.read(TWO)),
        step("W2 declines", lambda: world.reply(TWO, "no spade", {mail.ORDER: "declined"})),
        step("O2 reads", lambda: world.read(SECOND)),
        step("O2 asks", lambda: world.send(SECOND, TWO, mail.QUESTION, "why?")),
        step("W2 ends", lambda: world.end(TWO), gone(TWO)),
        step("O2 notes", lambda: world.send(SECOND, TWO, mail.NOTE, "are you there?")),
        step("O2 reads the end", lambda: world.read(SECOND)),
    ]


def play(place: Path, at_step: int, at_write: int, cut: bool, choice: random.Random | None) -> tuple[bool, list[str]]:
    world = World(place)
    reached = False
    for number, (_, make, before) in enumerate(story(world)):
        before()
        whole, _ = world.run(make(), at_write if number == at_step else 0)
        if not whole:
            reached = True
            if cut:
                world.disk.cut(choice)
                world.restart(*world.living())
            world.run(make())
    wrong = world.settle()
    texts = [line["text"] for line in world.lines("handed") if line["reader"].endswith(SECOND)]
    wrong += [f"the holder of the goal did not get: {text}" for text in ("yes", "no spade") if text not in texts]
    with world.here():
        stored = Counter((name, message["to"], message["text"], message["of"]) for name in (FIRST, SECOND, ONE, TWO) for message, state, _ in mail.states(name) if state != mail.NOT_REACHABLE)
    wrong += [f"stored twice: {text}" for (_, _, text, _), count in stored.items() if count > 1]
    return reached, wrong


def every(cut: bool = False, seed: int | None = None, steps: range = range(16), stride: int = 1, first: bool = False) -> tuple[int, list[str]]:
    count, wrong = 0, []
    for at_step in steps:
        at_write = 1 + 7 * at_step % stride
        while True:
            with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place:
                choice = random.Random(f"{seed}-{at_step}-{at_write}") if seed is not None else None
                reached, found = play(Path(place), at_step, at_write, cut, choice)
            wrong += [f"step {at_step + 1}, write {at_write}: {each}" for each in found]
            if first and wrong:
                return count, wrong
            if not reached:
                break
            count += 1
            at_write += stride
    return count, wrong


def half_sent() -> list[str]:
    wrong, whole, at = [], False, 0
    while not whole:
        at += 1
        with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place:
            world = World(Path(place))
            if world.run(world.send(ONE, FIRST, mail.NOTE, "half sent"), 3)[0]:
                raise AssertionError("the sender was not stopped")
            whole, _ = world.run(lambda: mail.carry(world.rules()), at)
            world.disk.cut(None)
            world.restart(*world.living())
            wrong += [f"write {at} of the carrier: {each}" for each in world.settle()]
    return wrong


def many_notes(count: int) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place:
        world = World(Path(place))
        for number in range(count):
            world.run(world.send(ONE, FIRST, mail.NOTE, f"note {number}"))
            world.run(world.read(FIRST))
        world.run(world.send(ONE, FIRST, mail.QUESTION, "done?"))
        with world.here():
            return [f"{message['text']}: {state}" for message, state, _ in mail.states(ONE) if state == mail.REFUSED]


def at_random(seed: int, moves: int = 40) -> list[str]:
    choice = random.Random(seed)
    with tempfile.TemporaryDirectory(prefix="steer-it-kill-") as place:
        world = World(Path(place))
        for number in range(moves):
            names = world.living()
            name = choice.choice(names)
            other = choice.choice([each for each in (FIRST, SECOND, ONE, TWO) if each != name])
            what = choice.choices(("note", "question", "order", "read", "reply", "restart", "end"), (4, 4, 4, 8, 6, 2, 1))[0]
            if what == "end" and len(names) > 2:
                world.closed.add(name)
                if name == world.holder:
                    world.holder = choice.choice(world.living())
                work = world.end(name)
            elif what in ("note", "question"):
                work = world.send(name, other, what, f"{what} {choice.randrange(3)}")
            elif what == "order":
                work = world.send(name, other, what, f"order {choice.randrange(3)}", record="demo-1")
            elif what == "reply":
                ways = {mail.ORDER: choice.choice(mail.RESULTS[mail.ORDER]), mail.QUESTION: choice.choice(mail.RESULTS[mail.QUESTION])}
                work = world.reply(name, f"reply {choice.randrange(3)}", ways)
            else:
                if what == "restart":
                    world.restart(name)
                work = world.read(name)
            if choice.random() < 0.5 and not world.run(work, choice.randrange(1, 60))[0]:
                if choice.random() < 0.5:
                    world.disk.cut(choice if choice.random() < 0.7 else None)
                    world.restart(*world.living())
                if choice.random() < 0.7:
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
