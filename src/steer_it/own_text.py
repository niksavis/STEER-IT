import re

PING = "[steer-it keepalive] reply with one word: ok"
TICK = "steer-it overseer: cadence tick"
ORDER = re.compile(r"Order to [^\n]+ on [^\n]+\.\nGoal: .+\nLimits: .+\nExpected proof: .+", re.DOTALL)
ANSWER = re.compile(r"([\u2801-\u28ff]{4}) This is my own answer to your task \d+, which I gave in STEER-IT\. .*\1", re.DOTALL)
PASTED = re.compile(r'<pasted_content id="([^"\n]*)">\n(.*)\n</pasted_content id="\1">', re.DOTALL)


def typed(text: str) -> bool:
    said = _bare(text)
    return said in (PING, TICK) or ORDER.fullmatch(said) is not None


def answers_a_task(text: str) -> bool:
    return ANSWER.fullmatch(_bare(text)) is not None


def _bare(text: str) -> str:
    said = text.strip()
    pasted = PASTED.fullmatch(said)
    return pasted[2].strip() if pasted else said
