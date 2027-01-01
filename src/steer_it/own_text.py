import re
import sys

MARK_LONG = 4
PING = "[steer-it keepalive] reply with one word: ok"
TICK = "steer-it overseer: cadence tick"
ORDER = re.compile(r"Order to [^\n]+ on [^\n]+\.\nGoal: .+\nLimits: .+\nExpected proof: .+", re.DOTALL)
ANSWER = re.compile(r"([\u2801-\u28ff]{4}) This is my own answer to your task \d+, which I gave in STEER-IT\. .*\1", re.DOTALL)
TASK = re.compile(r" All that follows is the text of your task, which you wrote and I did not: The task: (.*?)(?: \| (?:Option \d+|Command \d+|Record): .*)? [\u2801-\u28ff]{4}", re.DOTALL)
SIGN = re.compile(r"\\(?:\\|[nrt]|x[0-9a-f]{2}|u[0-9a-f]{4}|U[0-9a-f]{8})")
PLAIN = {"\\": "\\", "n": "\n", "r": "\r", "t": "\t"}
SIGNS = " In that text, \\n and other signs that begin with \\ stand for signs that no line can show"
PASTED = re.compile(r'<pasted_content id="([^"\n]*)">\n(.*)\n</pasted_content id="\1">', re.DOTALL)


def typed(text: str) -> bool:
    said = _bare(text)
    return said in (PING, TICK) or ORDER.fullmatch(said) is not None


def answers_a_task(text: str) -> bool:
    return ANSWER.fullmatch(_bare(text)) is not None


def answered_task(text: str) -> tuple[str, ...]:
    said = _bare(text)
    found = TASK.search(said) if answers_a_task(said) else None
    if found is None or not said.endswith(found[0][-MARK_LONG:]):
        return ()
    return (found[1], SIGN.sub(_sign, found[1])) if SIGNS in said[: found.start()] else (found[1],)


def _sign(found: re.Match) -> str:
    kind, number = found[0][1], found[0][2:]
    if kind in PLAIN:
        return PLAIN[kind]
    code = int(number, 16)
    return chr(code) if code <= sys.maxunicode else found[0]


def _bare(text: str) -> str:
    said = text.strip()
    pasted = PASTED.fullmatch(said)
    return pasted[2].strip() if pasted else said
