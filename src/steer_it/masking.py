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
FILL = r"not|now|still|already|currently|also|set to|changed to|as follows|the following"
STATES = (
    r"missing|invalid|valid|required|optional|wrong|incorrect|correct|expired|empty|unset|needed|unknown|absent|present|used|unused|"
    r"masked|hidden|shown|visible|safe|stored|saved|kept|read|sent|checked|rotated|revoked|removed|deleted|created|refused|rejected|accepted|"
    r"gone|ready|here|there|in|on|at|for|from|by|only|never|always|too|a|an|that|the(?!\s+following\b)|(?:set|changed)(?!\s+to\b)"
)
NO_VALUE = rf"\s+(?:(?:not|now|still|already|currently|also|no longer)\s+)*(?:{STATES})[.,;!?)\"'`*_]*(?:\s|\Z)"
QUOTES = r"[\"'`*_]{0,3}"
MARKS = r"(?:(?:`{3,}[a-z]*|~{3,}[a-z]*|[*_`>|#+-]+)\s+)*"
GIVEN = rf"((?:\d+[.)]\s+)?{VALUE})"
NAMED = (
    re.compile(
        rf"(?i)(?=(?:{SPOKEN})[\w-]{{0,40}}{QUOTES}"
        rf"(?:\s+(?:{VERBS})\b(?!{NO_VALUE})(?:\s+(?:{FILL})\b)*{QUOTES}(?:\s*[:=]{QUOTES})?|\s*[:=]{QUOTES})\s+{MARKS}{GIVEN})"
    ),
    re.compile(rf"(?im)^(?=[^\n]*(?:{SPOKEN}))(?=[^\n]*\b(?:{VERBS}|here)\b)(?=[^\n]*:{QUOTES}[ \t\r]*\n\s*{MARKS}{GIVEN})"),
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
    yield from (found.span(1) for pattern in NAMED for found in pattern.finditer(text))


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
