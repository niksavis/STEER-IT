import sys
from datetime import datetime, timedelta
from pathlib import Path

from steerly import facts, seen
from steerly.report import RECORD
from steerly.session import SourceError, state_folder

FOLDER = "asks"
LONGEST = 200
OLD = timedelta(hours=24)
AGREE = frozenset({"go", "yes"})
RECOMMENDED = frozenset({"recommended", "recommendation"})
PLAIN = AGREE | RECOMMENDED | frozenset("ahead choose it let's lets number ok okay option pick please sure take thanks that the this with".split())
PHRASES = [phrase.split() for phrase in ("at 100%", "do it", "do that", "do this", "i choose", "i pick", "i take", "thank you")]
TAKEN = ""
CURLY = chr(0x2019)
START = ",;:()[]{}\"'`*"
END = START + "!." + chr(0x2026)
NOT_IN_CODEX_OR_COPILOT = "A question is private: steer-it ask does not run in a Codex or Copilot session."


def run(record: str | None, question: str | None, options: str | None, recommend: str | None, resolve: str | None, words: str | None, withdraw: str | None) -> int:
    try:
        if facts._codex_or_copilot():
            raise SourceError(NOT_IN_CODEX_OR_COPILOT)
        _only(record, resolve, {"--question": question, "--options": options, "--recommend": recommend, "--words": words})
        if resolve is not None:
            print(_resolve(resolve, words or ""))
        elif withdraw is not None:
            print(_withdraw(withdraw))
        else:
            print(_open(record or "", question or "", options, recommend))
    except UnicodeError:
        print("steer-it: the saved question is damaged. Ask again with: steer-it ask --record RECORD --question TEXT --options 'A|B'", file=sys.stderr)
        return 1
    except (SourceError, OSError) as error:
        print(f"steer-it: {error}", file=sys.stderr)
        return 1
    return 0


def _only(record: str | None, resolve: str | None, given: dict[str, str | None]) -> None:
    action, takes = ("--record", ("--question", "--options", "--recommend")) if record is not None else ("--resolve", ("--words",)) if resolve is not None else ("--withdraw", ())
    extra = [flag for flag, value in given.items() if value is not None and flag not in takes]
    if extra:
        raise SourceError(f"{action} does not take {', '.join(extra)}. See steer-it ask --help")


def lines(now: datetime | None = None) -> list[str]:
    if facts._codex_or_copilot():
        return []
    moment = now or seen.now()
    fresh, old = [], []
    for place in sorted((state_folder() / FOLDER).glob("*.json")):
        found = seen.read(place)
        if not _waits(found) or "resolved" in found:
            continue
        (old if _age(found, moment) >= OLD else fresh).append(found["record"])
    return [f"{_count(names)} for you{since}: {', '.join(names)}" for names, since in ((fresh, ""), (old, " for 24 hours or more")) if names]


def _count(names: list[str]) -> str:
    return "1 decision waits" if len(names) == 1 else f"{len(names)} decisions wait"


def _waits(found: dict) -> bool:
    record = found.get("record")
    return isinstance(record, str) and RECORD.fullmatch(record) is not None and "closed_at" not in found


def _age(found: dict, now: datetime) -> timedelta:
    try:
        return now - datetime.fromisoformat(found["opened_at"])
    except (KeyError, TypeError, ValueError):
        return timedelta()


def _open(record: str, question: str, options: str | None, recommend: str | None) -> str:
    target, asked = _path(record), _line("--question", question)
    if not asked:
        raise SourceError("--question needs the text of the question")
    found = {"v": seen.FORMAT, "record": record, "question": asked, "opened_at": _stamp()}
    if options is not None:
        texts = [text for part in options.split("|") if (text := _line("--options: each option", part))]
        if not texts:
            raise SourceError("--options needs at least one option, such as --options 'A|B'")
        found["choices"] = [{"id": str(number), "text": text} for number, text in enumerate(texts, start=1)]
    if recommend is not None:
        if options is None:
            raise SourceError("--recommend needs --options 'A|B'")
        listed = [choice["id"] for choice in found["choices"]]
        if recommend.strip() not in listed:
            raise SourceError(f"--recommend {recommend!r} is no option id; the ids are {', '.join(listed)}")
        found["recommended"] = recommend.strip()
    seen._replace(target, found)
    return f"question for {record} opened"


