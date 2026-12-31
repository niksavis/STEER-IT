import re
import secrets
import textwrap

from steer_it import seen
from steer_it.cells import width_of
from steer_it.person_answer import CHOSEN, DONE, REMOVED, WORDS, Answer
from steer_it.person_box import Task

LONGEST = 4_000
ROWS, EDGE = 6, 4
FRAME = "─"
MARK_SIGNS = "".join(map(chr, range(0x2801, 0x2900)))
MARK_LONG = 4
MARK = re.compile(f"[{MARK_SIGNS[0]}-{MARK_SIGNS[-1]}]{{{MARK_LONG}}}")
BEGINS = "This is my own answer to your task {number}, which I gave in STEER-IT."
SAYS = {
    CHOSEN: "I chose option {option}.",
    WORDS: "My words: {text}",
    DONE: "I did it.",
    REMOVED: "I removed the task without an answer, so I approve nothing with it.",
}
ONLY_THIS = " My choice is for exactly this and for nothing more."
MARKS = r" In that text, \n and other signs that begin with \ stand for signs that no line can show, and \\ stands for one \."
YOURS = " All that follows is the text of your task, which you wrote and I did not:"
AT = re.compile(r"(?<![\w.+-])@")


def new_mark() -> str:
    return "".join(secrets.choice(MARK_SIGNS) for _ in range(MARK_LONG))


def of(task: Task, answer: Answer, mark: str) -> str:
    fits = SAYS[answer.how].format(option=answer.option, text=_one_line(answer.text))
    parts = [f"The task: {task.text}"]
    parts += [f"Option {answer.option}: {task.options[answer.option - 1]}"] if answer.how == CHOSEN and answer.option else []
    parts += [f"Command {number}: {command}" for number, command in enumerate(task.commands, 1)]
    parts += [f"Record: {task.record}"] if task.record else []
    yours = " | ".join(parts)
    marked = _one_line(yours)
    said = f"{mark} {BEGINS.format(number=task.number)} {fits}{ONLY_THIS if answer.how == CHOSEN else ''}{MARKS if marked != yours or _one_line(answer.text) != answer.text else ''}{YOURS} {marked} {mark} "
    return said if len(said) <= LONGEST and all(map(_is_shown, said)) else ""


def marks_in(text: str) -> list[str]:
    return MARK.findall(text)


def _one_line(text: str) -> str:
    if all(map(_is_shown, text)) and not AT.search(text):
        return text
    marked = "".join(sign if _is_shown(sign) else sign.encode("unicode_escape", "backslashreplace").decode("ascii") for sign in text.replace("\\", "\\\\"))
    return AT.sub(r"\\x40", marked)


def _is_shown(sign: str) -> bool:
    return seen.shows(sign) and sign != FRAME


def fits(prompt: str, columns: int) -> bool:
    drawn = "".join(sign * width_of(sign) for sign in prompt)
    return columns > EDGE and len(textwrap.wrap(drawn, columns - EDGE, break_on_hyphens=False)) <= ROWS


def shown(text: str) -> str:
    return "".join(text.split())
