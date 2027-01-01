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
    def forms(self) -> tuple[tuple[str, re.Pattern[str]], ...]:
        return tuple((NO_LETTERS.sub("", name.lower()), _form(name)) for name in self.first.computer | self.first.authors if name)

    def holds(self, text: str) -> bool:
        plain = unicodedata.normalize("NFKC", text)
        if memory_door._mail(plain) or memory_code.denied_in(plain, self.first):
            return True
        letters = NO_LETTERS.sub("", plain.lower())
        found = (match.span(1) for name, form in self.forms if name in letters for match in form.finditer(plain))
        return any(_ends(plain, start) and _ends(plain, end) for start, end in found)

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

        def writer(name: str | None) -> str | None:
            return None if is_commit or name is None else kept(name)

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
        found |= {part for part in (account, *ALONE.split(account)) if len(part) >= SHORTEST_ACCOUNT and part.lower() not in memory_door.MACHINES}
        found |= {name, mail, *PARTS.split(name), *ALONE.split(name)}
    return {name for name in found if len(name) >= SHORTEST and name.lower() not in memory_door.COMMON_USERS}


def _form(name: str) -> re.Pattern[str]:
    cuts = [0, *(at for at in range(1, len(name)) if _ends(name, at)), len(name)]
    parts = [re.escape(part) for start, end in pairwise(cuts) if (part := ALONE.sub("", name[start:end]))]
    forms = [r"(?: |[_.]+)".join(map(re.escape, name.split(" "))), *([r"(?:\W|_+)?".join(parts)] if len(ALONE.sub("", name)) >= SHORTEST else [])]
    return re.compile(rf"(?=({'|'.join(forms)}))", re.IGNORECASE)


def _ends(text: str, at: int) -> bool:
    before, after, beyond = text[at - 1 : at], text[at : at + 1], text[at + 1 : at + 2]
    if not (before.isalnum() and after.isalnum()) or before.isdigit() != after.isdigit():
        return True
    if before.isdigit():
        return False
    return before.lower() == before.upper() or after.lower() == after.upper() or after.isupper() and (before.islower() or beyond.islower())


def _empty(passage: Passage, writers: dict[str | None, str | None]) -> Passage:
    return replace(passage, writer=writers[passage.writer], text="")
