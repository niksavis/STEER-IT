import re
from collections.abc import Iterator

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
HELD_LINE = chr(0xE000)
LONG_WORD = re.compile(r"[A-Za-z0-9+_=]{20,}")


def masked(text: str) -> str:
    for pattern, replacement in SECRETS:
        text = re.sub(pattern, replacement, text)
    return _without_random(text)


def masked_lines(text: str) -> str:
    text = text.replace(HELD_LINE, " ")
    for pattern, replacement in SECRETS:
        flat = text.replace("\\\n", "  ").replace("\n", " ")
        text = "".join(_pieces(text, list(re.finditer(pattern, flat)), replacement))
    return _without_random(text).replace(HELD_LINE, "\n")


def spans(text: str) -> Iterator[tuple[int, int]]:
    flat = text.replace("\\\n", "  ").replace("\n", " ")
    for pattern, _ in SECRETS:
        for match in re.finditer(pattern, flat):
            yield (match.end(1) if match.re.groups else match.start(), match.end())
    for word in LONG_WORD.finditer(text):
        if _random(word[0]):
            yield word.span()


def _pieces(text: str, matches: list[re.Match], replacement: str) -> Iterator[str]:
    end = 0
    for match in matches:
        kept = text[match.start(1) : match.end(1)] if match.re.groups else ""
        yield text[end : match.start()] + kept + match.expand(replacement)[len(kept) :]
        taken = text[match.start() : match.end()].replace("\n", HELD_LINE)
        yield HELD_LINE * (taken.count(HELD_LINE) - kept.replace("\n", HELD_LINE).count(HELD_LINE))
        end = match.end()
    yield text[end:]


def _without_random(text: str) -> str:
    return LONG_WORD.sub(lambda word: "***" if _random(word[0]) else word[0], text)


def _random(word: str) -> bool:
    mixed = re.search("[a-z]", word) and re.search("[A-Z]", word)
    return bool(re.search(r"\d", word) and (mixed or len(word) >= 32))
