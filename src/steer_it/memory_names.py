import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from steer_it import memory_code, memory_door, memory_place
from steer_it.memory_door import Known
from steer_it.memory_sources import COMMITS, Item, Passage
from steer_it.session import SourceError

LEFT_OUT = "{count} texts, titles or writers that can hold a private name or a mail address. Ask the person for them"
PARTS = re.compile(r"[\s.]+")
IN_CODE = re.compile(r"[\w.]+\(?")
DEFINED = re.compile(r"\b(?:def|class|import|from)\s+([\w.]+)")


@dataclass
class Names:
    top: Path | None
    first: Known
    left_out: Counter[str] = field(default_factory=Counter)
    whole: Known | None = None

    def holds(self, text: str) -> bool:
        plain = unicodedata.normalize("NFKC", text)
        if memory_door._mail(plain):
            return True
        if not memory_door.own_in(f"{plain}\n{memory_code._apart(plain)}", self.first):
            return False
        return memory_door.own_in(_names_of_code(plain), self.first) or memory_door.own_in(plain, self._known())

    def is_named(self, name: str) -> bool:
        plain = unicodedata.normalize("NFKC", name)
        return memory_door._mail(plain) or memory_door.own_in(f"{plain}\n{memory_code._apart(plain)}", self.first)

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
            return "" if is_commit else kept(name, lambda name: not self.is_named(name))

        writers = {name: writer(name) for name in dict.fromkeys(passage.writer for passage in item.passages)}
        passages = [replace(passage, writer=writers[passage.writer], text=text) for passage in item.passages if (text := kept(passage.text)) or not passage.text]
        more = {name: right for name, value in item.more.items() if (right := kept(value) if isinstance(value, str) else value)}
        return replace(item, passages=tuple(passages) or (_empty(item.passages[0], writers),), title=kept(item.title), more=more)

    def _known(self) -> Known:
        if self.whole is None:
            self.whole = _strict(memory_door.known(self.top), self.first) if self.top else self.first
        return self.whole


def of(folders: Iterable[Path]) -> Names:
    top, authors, denied = None, set(), []
    for folder in dict.fromkeys(folders):
        try:
            authors |= memory_door._authors(folder)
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


def _strict(known: Known, first: Known) -> Known:
    parts = {part.lower() for name in first.authors for part in PARTS.split(name) if part != name}
    alone = {name.lower() for name in first.authors} - parts
    return replace(known, words=known.words - alone, authors=first.authors, computer=first.computer, denied=first.denied)


def _names_of_code(text: str) -> str:
    words = [word.strip("._") for word in IN_CODE.findall(text)]
    found = [word.rstrip("(") for word in words if word.endswith("(") or memory_code._apart(word) != word]
    return "\n".join(memory_code._apart(word) for word in [*found, *DEFINED.findall(text)])


def _empty(passage: Passage, writers: dict[str, str]) -> Passage:
    return replace(passage, writer=writers[passage.writer], text="")
