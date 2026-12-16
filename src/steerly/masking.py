import re

VALUE = r"(?:\"[^\"]*\"|'[^']*'|\S+)"
SECRETS = (
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", "***"),
    (r"(?<=://)[^/\s]+@", "***@"),
    (r"((?:^|\s)(?:-u|--user)[ =]?)(?:\"[^\"]*:[^\"]*\"|'[^']*:[^']*'|[^\s:]+:\S+)", r"\1***"),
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
LONG_WORD = re.compile(r"[A-Za-z0-9+_=]{20,}")


def masked(text: str) -> str:
    for pattern, replacement in SECRETS:
        text = re.sub(pattern, replacement, text)
    return LONG_WORD.sub(lambda word: "***" if _random(word[0]) else word[0], text)


def masked_lines(text: str) -> str:
    for pattern, replacement in SECRETS:
        text = re.sub(pattern, lambda found, by=replacement: _with_lines(found[0], found.expand(by)), text)
    return masked(text)


def _with_lines(before: str, after: str) -> str:
    return after + "\n" * (before.count("\n") - after.count("\n"))


def _random(word: str) -> bool:
    mixed = re.search("[a-z]", word) and re.search("[A-Z]", word)
    return bool(re.search(r"\d", word) and (mixed or len(word) >= 32))
