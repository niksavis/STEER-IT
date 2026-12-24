import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator

VALUE = r"(?:\"[^\"]*\"|'[^']*'|\S+)"
SECRETS = (
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", "***"),
    (r"(?<=://)[^/\s]+@", "***@"),
    (r"((?:^|\s)(?:-u|--user)[ =]*)(?:\"[^\"]*:[^\"]*\"|'[^']*:[^']*'|[^\s:]+:\S+)", r"\1***"),
    (r"(\b(?:mysql\w*|mariadb|sshpass)\b.*?\s-p\s*)" + VALUE, r"\1***"),
    (r"(?i)\b(bearer|basic)\s+\S+", r"\1 ***"),
    (
        r"(?i)(?<![\w-])((?>[\w-]*?(?:password|passwd|passphrase|secret|token|api[_-]?key|credential|authorization)[\w-]*)[\"']?(?:\s*[=:]\s*|\s+))"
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
GOES_ON = "in|on|at|for|from|by|with|and|or|but|so|because|when|while|until|unless|if|again|yet|now|here|there"
ENDS = r"(?=[.,;:!?)]*(?:\s|\Z))"
NOT_YET = r"(?:\s+(?:not|now|still|already|currently|also|no longer))*\s+"
AT_ITS_END = rf"(?:{STATES})[\"'`*_]*(?:[.,;!?)]+[\"'`*_]*(?:\s|\Z)|\s*(?:\n|\Z))"
NO_PHRASE = rf"{NOT_YET}{AT_ITS_END}"
NO_VALUE = rf"{NOT_YET}(?:{AT_ITS_END}|(?:{STATES})[\"'`*_]*\s+(?:{GOES_ON}){ENDS}|(?:in|on|at|from|by)\s+(?:{OWNERS}){ENDS})"
QUOTES = r"[\"'`*_]{0,3}"
COLON = r"(?:\s*(?:[:：=;]{1,3}|[.]{2,}|…)|\s+(?:below|here|as follows)[.:]?(?=[ \t]*\n))"
GAP = r"(?:[^:.!?]|\.(?=\w)){0,60}?"
LEADS = r"(?:(?!`{3}|~{3})[*_`~>|#+•▪◦·—–→⎿─-╿-]+\s+)*"
ASIDE = r"(?:[ \t]*(\([^()\n]{0,80}\)|\[[^\[\]\n]{0,80}\]|(?:see )?below[.:]?|here[.:]?|<br ?/?>))?"
BREAK = rf"{ASIDE}[^\w\n!-/:-@\[\]-`{{}}~]*\n(?:[^\w\n!-/:-@\[\]-`{{}}~]{{0,20}}\n){{0,3}}\s*(?:</?(?:pre|code|details|kbd|p)>\s*)*"
FENCED = r"(?:`{3,}|~{3,})([^\n`]*)\n"
NEXT_LINE = rf"{BREAK}{LEADS}(?:{FENCED}\s*)?"
SAME_LINE = rf"\s+{LEADS}(?:`{{3,}}[a-z+-]*\s+)?"
FIRST = r"(?:(?:\(?\d+[.)]|the|an?)[ \t]+)?"
QUOTED = (
    r"(?:`[^`\n]{1,200}`|``[^`\n]{1,200}``|\*[^*\n]{1,200}\*|\*\*[^*\n]{1,200}\*\*|_[^_\n]{1,200}_(?!\w)|"
    r"\"[^\"]{0,200}\"|'[^']{0,200}'|“[^”\n]{0,200}”|‘[^’\n]{0,200}’)"
)
WORD = rf"({FIRST}(?:{QUOTED}\S*|\S+))"
PHRASE = rf"({FIRST}(?:{QUOTED}\S*|\S+(?:(?<![.,;!?])(?:[^\S\n]+|(?<=\bas)\s+)(?!(?:{GOES_ON}){ENDS})\S+){{0,7}}))"
LINE = r"(\S[^\n]*)"
LINES = r"(\S[^\n]*(?:\n\s*(?:[*•–+-]|\(?\w{1,2}[.)])[ \t]+\S[^\n]*){0,20})"
BLOCK = rf"{BREAK}{LEADS}(?:{FENCED}((?:(?!\n[ \t]*(?:`{{3}}|~{{3}}))[^\0]){{1,4000}})|{LINES})"
SENTENCE = rf"({FIRST}(?:{QUOTED}|\S)(?:[^\n]{{0,200}}?(?:(?<!\be[.]g)(?<!\bi[.]e)[.!?]+(?=\s|\Z)|(?=\n|\Z))|[^\n]{{0,200}}\S*))"


def _named(names: str, no_value: str, value: str, word: str) -> re.Pattern[str]:
    more = r"(?:\s+(?:access|key|value|string|phrase|text|\([^()\n]{0,40}\))){0,3}"
    verb = rf"{more}(?:\s+(?:for|of|to|on|in|from|at|with)\b{GAP})?\s+[*_]{{0,3}}(?:{VERBS})(?![^\W_])[*_]{{0,3}}"
    fill = rf"(?:\s+(?:{FILL})\b)*{QUOTES}"
    return re.compile(
        rf"(?i)(?=(?:{names})[\w-]{{0,40}}{QUOTES}(?:"
        rf"{verb}(?:{fill}{COLON}(?:{QUOTES}(?:{BLOCK}|{SAME_LINE}{SENTENCE})|{SENTENCE})|(?!{no_value}){fill}(?:{NEXT_LINE}|{SAME_LINE}){value})"
        rf"|\s*[:=]{QUOTES}(?:{NEXT_LINE}|{SAME_LINE}){word}))"
    )


NAMED = (
    _named(SPOKEN, NO_VALUE, PHRASE, WORD),
    _named("passphrase", NO_PHRASE, SENTENCE, SENTENCE),
    re.compile(
        rf"(?i)(?=(?:\bhere\b{GAP}(?:{SPOKEN}){GAP}|(?:{SPOKEN}){GAP}\b(?:{VERBS}|for|of)\b{GAP})[:：]{QUOTES}(?:{NEXT_LINE}{LINE}|{SAME_LINE}{PHRASE}))"
    ),
    re.compile(
        rf"(?i)(?=(?:{SPOKEN}){GAP}\b(?:{VERBS})\b(?:[^\n.!?`]|[.](?=\w)){{0,100}}?(?<!\bin )(?<!\bat )(?<!\bby )(?<!\bfrom )`([^`\n]{{1,200}})`)"
    ),
)
LINE_ENDS = "".join(map(chr, (10, 11, 12, 13, 28, 29, 30, 133, 0x2028, 0x2029)))
WITHOUT_ITS_MARKS = re.compile(rf"[^\s`|][^{LINE_ENDS}]*")
STARTS = re.compile(rf"(?i){SPOKEN}|\bhere\b")
NAME_PARTS = tuple(name.split("[_-]?") for name in NAMES.split("|"))
NAMES_AT_MOST = 1000
SPACES = re.compile(r"\s{2,}")
HELD_LINE = chr(0xE000)
NOWHERE = -1
LONG_WORD = re.compile(r"[A-Za-z0-9+_=]{20,}")


def masked(text: str, most: int | None = None) -> str:
    return _masked(text, lambda now: now, lambda now: now, False, most)


def masked_lines(text: str, line: str = "\n", most: int | None = None, cut: str = "") -> str:
    return _masked(text.replace(HELD_LINE, " "), _flat, lambda now: now.replace(HELD_LINE, "\n").replace("\n", line), True, most, cut)


def _flat(text: str) -> str:
    return text.replace("\\\n", "  ").replace("\n", " ")


def _masked(text: str, read_as: Callable[[str], str], drawn: Callable[[str], str], keep_lines: bool, most: int | None = None, cut: str = "") -> str:
    row = {place for found in IN_A_ROW.finditer(read_as(text)) for place in range(*found.span(1))}
    more = row.union(*(range(*place) for place in named(text)))
    places = list(range(len(text)))
    for pattern, replacement in SECRETS:
        text, places = _replaced(text, places, list(re.finditer(pattern, read_as(text))), replacement, keep_lines)
    text, places = _replaced(text, places, [word for word in LONG_WORD.finditer(text) if _random(word[0])], "***", False)
    shown = drawn(_hidden(text, places, more))
    if most is None or max(len(shown), len(drawn(_hidden(text, places, row)))) <= most:
        return shown
    end = bisect_left(range(len(text)), most - len(cut), key=lambda end: len(drawn(_hidden(text[:end], places, row))))
    return (cut + drawn(_hidden(text[:end], places, more)))[:most]


def named(text: str) -> Iterator[tuple[int, int]]:
    low = text.lower()
    if not any(all(part in low for part in parts) for parts in NAME_PARTS):
        return
    close, froms, places = _close(text)

    def place(at: int) -> int:
        run = bisect_right(froms, at) - 1
        return places[run] + at - froms[run]

    for count, start in enumerate(STARTS.finditer(close)):
        if count == NAMES_AT_MOST:
            yield from _without_marks(text, place(start.start()), len(text))
            return
        for found in filter(None, (pattern.match(close, start.start()) for pattern in NAMED)):
            for group in range(1, found.re.groups + 1):
                if found[group]:
                    yield from _without_marks(text, place(found.start(group)), place(found.end(group) - 1) + 1)


def _close(text: str) -> tuple[str, list[int], list[int]]:
    parts, froms, places, size, end = [], [0], [0], 0, 0
    for run in SPACES.finditer(text):
        space = "\n" * min(run[0].count("\n"), 2) or " "
        parts += [text[end : run.start()], space]
        size += run.start() - end + len(space)
        end = run.end()
        froms.append(size)
        places.append(end)
    return "".join([*parts, text[end:]]), froms, places


def _without_marks(text: str, start: int, end: int) -> Iterator[tuple[int, int]]:
    return (line.span() for line in WITHOUT_ITS_MARKS.finditer(text, start, end))


def spans(text: str) -> Iterator[tuple[int, int]]:
    flat = _flat(text)
    for pattern, _ in SECRETS:
        for match in re.finditer(pattern, flat):
            yield (match.end(1) if match.re.groups else match.start(), match.end())
    yield from (found.span(1) for found in IN_A_ROW.finditer(flat))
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
    if not more:
        return text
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
