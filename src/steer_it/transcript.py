import json
import os
import re
import unicodedata
from collections.abc import Iterator
from datetime import datetime
from glob import escape
from pathlib import Path

from steer_it.masking import masked_lines

TAIL_BYTES = 1024 * 1024
MARKDOWN_LEAD = re.compile(r"^(?:(?:[>#*-]+|\d+\.)\s+)+")
AFTER_A_QUESTION = re.compile(r"[\s\"'”’»*_)\]]*$")
IN_BRACKETS = re.compile(r"\s*\([^()]*\)$")
ASKS_FOR = r"(?:(?:just|please)\s+)?(?:(?:say|answer|reply|type)\s+)?"
SHORT_CHOICE = re.compile(rf"(?<=[?？])[*_]*\s+{ASKS_FOR}(?:yes\s+or\s+no|yes\s?/\s?no|y/n|[A-H](?:,\s?[A-H])*,?\s+or\s+[A-H])[.!]?[\s*_]*$", re.IGNORECASE)
BOLD = re.compile(r"(?<!\*)\*\*(?!\*)")
CHOICES, CHOICE_WORDS, LISTED_WORDS = 6, 4, 2
PARAGRAPHS = 12
SENTENCE = re.compile(r"(?<=[.!?？])(?<!\b\w\.)(?<!\bvs\.)[*_)]*\s+")
QUOTED = re.compile(r"\"[^\"\n]{0,200}\"|“[^”\n]{0,200}”|`[^`\n]{0,200}`|(?<!\w)'[^'\n]{0,200}'(?!\w)")
FIRST_WORDS = "ok|okay|go|agreed?|approved?|proceed|continue|ready|merge|push|publish|release|delete"
GOOD = "(?:ok|okay|fine|good|right|all right)"
REQUEST = re.compile(
    r"\b(?:may|shall|should|or|(?:can|could) (?:i|we)|(?<!where )(?<!why )(?<!how )do (?:i|we)|(?:do|would|will|did|can|could|are|have) you"
    rf"|you(?:['’]d| would) like|for you|want (?:me|to)|mind if|which (?:one|of)|your (?:call|choice|pick)|(?:it|that|this|sounds?|looks?) {GOOD})\b"
    rf"|^\W*(?:{FIRST_WORDS}|any (?:objections?|preferences?|concerns?|thoughts))\b",
    re.IGNORECASE,
)
WHICH = re.compile(r"^\W*which\b", re.IGNORECASE)
ADVICE = re.compile(r"^\W*(?:if (?:yes|no)|i (?:recommend|suggest)|my (?:recommendation|advice|suggestion))\b", re.IGNORECASE)
ANSWER = re.compile(r"^\W*(?:(?:yes|yep|no|nope|never|absolutely|definitely|certainly|of course)[.,!:;]|(?:absolutely|definitely|certainly|of course|probably) not\b)", re.IGNORECASE)
NOTHING_TO_DO = re.compile(
    r"\bnothing (?:else )?(?:for you|you (?:need|have|must))\b"
    r"|\byou (?:do not|don['’]t) (?:need|have) to (?:do anything|answer|act)\b|\byou have nothing (?:else )?to (?:do|answer)\b|\byou (?:(?:have|must|need) (?:to )?)?do nothing\b"
    r"|(?:^\W*|[,;:–—]\s+)(?:there(?: is|['’]s) )?(?:nothing (?:else )?(?:is )?(?:needed|waits|to do)|no action(?: is)?(?: needed| required)?)"
    r"(?: (?:right )?now| here| today| (?:from|for) you| on your side)*(?=\s*(?:[^\w\s]|$))",
    re.IGNORECASE,
)
DONE_WORK = re.compile(
    r"^\W*(?:why\b(?! not)|what(?: is|['’]s) new\b|(?:what|which|how|who)\b.*\b(?:changed|happened|fixed|found|(?<!be )done|did (?:i|we|it|this))\b)", re.IGNORECASE
)
ASKS_WHAT = re.compile(r"^\W*(?:what|how)\b(?!.*\bnext\b)", re.IGNORECASE)
DONE = re.compile(r"(?:\w+ed|built|made|wrote|put|set|cut|ran)\b", re.IGNORECASE)
NAMES = re.compile(r"(?<!\S)\S*(?:[/_\\]|\w\.\w)\S*")
ENGLISH = frozenset("the and this that what who where why how which his your you it with not does they said says wrote are were been have has had would should could did done of for from my we can shall may them these those there their".split())
ENGLISH_SHARE = 8


def claude_folder() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def conversation(folder: Path, identity: str) -> Path | None:
    return next((folder / "projects").glob(f"*/{escape(identity)}.jsonl"), None)


