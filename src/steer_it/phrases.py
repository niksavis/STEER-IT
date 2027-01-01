import re

from steer_it.cockpit import clip, width_of
from steer_it.transcript import ends_with_a_question

SENTENCE = re.compile(r"(?<=[.!?])\s+")
NUMBER = re.compile(r"(?:q|question\s)?\(?\d{1,2}[.):](?=\s|$)", re.IGNORECASE)
CLAUSE = re.compile(r"[,;:](?=\s)| (?=[-–—] )| (?=\()")


def cut(text: str, room: int) -> str:
    if width_of(text) <= room:
        return text
    short = clip(text, room)
    at = short.rfind(" ")
    return f"{short[:at].rstrip(' ,;:-')}…" if at > 0 else short


def folded(text: str, width: int) -> list[str]:
    lines = []
    while width_of(text) > max(width, 2):
        size, used = 0, 0
        for character in text:
            used += width_of(character)
            if used > max(width, 2):
                break
            size += 1
        at = size if text[size : size + 1] == " " else text.rfind(" ", 1, size)
        at = at if at > 0 else size
        lines.append(text[:at])
        text = text[at + 1 :] if text[at : at + 1] == " " else text[at:]
    return [*lines, text]


def wrap(text: str, width: int, most: int) -> list[str]:
    lines = folded(text, width)
    return lines if len(lines) <= most else [*lines[: most - 1], cut(" ".join(lines[most - 1 :]), width)]


def whole(text: str, room: int, most: int = 1) -> list[str]:
    parts = SENTENCE.split(text.strip())
    for count in range(len(parts), 0, -1):
        said = " ".join(parts[:count])
        lines = folded(said, room) if len(said) <= _most(room * most) else []
        if 0 < len(lines) <= most:
            return lines if lines != [""] else []
    return []


def question(text: str, room: int, most: int = 1) -> list[str]:
    asks = " ".join(_numbered_questions(SENTENCE.split(text.strip())))
    lines = folded(text, room)
    if len(lines) <= most:
        return lines
    return wrap(asks, room, most) if NUMBER.match(asks) else told(asks or text, room, most)


def _numbered_questions(parts: list[str]) -> list[str]:
    asks, number = [], ""
    for part in parts:
        found = NUMBER.match(part)
        number = found[0] if found else number
        if ends_with_a_question(part):
            asks.append(part if found or not number else f"{number} {part}")
            number = ""
    return asks


def _most(cells: int) -> int:
    return 4 * cells + 4


def _ends(text: str, cells: int) -> list[int]:
    return [match.start() for match in CLAUSE.finditer(text) if match.start() <= _most(cells)][::-1]


def told(text: str, room: int, most: int = 1) -> list[str]:
    if found := whole(text, room, most):
        return found
    for place in _ends(text, room * most):
        lines = folded(f"{text[:place].rstrip()}…", room)
        if len(lines) <= most and place * 2 >= room * most:
            return lines
    return wrap(text, room, most) if text else []


def short(text: str, room: int, most: int = 1) -> list[str]:
    if found := whole(text, room, most):
        return found
    for place in _ends(text, room * most):
        lines = folded(text[:place].rstrip(), room)
        if len(lines) <= most and len(text[:place].split()) >= 3:
            return lines
    return []