def _resolve(record: str, words: str) -> str:
    if not words.strip():
        raise SourceError("--resolve needs --words TEXT, the reply word for word")
    target, found = _found(record)
    choices = _choices(found)
    if not choices:
        raise SourceError(f"the question for {record} has no options, so no reply can name one. Ask again with: steer-it ask --record {record} --question TEXT --options 'A|B'")
    tokens = _tokens(words)
    named, left = _named(choices, tokens), _left(choices, tokens)
    beyond = [token for token in left if token not in PLAIN]
    good = found.get("recommended")
    if not beyond and isinstance(good, str) and good in choices and good not in named and ((not named and AGREE & set(left)) or (named and RECOMMENDED & set(left))):
        named = [key for key in choices if key in named or key == good]
    if beyond or len(named) != 1:
        said = f"it names option{'s' if len(named) > 1 else ''} {', '.join(named)}" if named else "it names no option"
        if beyond:
            said += f" and holds words beyond a plain choice ({seen.clean(' '.join(beyond), LONGEST)})"
        raise SourceError(f"the reply for {record} is ambiguous: {said}. Ask again with the options: {_shown(choices, good)}")
    text = choices[named[0]]
    seen._replace(target, {**found, "resolved": {"id": named[0], "text": text, "words": seen.clean(words, LONGEST), "at": _stamp()}})
    return f"{record}: option {named[0]} ({text})"


def _withdraw(record: str) -> str:
    target, found = _found(record)
    seen._replace(target, {**found, "closed_at": _stamp(), "closed_by": "withdrawn"})
    return f"question for {record} withdrawn"


def _found(record: str) -> tuple[Path, dict]:
    target = _path(record)
    found = seen.read(target)
    if not _waits(found):
        raise SourceError(f"there is no open question for {record}. steer-it status names the open ones")
    return target, found


def _path(record: str) -> Path:
    if len(record) > LONGEST or not RECORD.fullmatch(record):
        raise SourceError(f"the record id {record[:LONGEST]!r} is not PREFIX-ID, such as ws-1")
    return state_folder() / FOLDER / f"{record}.json"


def _line(name: str, text: str) -> str:
    flat = seen.clean(text, LONGEST + 1)
    if len(flat) > LONGEST:
        raise SourceError(f"{name} needs at most {LONGEST} characters")
    return flat


def _stamp() -> str:
    return seen.now().isoformat(timespec="seconds")


def _choices(found: dict) -> dict[str, str]:
    listed = found.get("choices")
    return {seen.clean(c["id"], LONGEST): seen.clean(c["text"], LONGEST) for c in listed if isinstance(c, dict) and isinstance(c.get("id"), str) and isinstance(c.get("text"), str)} if isinstance(listed, list) else {}


def _shown(choices: dict[str, str], good: object) -> str:
    return "; ".join(f"{key}: {text}" + (" (recommended)" if key == good else "") for key, text in choices.items())


def _tokens(words: str) -> list[str]:
    flat = seen.clean(words, len(words)).lower().replace(CURLY, "'")
    return [token for part in flat.split() if (token := part.lstrip(START).rstrip(END) or ("!" if "!" in part else ""))]


def _at(tokens: list[str], phrase: list[str]) -> int | None:
    return next((start for start in range(len(tokens) - len(phrase) + 1) if phrase and tokens[start : start + len(phrase)] == phrase), None)


def _named(choices: dict[str, str], tokens: list[str]) -> list[str]:
    return [key for key, text in choices.items() if key in tokens or _at(tokens, _tokens(text)) is not None]


def _left(choices: dict[str, str], tokens: list[str]) -> list[str]:
    for phrase in [*sorted(map(_tokens, choices.values()), key=len, reverse=True), *PHRASES]:
        while (start := _at(tokens, phrase)) is not None:
            tokens = [*tokens[:start], TAKEN, *tokens[start + len(phrase) :]]
    return [token for token in tokens if token != TAKEN and token not in choices]