def newest_records(path: Path, most: int = TAIL_BYTES) -> Iterator[dict]:
    for line in _newest_lines(path, most):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def _newest_lines(path: Path, most: int) -> Iterator[bytes]:
    try:
        with path.open("rb") as transcript:
            place = transcript.seek(0, os.SEEK_END)
            end = max(0, place - most)
            rest = b""
            while place > end:
                start = max(end, place - TAIL_BYTES)
                transcript.seek(start)
                first, *lines = (transcript.read(place - start) + rest).split(b"\n")
                yield from reversed(lines)
                rest, place = first, start
            yield rest
    except OSError:
        return


def last_line(message: object) -> str:
    return next(iter(last_lines(message, 1)), "")


def last_lines(message: object, most: int) -> tuple[str, ...]:
    lines = [line.strip() for line in message.splitlines()] if isinstance(message, str) else []
    lines = [line for line in lines if line and not line.startswith(("```", "|"))]
    return tuple(BOLD.sub("", MARKDOWN_LEAD.sub("", line)).replace("`", "") for line in lines[-most:])


def shown_line(message: object) -> str:
    if not isinstance(message, str):
        return ""
    said = last_line(masked_lines(message))
    lost = said and ends_with_a_question(last_line(message)) and not ends_with_a_question(said)
    return f"{said}?" if lost else said


def shown_question(message: object) -> str:
    written = message.splitlines() if isinstance(message, str) else []
    at = _request_at(written)
    return "" if at is None else last_line(masked_lines("\n".join(written)).split("\n")[at]) or "***"


def ends_with_a_question(line: str) -> bool:
    return any(AFTER_A_QUESTION.sub("", text).endswith(("?", "？")) for text in (line, IN_BRACKETS.sub("", line.rstrip(" .*_")), SHORT_CHOICE.sub("", line)))


def is_classed(line: str) -> bool:
    marks = {letter for letter in line if "QUESTION MARK" in unicodedata.name(letter, "")}
    return bool(line.strip()) and (not marks or ends_with_a_question(line) or (marks <= {"?"} and _is_english(line)))


def _request_at(written: list[str]) -> int | None:
    read, closing = _paragraphs(written), _question_at(written)
    if not _is_english(NAMES.sub(" ", " ".join(line for _, line in read[-PARAGRAPHS:]))):
        return closing
    found, rests = None, False
    for at, line in read[-PARAGRAPHS:]:
        sentences = SENTENCE.split(line)
        for said, after in zip(sentences, [*sentences[1:], ""], strict=True):
            nothing, lead = NOTHING_TO_DO.search(said), MARKDOWN_LEAD.match(said)
            if nothing and not ends_with_a_question(said) and not (lead and nothing.start() in (0, lead.end())):
                found, rests = None, True
            asks = REQUEST.search(said) or ADVICE.search(after) or (WHICH.search(said) and not after and not DONE_WORK.search(said))
            if ends_with_a_question(said) and asks and not ANSWER.search(after):
                found = at
        found = at if SHORT_CHOICE.search(line) else found
    return closing if found is None and not rests and _is_open(read, closing) else found


def _is_open(read: list[tuple[int, str]], closing: int | None) -> bool:
    asked = next((line for at, line in read if at == closing), "")
    below = [line[lead.end() :] for at, line in read if closing is not None and at > closing and (lead := MARKDOWN_LEAD.match(line))]
    said, long = SENTENCE.split(asked)[-1], any(len(line.split()) > LISTED_WORDS for line in below)
    tells = DONE_WORK.search(said) or (ASKS_WHAT.search(said) and all(DONE.match(line) for line in below))
    return ends_with_a_question(asked) and not (long and tells)


def _paragraphs(written: list[str]) -> list[tuple[int, str]]:
    fence, read = False, list[tuple[int, str]]()
    for at, line in enumerate(written):
        text = line.strip()
        fence ^= text.startswith("```") and "```" not in text[3:]
        if fence or not text or text.startswith((">", "|", "```")):
            continue
        before = read[-1][1] if read and read[-1][0] == at - 1 else ""
        if before and "?" not in before and before[-1] not in ":*" and not MARKDOWN_LEAD.match(text):
            read[-1] = (at, f"{before} {QUOTED.sub('x', text)}")
        else:
            read.append((at, QUOTED.sub("x", text)))
    return read


def _is_english(text: str) -> bool:
    words = re.findall(r"[^\W\d_]+", text.lower())
    return 0 < len(words) <= ENGLISH_SHARE * sum(word in ENGLISH for word in words)


def _question_at(written: list[str]) -> int | None:
    for at in [at for at, line in enumerate(written) if line.strip()][: -CHOICES - 1 : -1]:
        said = last_line(written[at])
        if ends_with_a_question(said):
            return at
        if not MARKDOWN_LEAD.match(written[at].strip()) and len(said.split()) > CHOICE_WORDS:
            break
    return None


def time_of(record: dict) -> float | None:
    try:
        return datetime.fromisoformat(record["timestamp"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return None


def part(record: dict, key: str) -> dict:
    value = record.get(key)
    return value if isinstance(value, dict) else {}
