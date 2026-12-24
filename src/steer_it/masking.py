import re
from collections.abc import Callable, Iterator

VALUE = r"(?:\"[^\"]*\"|'[^']*'|\S+)"
SECRETS = (
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", "***"),
    (r"(?<=://)[^/\s]+@", "***@"),
    (r"((?:^|\s)(?:-u|--user)[ =]*)(?:\"[^\"]*:[^\"]*\"|'[^']*:[^']*'|[^\s:]+:\S+)", r"\1***"),
    (r"(\b(?:mysql\w*|mariadb|sshpass)\b.*?\s-p\s*)" + VALUE, r"\1***"),
    (r"(?i)\b(bearer|basic)\s+\S+", r"\1 ***"),
    (
        r"(?i)((?:password|passwd|passphrase|secret|token|api[_-]?key|credential|authorization)[\w-]*[\"']?(?:\s*[=:]\s*|\s+))"
        + VALUE,
        r"\1***",
    ),
    (r"(?i)((?:\b|_)(?:pass|pwd|pat|auth|key|sig)=)" + VALUE, r"\1***"),
    (r"\b(?:sk-|gh[pousr]_|github_pat_|glpat-|xox[abprs]-|AKIA|ASIA|AIza|eyJ)[\w.-]{8,}", "***"),
)
NAMES = "password|passwd|passphrase|secret|token|api[_-]?key|credential|authorization"
ASSIGNED = r"[\"']?(?:\s*[=:]\s*|\s+)"
IN_A_ROW = re.compile(
    rf"(?i)(?:\b(?:bearer|basic)\s+|(?:{NAMES})[\w-]{{0,40}}{ASSIGNED}|(?:\b|_)(?:pass|pwd|pat|auth|key|sig)=)"
    rf"(?:(?:bearer|basic|[\w-]{{0,40}}(?:{NAMES})[\w-]{{0,40}}){ASSIGNED})+({VALUE})"
)
SPOKEN = NAMES.replace("[_-]?", "[ _-]?")
VERBS = "is|are|was|were"
OWNERS = "the|a|an|your|my|our|this|that|its|their"
FILL = r"not|now|still|already|currently|also|again|just|simply|probably|set to|changed to|as follows|the following"
STATES = (
    r"missing|invalid|valid|required|optional|wrong|incorrect|correct|expired|empty|set|unset|needed|unknown|undefined|none|null|absent|present|"
    r"used|unused|masked|hidden|shown|visible|safe|stored|saved|kept|read|sent|loaded|generated|handled|counted|checked|changed|rotated|revoked|"
    r"removed|deleted|created|refused|rejected|accepted|stale|fine|gone|ready|here|there"
)
GOES_ON = "in|on|at|for|from|by|with|and|or|but|so|because|when|while|until|unless|if|as|again|yet|now|here|there"
NO_VALUE = (
    r"(?:\s+(?:not|now|still|already|currently|also|no longer))*\s+"
    rf"(?:(?:{STATES})[\"'`*_]*(?:[.,;!?)]+[\"'`*_]*(?:\s|\Z)|\s*(?:\n|\Z)|\s+(?:{GOES_ON})\b)|(?:in|on|at|from|by)\s+(?:{OWNERS})\b)"
)
QUOTES = r"[\"'`*_]{0,3}"
GAP = r"(?:[^:.!?]|\.(?=\w)){0,60}?"
LEADS = r"(?:[*_`~>|#+•▪◦·—–→│┃⎿-]+\s+)*"
NEXT_LINE = rf"[ \t\r|│┃]*\n\s*{LEADS}(?:(?:`{{3,}}|~{{3,}})([^\n`]*)\n\s*)?"
SAME_LINE = rf"\s+{LEADS}(?:`{{3,}}[a-z+-]*\s+)?"
FIRST = r"(?:(?:\(?\d+[.)]|the|an?)[ \t]+)?"
QUOTED = r"`[^`\n]+`|\*\*[^*\n]+\*\*|\"[^\"]*\"|'[^']*'"
WORD = rf"({FIRST}(?:{QUOTED}|\S+))"
LINE = r"(\S[^\n]*)"
SENTENCE = rf"({FIRST}(?:{QUOTED}|\S[^\n]{{0,80}}?(?:[.!?]+(?=\s|\Z)|(?=\s*(?:\n|\Z)))|\S+))"


