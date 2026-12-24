import re

PING = "[steer-it keepalive] reply with one word: ok"
TICK = "steer-it overseer: cadence tick"
ORDER = re.compile(r"Order to [^\n]+ on [^\n]+\.\nGoal: .+\nLimits: .+\nExpected proof: .+", re.DOTALL)
PASTED = re.compile(r'<pasted_content id="([^"\n]*)">\n(.*)\n</pasted_content id="\1">', re.DOTALL)


def typed(text: str) -> bool:
    said = text.strip()
    pasted = PASTED.fullmatch(said)
    said = pasted[2].strip() if pasted else said
    return said in (PING, TICK) or ORDER.fullmatch(said) is not None
