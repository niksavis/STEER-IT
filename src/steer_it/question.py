import contextlib
import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from steer_it import ask_box, caller, own_box, own_proof, person_answer, person_box, seen, settled
from steer_it.person_box import ANSWER, CLOSED, DECIDE, DO, LONGEST, NO_SESSION, REPLACED, SAID, WITHDRAWN, Task
from steer_it.report import RECORD
from steer_it.session import SourceError

FORMAT, CHAT = 1, "chat"
OLD = timedelta(hours=24)
AGREE = frozenset({"go", "yes"})
RECOMMENDED = frozenset({"recommended", "recommendation"})
PLAIN = AGREE | RECOMMENDED | frozenset("ahead choose it let's lets number ok okay option pick please sure take thanks that the this with".split())
PHRASES = [phrase.split() for phrase in ("at 100%", "do it", "do that", "do this", "i choose", "i pick", "i take", "thank you")]
TAKEN = ""
CURLY = chr(0x2019)
START = ",;:()[]{}\"'`*"
END = START + "!." + chr(0x2026)
NOT_YET = "No answer yet. To go on waiting, run steer ask --wait again. The open tasks:"
NOT_CLOSED = "the task box of the session that asked cannot be changed"
LOST = "The answer of the person to task {number} cannot be read. To ask again, run steer ask --keep {number} --note TEXT"
REMOVED = "The person closed it without an answer."
CONFIRMS = "When you have it, run steer ask --close {number} --note TEXT, so that STEER-IT knows it."
ONE_ANSWER = "This answer can also stand in the conversation as an own message of the person that begins with {signs}. Both are one answer and count once. If you acted on that message already, do nothing more. If that message has other words, the message counts."
NO_BOX = "this session has no task box. STEER-IT opens one when it starts a session: steer start --tool codex, or steer start NAME --tool copilot"
FLAGS = {
    "--question": ("--record", "--options", "--recommend", "--why", "--command"),
    "--do": ("--command", "--why"),
    "--list": (),
    "--wait": (),
    "--keep": ("--note",),
    "--close": ("--note",),
    "--resolve": ("--words",),
    "--withdraw": (),
}


@dataclass(frozen=True)
class Asker:
    box: str
    person: bool = False
    process: tuple[int, int] | None = None

    def boxes(self) -> list[str]:
        return person_box.keys() if self.person else list(dict.fromkeys((self.box, NO_SESSION)))


def run(
    record: str | None, question: str | None, options: str | None, recommend: str | None, resolve: str | None, words: str | None, withdraw: str | None,
    do: str | None, shell: list[str] | None, why: str | None, listed: bool, waits: bool, keep: int | None, close: int | None, note: str | None, as_json: bool,
) -> int:
    given = {"--record": record, "--options": options, "--recommend": recommend, "--why": why, "--command": shell, "--note": note, "--words": words}
    actions: dict[str, tuple[object, Callable[[Asker], tuple[str, list[Task]]]]] = {
        "--resolve": (resolve, lambda asks: _resolve(asks, resolve or "", words or "")),
        "--withdraw": (withdraw, lambda asks: _withdraw(asks, withdraw or "")),
        "--question": (question, lambda asks: _open(asks, question or "", options, recommend, shell or [], why, record)),
        "--do": (do, lambda asks: _do(asks, do or "", shell or [], why)),
        **{name: (value or None, lambda asks: ("", [])) for name, value in (("--list", listed), ("--wait", waits))},
        "--keep": (keep, lambda asks: _keep(asks, keep or 0, note or "")),
        "--close": (close, lambda asks: _close(asks, close or 0, note or "")),
    }
    try:
        action = next(name for name, (value, _) in actions.items() if value is not None)
        if extra := [flag for flag, value in given.items() if value is not None and flag not in FLAGS[action]]:
            raise SourceError(f"{action} does not take {', '.join(extra)}. See steer ask --help")
        asks = find()
        person_box.move_old()
        if listed or waits:
            _read(asks, waits, as_json)
        else:
            said = actions[action][1](asks)
            own_box.link(asks.process, asks.box)
            _print(*said, as_json)
    except (SourceError, OSError) as error:
        print(f"steer: {error}", file=sys.stderr)
        return 1
    return 0


def _read(asks: Asker, waits: bool, as_json: bool) -> None:
    in_time = not waits or person_answer.wait(asks.box)
    with person_answer.reading(asks.box) as answers:
        read = {task.number for task in answers}
        still = [task for task in person_box.tasks(asks.box) if task.is_open or (task.answered and not task.closed and task.number not in read and not person_answer.is_read(task))]
        rows = [*map(_given, answers), *([] if in_time or answers else [NOT_YET]), *(_waits_for(task) for task in still), *person_answer.came(asks.box), *(LOST.format(number=task.number) for task in still if task.answered and not person_answer.of(task))]
        _print("\n".join(rows) or "No open task for the person.", [*answers, *still], as_json)


