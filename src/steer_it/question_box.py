import hashlib
import json
import re
from dataclasses import dataclass

TOOL = "AskUserQuestion"
FILES = "question-*.sock"
LONGEST = 65536
MOST_OPTIONS = 9
IN_A_QUESTION = {"question", "header", "options", "multiSelect"}
IN_AN_OPTION = {"label", "description"}
ADVICE = re.compile(r"(?<!not )\brecommended\b", re.IGNORECASE)
SEVERAL = "It asks several questions at once."
MORE_THAN_ONE = "You can choose more than one option."
OTHER_PARTS = "It has parts that are not shown here."


@dataclass(frozen=True)
class Option:
    label: str
    about: str

    @property
    def advised(self) -> bool:
        return bool(ADVICE.search(self.label) or ADVICE.search(self.about))


@dataclass(frozen=True)
class Question:
    text: str
    options: tuple[Option, ...]
    several: bool
    whole: bool
    topic: str = ""


def read(given: object) -> tuple[Question, ...]:
    if not isinstance(given, list) or not given:
        raise ValueError
    return tuple(map(_question, given))


def _question(given: object) -> Question:
    if not isinstance(given, dict) or not isinstance(given.get("options"), list) or not given["options"]:
        raise ValueError
    several = given.get("multiSelect", False)
    if type(several) is not bool:
        raise ValueError
    options = tuple(map(_option, given["options"]))
    topic = given.get("header", "")
    whole = given.keys() <= IN_A_QUESTION and all(each.keys() <= IN_AN_OPTION for each in given["options"]) and isinstance(topic, str)
    return Question(said(given.get("question")), options, several, whole, topic if isinstance(topic, str) else "")


def _option(given: object) -> Option:
    if not isinstance(given, dict) or not isinstance(given.get("description", ""), str):
        raise ValueError
    return Option(said(given.get("label")), given.get("description", ""))


def said(given: object) -> str:
    if not isinstance(given, str) or not given.strip():
        raise ValueError
    return given


def in_the_session(questions: tuple[Question, ...]) -> str:
    if len(questions) != 1:
        return SEVERAL
    if questions[0].several:
        return MORE_THAN_ONE
    labels = [option.label for option in questions[0].options]
    return "" if questions[0].whole and len(labels) <= MOST_OPTIONS and len(set(labels)) == len(labels) else OTHER_PARTS


def mark(given: object) -> str:
    return hashlib.sha256(json.dumps(given, sort_keys=True).encode("ascii")).hexdigest()
