import re

TITLE = re.compile(r"\[ [.!] \] Action Required\b")
FOOTER = re.compile(r"\benter\b.*\b(?:confirm|continue|submit|select|skip)\b", re.IGNORECASE)
CHOICE = re.compile(r"[›❯] ?[0-9]{1,2}\. \S")
BORDER = " \t│╭╮╰╯─"
NEAR = 20


def waits(title: str, lines: list[str]) -> bool:
    if TITLE.match(title.strip()):
        return True
    shown = [text for line in lines if (text := line.strip(BORDER))][-NEAR:]
    return bool(shown) and bool(FOOTER.search(shown[-1])) and any(CHOICE.match(text) for text in shown[:-1])