def _given(task: Task) -> str:
    return " ".join(filter(None, (_answered(task), _beside(task))))


def _beside(task: Task) -> str:
    said = dict(task.closed)
    if said.get("how") != person_answer.ANSWERED:
        return ""
    answer = person_answer.of(task)
    if sent := own_proof.sent_of(task, answer) if answer else None:
        return ONE_ANSWER.format(signs=sent.mark)
    sure = task.key.startswith(person_answer.OWN_TOOL) or said["answer"] == person_answer.DONE
    return "" if sure else CONFIRMS.format(number=task.number)


def _waits_for(task: Task) -> str:
    return _comes(task) or _told(task)


def _comes(task: Task) -> str:
    answer = person_answer.of(task) if task.answered else None
    return person_answer.COMES.format(number=task.number) if answer and answer.own else ""


def _print(said: str, tasks: list[Task], as_json: bool) -> None:
    print(json.dumps({"version": FORMAT, "tasks": [_as_json(task) for task in tasks]}) if as_json else said, flush=True)


def find() -> Asker:
    if name := ask_box.inside():
        return Asker(name)
    asks = caller.find()
    if asks.codex_or_copilot:
        raise SourceError(NO_BOX)
    if name := own_box.of(asks.process, os.environ.get("CLAUDE_CODE_SESSION_ID", "")):
        return Asker(name, process=asks.process)
    return Asker(NO_SESSION, asks.person)


def lines(now: datetime | None = None) -> list[str]:
    try:
        asks = find()
    except SourceError:
        return []
    _move_old()
    moment = now or seen.now()
    every = [task for task in person_box.every() if task.is_open]
    own = [task for task in every if asks.person or task.key in asks.boxes()]
    asked, others = [task for task in own if task.asks], len(every) - len(own)
    fresh, old = [_label(task) for task in asked if task.age(moment) < OLD], [_label(task) for task in asked if task.age(moment) >= OLD]
    to_do = [_label(task) for task in own if not task.asks]
    return [
        *(f"{_count(len(names), 'decision')} for you{since}: {', '.join(names)}" for names, since in ((fresh, ""), (old, " for 24 hours or more")) if names),
        *([f"{_count(len(to_do), 'thing')} for you to do: {', '.join(to_do)}"] if to_do else []),
        *([f"{_count(others, 'task', ' of other sessions')} for the person"] if others else []),
    ]


def _move_old() -> None:
    with contextlib.suppress(OSError):
        person_box.move_old()


def open_by(moves: bool = True) -> dict[str, tuple[str, float | None]]:
    if moves:
        _move_old()
    asked: dict[str, list[tuple[float | None, str]]] = {}
    for task in person_box.every():
        if task.asks and task.is_open:
            for conversation in person_box.conversations(task.key):
                asked.setdefault(conversation, []).append((task.at(), person_box.safe(task.text)))
    return {session: _oldest(each) for session, each in asked.items()}


def with_a_task() -> frozenset[str]:
    return frozenset(conversation for name in {task.key for task in person_box.every() if task.is_open} for conversation in person_box.conversations(name))


def texts_by() -> dict[str, list[tuple[str, float | None]]]:
    found: dict[str, list[tuple[str, float | None]]] = {}
    for task in person_box.every():
        moment = person_box.moment_of(dict(task.closed).get("at", ""))
        for conversation in person_box.conversations(task.key) if moment or not task.closed else []:
            found.setdefault(conversation, []).append((person_box.safe(task.text), moment.timestamp() if moment else None))
    return found


def not_confirmed_by() -> dict[str, list[dict[str, object]]]:
    found: dict[str, list[dict[str, object]]] = {}
    for name in person_box.keys():
        if left := [{"task": task.number, "answered_at": answer.at, "can_be_read": person_answer.is_to_read(task, answer)} for task, answer in person_answer.unconfirmed(name)]:
            for conversation in person_box.conversations(name):
                found.setdefault(conversation, []).extend(left)
    return found


def stamp() -> tuple[tuple[str, int], ...]:
    return person_box.stamp()


def _oldest(each: list[tuple[float | None, str]]) -> tuple[str, float | None]:
    at, text = min(each, key=lambda one: (one[0] is None, one[0] or 0.0))
    return text + (f" (+{len(each) - 1} more)" if len(each) > 1 else ""), at