def _named(names: str, value: str) -> re.Pattern[str]:
    verb = rf"\s+(?:{VERBS})\b"
    fill = rf"(?:\s+(?:{FILL})\b)*{QUOTES}"
    return re.compile(
        rf"(?i)(?=(?:{names})[\w-]{{0,40}}{QUOTES}(?:"
        rf"{verb}{fill}\s*(?:[:=;]|[.]{{2,}}|…){QUOTES}(?:{NEXT_LINE}{LINE}|{SAME_LINE}{SENTENCE})"
        rf"|(?:\s+(?:for|of|to|on)\b{GAP})?{verb}(?!{NO_VALUE}){fill}{SAME_LINE}{value}"
        rf"|\s*[:=]{QUOTES}(?:{NEXT_LINE}|{SAME_LINE}){value}))"
    )


NAMED = (
    _named(SPOKEN, WORD),
    _named("passphrase", SENTENCE),
    re.compile(
        rf"(?i)(?=(?:\bhere\b{GAP}(?:{SPOKEN}){GAP}|(?:{SPOKEN}){GAP}\b(?:{VERBS}|for|of)\b{GAP}):{QUOTES}(?:{NEXT_LINE}{LINE}|{SAME_LINE}{WORD}))"
    ),
)
HELD_LINE = chr(0xE000)
NOWHERE = -1
LONG_WORD = re.compile(r"[A-Za-z0-9+_=]{20,}")


def masked(text: str) -> str:
    return _masked(text, lambda now: now, False)


def masked_lines(text: str) -> str:
    return _masked(text.replace(HELD_LINE, " "), _flat, True).replace(HELD_LINE, "\n")


def _flat(text: str) -> str:
    return text.replace("\\\n", "  ").replace("\n", " ")


def _masked(text: str, read_as: Callable[[str], str], keep_lines: bool) -> str:
    more = {place for start, end in _values(text, read_as) for place in range(start, end)}
    places = list(range(len(text)))
    for pattern, replacement in SECRETS:
        text, places = _replaced(text, places, list(re.finditer(pattern, read_as(text))), replacement, keep_lines)
    text, places = _replaced(text, places, [word for word in LONG_WORD.finditer(text) if _random(word[0])], "***", False)
    return _hidden(text, places, more) if more else text


def _values(text: str, read_as: Callable[[str], str]) -> Iterator[tuple[int, int]]:
    yield from (found.span(1) for found in IN_A_ROW.finditer(read_as(text)))
    yield from (found.span(group) for pattern in NAMED for found in pattern.finditer(text) for group in range(1, pattern.groups + 1) if found[group])


def spans(text: str) -> Iterator[tuple[int, int]]:
    flat = _flat(text)
    for pattern, _ in SECRETS:
        for match in re.finditer(pattern, flat):
            yield (match.end(1) if match.re.groups else match.start(), match.end())
    yield from _values(text, _flat)
    for word in LONG_WORD.finditer(text):
        if _random(word[0]):
            yield word.span()


def _replaced(text: str, places: list[int], matches: list[re.Match], replacement: str, keep_lines: bool) -> tuple[str, list[int]]:
    parts, kept_places, end = [], [], 0
    for match in matches:
        kept = match.end(1) if match.re.groups else match.start()
        shown = match.expand(replacement)[kept - match.start() :]
        lines = len(re.findall(f"[\n{HELD_LINE}]", text[kept : match.end()])) if keep_lines else 0
        parts += [text[end:kept], shown, HELD_LINE * lines]
        kept_places += [*places[end:kept], *[NOWHERE] * (len(shown) + lines)]
        end = match.end()
    return "".join([*parts, text[end:]]), kept_places + places[end:]


def _hidden(text: str, places: list[int], more: set[int]) -> str:
    shown = ""
    for character, place in zip(text, places):
        if place not in more or character in f"\n{HELD_LINE}":
            shown += character
        elif not shown.endswith("***"):
            shown += "***"
    return shown


def _random(word: str) -> bool:
    mixed = re.search("[a-z]", word) and re.search("[A-Z]", word)
    return bool(re.search(r"\d", word) and (mixed or len(word) >= 32))
