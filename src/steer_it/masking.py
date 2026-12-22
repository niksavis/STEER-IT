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
    more = {place for found in IN_A_ROW.finditer(read_as(text)) for place in range(*found.span(1))}
    places = list(range(len(text)))
    for pattern, replacement in SECRETS:
        text, places = _replaced(text, places, list(re.finditer(pattern, read_as(text))), replacement, keep_lines)
    text, places = _replaced(text, places, [word for word in LONG_WORD.finditer(text) if _random(word[0])], "***", False)
    return _hidden(text, places, more) if more else text


def spans(text: str) -> Iterator[tuple[int, int]]:
    flat = _flat(text)
    for pattern, _ in SECRETS:
        for match in re.finditer(pattern, flat):
            yield (match.end(1) if match.re.groups else match.start(), match.end())
    for found in IN_A_ROW.finditer(flat):
        yield found.span(1)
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