def _count(many: int, what: str, whose: str = "") -> str:
    return f"1 {what}{whose} waits" if many == 1 else f"{many} {what}s{whose} wait"


def _label(task: Task) -> str:
    return task.record or f"task {task.number}"


def _open(asks: Asker, question: str, options: str | None, recommend: str | None, commands: list[str], why: str | None, record: str | None) -> tuple[str, list[Task]]:
    if record is not None:
        _checked(record)
    asked = person_box.line("--question", question)
    if not asked:
        raise SourceError("--question needs the text of the question")
    texts = [text for part in (options or "").split("|") if (text := person_box.option(part))]
    if options is not None and len(texts) not in person_box.OPTIONS:
        raise SourceError("--options needs 2 to 4 options, such as --options 'A|B'")
    if commands and options is None:
        raise SourceError("--command needs --do, or --question with --options 'A|B'")
    if recommend is not None:
        if options is None:
            raise SourceError("--recommend needs --options 'A|B'")
        listed = [str(number) for number in range(1, len(texts) + 1)]
        if recommend.strip() not in listed:
            raise SourceError(f"--recommend {recommend!r} is no option id; the ids are {', '.join(listed)}")
    task = Task(DECIDE if texts else ANSWER, asked, why=person_box.line("--why", why or ""), commands=_commands(commands), options=tuple(texts), recommended=int(recommend) if recommend is not None else None, record=record or "", opened_at=person_box.stamp_now())
    made = person_box.add(asks.box, task)
    _replace(asks, made, lambda task: task.key != made.key or task.number < made.number)
    return f"question for {record} opened" if record else f"task {made.number} for the person opened", [made]


def _do(asks: Asker, text: str, commands: list[str], why: str | None) -> tuple[str, list[Task]]:
    asked = person_box.line("--do", text)
    if not asked:
        raise SourceError("--do needs the text of what the person does")
    made = person_box.add(asks.box, Task(DO, asked, why=person_box.line("--why", why or ""), commands=_commands(commands), opened_at=person_box.stamp_now()))
    return f"task {made.number} for the person opened", [made]


def _commands(given: list[str]) -> tuple[str, ...]:
    if len(given) > person_box.MOST_COMMANDS:
        raise SourceError(f"--command can be given at most {person_box.MOST_COMMANDS} times")
    return tuple(map(person_box.command, given))


def _replace(asks: Asker, made: Task, is_older: Callable[[Task], bool]) -> None:
    for name in asks.boxes() if made.record else ():
        for task in person_box.tasks(name):
            if task.record == made.record and task.is_open and is_older(task):
                with contextlib.suppress(SourceError):
                    _shut(asks, task, REPLACED)


def _shut(asks: Asker, task: Task, how: str, **more: str) -> Task:
    if task.key == asks.box:
        return person_box.close(task, how, **more)
    try:
        return person_box.close(task, how, waits=False, **more)
    except OSError:
        raise SourceError(NOT_CLOSED) from None


def _keep(asks: Asker, number: int, note: str) -> tuple[str, list[Task]]:
    why = _note("--keep", note)
    task = person_box.keep(_own(asks, number), why)
    _replace(asks, task, lambda one: (one.key, one.number) != (task.key, number))
    return f"task {number} stays open", [task]


def _close(asks: Asker, number: int, note: str) -> tuple[str, list[Task]]:
    why = _note("--close", note)
    task = _own(asks, number)
    if had := person_answer.receipt(task, why):
        return f"task {number} closed. STEER-IT notes that the answer of the person is with this session", [had]
    if task.closed:
        raise SourceError(f"task {number} is closed already")
    if done := person_answer.close_done(task, why):
        return f"task {number} closed. The person marked it as done", [done]
    return f"task {number} closed", [person_box.close(task, CLOSED, note=why)]


def _own(asks: Asker, number: int) -> Task:
    found = next((task for task in person_box.tasks(asks.box) if task.number == number), None)
    if found is None:
        raise SourceError(f"this session has no task {number}. Its open tasks: steer ask --list")
    return found


def _note(action: str, note: str) -> str:
    if not (text := person_box.line("--note", note)):
        raise SourceError(f"{action} needs --note TEXT, the reason in one line")
    return text


