import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import pairwise
from pathlib import Path

from steer_it import memory_code, memory_door, memory_place
from steer_it.memory_door import Known
from steer_it.memory_sources import COMMITS, Item, Passage
from steer_it.session import SourceError

LEFT_OUT = "{count} texts, titles or writers that can hold a private name or a mail address. Ask the person for them"
PARTS = re.compile(r"[\s.]+")
INSIDE = re.compile(r"\W+")
NO_LETTERS = re.compile(r"[\W\d_]+")
ALONE = re.compile(r"[\W_]+")
SHORTEST, SHORTEST_ACCOUNT = 3, 4


@dataclass
class Names:
    top: Path | None
    first: Known
    left_out: Counter[str] = field(default_factory=Counter)
    whole: Known | None = None

    @cached_property
    def letters(self) -> tuple[str, ...]:
        return tuple({NO_LETTERS.sub("", name.lower()) for name in self.first.computer | self.first.authors})

    def holds(self, text: str) -> bool:
        plain = unicodedata.normalize("NFKC", text)
        if memory_door._mail(plain) or memory_code.denied_in(plain, self.first):
            return True
        letters = NO_LETTERS.sub("", plain.lower())
        return any(name in letters for name in self.letters) and memory_door.own_in(f"{plain}\n{_apart(memory_code._apart(plain))}", self.first)

    def passes(self, text: str) -> bool:
        return not self.holds(text) and (memory_code.passes(text, self.first) or memory_code.passes(text, self._known()))

    def without(self, items: Iterable[Item]) -> list[Item]:
        return [self._without(item) for item in items]

    def _without(self, item: Item) -> Item:
        is_commit = item.source == COMMITS
        is_right = self.passes if is_commit else lambda text: not self.holds(text)

        def kept(text: str, is_right=is_right) -> str:
            if not text or is_right(text):
                return text
            self.left_out[item.source] += 1
            return ""

        def writer(name: str) -> str:
            return "" if is_commit else kept(name)

        writers = {name: writer(name) for name in dict.fromkeys(passage.writer for passage in item.passages)}
        passages = [replace(passage, writer=writers[passage.writer], text=text) for passage in item.passages if (text := kept(passage.text)) or not passage.text]
        more = {name: right for name, value in item.more.items() if (right := kept(value) if isinstance(value, str) else value)}
        return replace(item, passages=tuple(passages) or (_empty(item.passages[0], writers),), title=kept(item.title), more=more)

    def _known(self) -> Known:
        if self.whole is None:
            self.whole = memory_door.known(self.top) if self.top else self.first
        return self.whole


def of(folders: Iterable[Path]) -> Names:
    top, authors, denied = None, set(), []
    for folder in dict.fromkeys(folders):
        try:
            authors |= _authors(folder)
        except SourceError:
            if any((each / ".git").exists() for each in (folder, *folder.parents)):
                raise
            continue
        try:
            place = memory_place.of(folder).top
        except memory_place.NotThere:
            continue
        top = top or place
        denied += memory_door.denied(place)
    return Names(top, Known(computer=memory_door._computer(), authors=frozenset(authors), denied=tuple(denied)))


def _authors(folder: Path) -> set[str]:
    lines = set(memory_door.git(folder, "log", "--all", "--format=%an%x1f%ae"))
    lines.add("\x1f".join(" ".join(memory_door.git(folder, "config", "--get", name, empty=True)) for name in ("user.name", "user.email")))
    found = set()
    for line in lines:
        name, _, mail = unicodedata.normalize("NFKC", line).partition("\x1f")
        if name.endswith("[bot]") or memory_door.MACHINES.issuperset(ALONE.split(name.lower())):
            continue
        account = mail.partition("@")[0].rpartition("+")[2]
        if len(account) >= SHORTEST_ACCOUNT and account.lower() not in memory_door.MACHINES:
            found.add(account)
        parts = PARTS.split(name)
        found |= {name, mail, "".join(parts), INSIDE.sub("", name), *parts, *(INSIDE.sub("", part) for part in parts)}
        found.update(*(INSIDE.split(part) for part in parts if part[:1].isupper()))
    return {name for name in found if len(name) >= SHORTEST and name.lower() not in memory_door.COMMON_USERS}


def _apart(text: str) -> str:
    return "".join(f" {after}" if before.islower() and after.isupper() or before.isalnum() and after.isalnum() and before.isdigit() != after.isdigit() else after for before, after in pairwise(f" {text}"))


def _empty(passage: Passage, writers: dict[str, str]) -> Passage:
    return replace(passage, writer=writers[passage.writer], text="")