def _resolve(asks: Asker, record: str, words: str) -> tuple[str, list[Task]]:
    if not words.strip():
        raise SourceError("--resolve needs --words TEXT, the reply word for word")
    task, *others = _found(asks.boxes(), record)
    if others and asks.person:
        raise SourceError(f"{len(others) + 1} sessions have an open question for {record}. Answer it in the session that asks")
    choices = {str(number): text for number, text in enumerate(task.options, start=1)}
    if not choices:
        raise SourceError(f"the question for {record} has no options, so no reply can name one. Ask again with: steer ask --record {record} --question TEXT --options 'A|B'")
    tokens = _tokens(words)
    named, left = _named(choices, tokens), _left(choices, tokens)
    beyond = [token for token in left if token not in PLAIN]
    good = str(task.recommended or "")
    if not beyond and good in choices and good not in named and ((not named and AGREE & set(left)) or (named and RECOMMENDED & set(left))):
        named = [key for key in choices if key in named or key == good]
    if beyond or len(named) != 1:
        said = f"it names option{'s' if len(named) > 1 else ''} {', '.join(named)}" if named else "it names no option"
        if beyond:
            said += f" and holds words beyond a plain choice ({seen.clean(' '.join(beyond), LONGEST)})"
        raise SourceError(f"the reply for {record} is ambiguous: {said}. Ask again with the options: {_shown(choices, good)}")
    text = choices[named[0]]
    return f"{record}: option {named[0]} ({text})", [_shut(asks, task, SAID, option=named[0], text=text, words=person_box.safe(words))]


def _withdraw(asks: Asker, record: str) -> tuple[str, list[Task]]:
    if record == CHAT:
        return _withdraw_chat(), []
    closed, problems = [], []
    for task in _found(asks.boxes(), record):
        try:
            closed.append(_shut(asks, task, WITHDRAWN))
        except SourceError as error:
            problems.append(str(error))
    if problems:
        raise SourceError(f"{len(problems)} of {len(closed) + len(problems)} questions for {record} stay open: {problems[0]}")
    return f"question for {record} withdrawn", closed


def _withdraw_chat() -> str:
    if not (session := os.environ.get("CLAUDE_CODE_SESSION_ID", "")):
        raise SourceError(f"--withdraw {CHAT} works only in a Claude Code session")
    if not settled.withdraw("claude", session):
        raise SourceError(f"STEER-IT could not save this in {settled.FILE}, so the questions of this chat still stand in the cockpit. Try again")
    return "the questions in the text of this chat are withdrawn"


def _found(boxes: list[str], record: str) -> list[Task]:
    _checked(record)
    newest = [max(asked, key=lambda task: (task.is_open, task.at() or 0.0, task.number)) for name in boxes if (asked := [task for task in person_box.tasks(name) if task.asks and task.record == record])]
    waits = [task for task in newest if task.how in ("", SAID)]
    if not waits:
        raise SourceError(f"there is no open question for {record}. steer status names the open ones")
    waits.sort(key=lambda task: (task.is_open, task.at() or 0.0, task.number), reverse=True)
    return [task for task in waits if task.is_open] or waits[:1]


def _checked(record: str) -> None:
    if len(record) > LONGEST or not RECORD.fullmatch(record):
        raise SourceError(f"the record id {record[:LONGEST]!r} is not PREFIX-ID, such as ws-1")


def _as_json(task: Task) -> dict:
    return {
        "number": task.number, "kind": task.kind, "text": task.text, "why": task.why, "commands": list(task.commands), "options": list(task.options),
        "recommended": task.recommended, "record": task.record, "opened_at": task.opened_at, "kept": task.kept, "closed": dict(task.closed),
        "comes": "" if task.closed else _comes(task), "beside": _beside(task),
    }


def _answered(task: Task) -> str:
    said = dict(task.closed)
    answer = {
        person_answer.CHOSEN: f"Answer: option {said['option']}, {said['text']}",
        person_answer.WORDS: f"Answer: {said['text']}",
        person_answer.DONE: "Answer: done.",
        person_answer.REMOVED: REMOVED,
    }[said["answer"]]
    about = f" It was about exactly this: {'; '.join(f'$ {each}' for each in task.commands)}" if task.kind == DECIDE and task.commands else ""
    return f"The person answered your task {task.number} in STEER-IT. Task: {task.text}{f' ({task.record})' if task.record else ''}{about} {answer}"


def _told(task: Task) -> str:
    rows = [
        f"Why: {task.why}" if task.why else "",
        *(f"{number}. {text}{' (recommended)' if number == task.recommended else ''}" for number, text in enumerate(task.options, start=1)),
        *(f"$ {each}" for each in task.commands),
        f"Kept open: {task.kept}" if task.kept else "",
    ]
    return "\n   ".join([f"{task.number}  {task.kind}: {task.text}{f' ({task.record})' if task.record else ''}", *(row for row in rows if row)])


def _shown(choices: dict[str, str], good: str) -> str:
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
